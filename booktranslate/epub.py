from __future__ import annotations

import json
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from lxml import etree

from . import TOOL_NAME, __version__
from .epub_preflight import SCHEMA, archive_location, book_link_issues, issue, parse_content, xml_parser
from .labels import locale, preview_notice
from .markup import visible_text, xml_fragment
from .util import now_iso, sha256_bytes, sha256_file, sha256_text, write_json

NS_CONTAINER = "urn:oasis:names:tc:opendocument:xmlns:container"
NS_OPF = "http://www.idpf.org/2007/opf"
NS_DC = "http://purl.org/dc/elements/1.1/"
NS_XHTML = "http://www.w3.org/1999/xhtml"
EPUB_MIMETYPE = b"application/epub+zip"

BLOCK_TAGS = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6",
    "li", "blockquote", "dt", "dd", "figcaption", "td", "th", "div",
}
SKIP_TAGS = {"script", "style", "head", "title", "meta", "link"}


def localname(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _parser() -> etree.XMLParser:
    return etree.XMLParser(recover=True, resolve_entities=False, no_network=True, remove_blank_text=False)


def _has_text(el: etree._Element) -> bool:
    if "".join(el.itertext()).strip():
        return True
    for node in el.iter():
        if localname(node.tag) in {"img", "br", "hr"}:
            return True
    return False


def _has_block_descendant(el: etree._Element) -> bool:
    for node in el.iterdescendants():
        if localname(node.tag) in BLOCK_TAGS and _has_text(node):
            return True
    return False


def _collect_blocks(el: etree._Element, out: list[etree._Element]) -> None:
    for child in el:
        if not isinstance(child.tag, str):
            continue
        tag = localname(child.tag)
        if tag in SKIP_TAGS:
            continue
        if tag in BLOCK_TAGS and _has_text(child) and not _has_block_descendant(child):
            out.append(child)
        else:
            _collect_blocks(child, out)


def _norm(text: str) -> str:
    return re.sub(r"[ \t\r\n]+", " ", text or "").strip()


def _norm_inline(text: str) -> str:
    """Collapse whitespace but keep one leading/trailing space around inline tags."""
    if not text:
        return ""
    collapsed = re.sub(r"[ \t\r\n]+", " ", text)
    if not collapsed:
        return ""
    if not collapsed.strip():
        return " "
    lead = " " if collapsed.startswith(" ") else ""
    trail = " " if collapsed.endswith(" ") else ""
    return lead + collapsed.strip() + trail


def _serialize_inner(
    el: etree._Element,
    tokens: dict[str, dict[str, Any]],
    counter: list[int],
) -> str:
    parts: list[str] = []
    if el.text:
        parts.append(xml_escape(_norm_inline(el.text)))
    for child in el:
        if not isinstance(child.tag, str) or localname(child.tag) in SKIP_TAGS:
            if child.tail:
                parts.append(xml_escape(_norm_inline(child.tail)))
            continue
        tag = etree.QName(child).localname
        counter[0] += 1
        token = "x%d" % counter[0]
        inner = _serialize_inner(child, tokens, counter)
        self_closing = (not inner) and len(child) == 0
        tokens[token] = {
            "tag": tag,
            "namespace": etree.QName(child).namespace or "",
            "attrib": {str(k): str(v) for k, v in child.attrib.items()},
            "self_closing": self_closing,
        }
        if self_closing:
            parts.append("<%s/>" % token)
        else:
            parts.append("<%s>%s</%s>" % (token, inner, token))
        if child.tail:
            parts.append(xml_escape(_norm_inline(child.tail)))
    return "".join(parts)


def _inner_html(el: etree._Element) -> str:
    parts: list[str] = []
    if el.text:
        parts.append(xml_escape(el.text))
    for child in el:
        parts.append(etree.tostring(child, encoding="unicode", method="xml"))
    return "".join(parts)


@dataclass
class Chapter:
    id: str
    href: str
    title: str
    paragraphs: int = 0


@dataclass
class EpubBook:
    path: Path
    opf_path: str
    opf_dir: str
    metadata: dict[str, str]
    spine: list[dict[str, str]] = field(default_factory=list)
    manifest: dict[str, dict[str, str]] = field(default_factory=dict)
    zip: zipfile.ZipFile | None = None
    members: set[str] = field(default_factory=set)
    cover_members: set[str] = field(default_factory=set)

    @classmethod
    def open(cls, path: str | Path) -> "EpubBook":
        p = Path(path)
        try:
            zf = zipfile.ZipFile(p, "r")
        except zipfile.BadZipFile as exc:
            raise ValueError("unreadable EPUB archive: " + str(exc)) from exc
        try:
            names = zf.namelist()
            members = set(names)
            if len(names) != len(members):
                raise ValueError("EPUB archive contains duplicate member names")
            container = etree.fromstring(zf.read("META-INF/container.xml"), parser=xml_parser())
            rootfiles = container.findall(".//{%s}rootfile" % NS_CONTAINER)
            if len(rootfiles) != 1:
                raise ValueError("EPUB container must identify one unambiguous package document")
            opf_path = archive_location("", rootfiles[0].get("full-path", ""), members)
            opf = etree.fromstring(zf.read(opf_path), parser=xml_parser())
            ns = {"opf": NS_OPF, "dc": NS_DC}
            metadata = {
                key: (opf.findtext(".//dc:" + tag, namespaces=ns) or "").strip()
                for key, tag in (("title", "title"), ("author", "creator"), ("language", "language"), ("identifier", "identifier"))
            }
            manifest: dict[str, dict[str, str]] = {}
            for item in opf.findall(".//opf:manifest/opf:item", ns):
                iid = item.get("id", "")
                if not iid or iid in manifest:
                    raise ValueError("EPUB manifest has a missing or duplicate resource ID")
                manifest[iid] = {key: item.get(key, "") for key in ("id", "href", "media-type", "properties", "fallback")}
                manifest[iid]["media_type"] = manifest[iid].pop("media-type")
            spine = [
                dict(manifest.get(itemref.get("idref", ""), {}), idref=itemref.get("idref", ""),
                     linear=itemref.get("linear", "yes"))
                for itemref in opf.findall(".//opf:spine/opf:itemref", ns)
            ]
            cover = set()
            for ref in opf.findall(".//opf:guide/opf:reference", ns):
                if ref.get("type", "").lower() == "cover":
                    try:
                        cover.add(archive_location(posixpath.dirname(opf_path), ref.get("href", ""), members))
                    except (FileNotFoundError, ValueError):
                        pass  # The preflight can still classify a cover from its content.
            return cls(p, opf_path, posixpath.dirname(opf_path), metadata, spine, manifest, zf, members, cover)
        except (KeyError, etree.XMLSyntaxError, zipfile.BadZipFile) as exc:
            zf.close()
            raise ValueError("invalid EPUB package: " + str(exc)) from exc
        except BaseException:
            zf.close()
            raise

    def archive_path(self, href: str) -> str:
        return archive_location(self.opf_dir, href, self.members)

    def content_item(self, item: dict[str, str]) -> dict[str, str]:
        """Follow declared fallbacks until a readable content document is reached."""
        seen = set()
        while item.get("media_type") not in {"application/xhtml+xml", "text/html", "image/svg+xml"}:
            fallback = item.get("fallback", "")
            if not fallback or fallback in seen or fallback not in self.manifest:
                return item
            seen.add(fallback)
            item = self.manifest[fallback]
        return item

    def read(self, archive_path: str) -> bytes:
        if self.zip is None:
            raise RuntimeError("EPUB is closed")
        return self.zip.read(archive_path)

    def close(self) -> None:
        if self.zip is not None:
            self.zip.close()
            self.zip = None


def _chapter_title(root: etree._Element, fallback: str) -> str:
    for tag in ("h1", "h2", "h3", "title"):
        for el in root.iter():
            if localname(el.tag) == tag:
                text = _norm("".join(el.itertext()))
                if text:
                    return text
    return fallback


def _body(root: etree._Element) -> etree._Element | None:
    return next((node for node in root.iter() if localname(node.tag) == "body"), None)


def _uncovered_text(node: etree._Element, blocks: set[etree._Element]) -> int:
    """Count visible characters that do not belong to any extracted block."""
    if node in blocks or localname(node.tag) in SKIP_TAGS or node.get("hidden") is not None:
        return 0
    total = len((node.text or "").strip())
    for child in node:
        if isinstance(child.tag, str):
            total += _uncovered_text(child, blocks)
        total += len((child.tail or "").strip())
    return total


def _store_chapter(
    project: Path, cid: str, member: str, root: etree._Element, body: etree._Element,
    title: str, issues: list[dict[str, str]], row: dict[str, Any],
) -> Chapter | None:
    blocks: list[etree._Element] = []
    _collect_blocks(body, blocks)
    uncovered = _uncovered_text(body, set(blocks))
    row["unextracted_characters"] = uncovered
    if uncovered:
        issues.append(issue("unextracted_visible_text", member, "%d visible characters outside extracted blocks" % uncovered))
    paragraphs = []
    for i, element in enumerate(blocks, 1):
        pid = "%s:p%04d" % (cid, i)
        tokens: dict[str, dict[str, Any]] = {}
        marked = _serialize_inner(element, tokens, [0])
        # Compare the source text and transmitted marker text. Comments and
        # intentionally skipped elements must not swallow their following text.
        plain = _norm(visible_text(marked))
        if not plain and not tokens:
            continue
        element.set("data-bt-id", pid)
        paragraphs.append({"id": pid, "tag": localname(element.tag), "text": plain,
                           "marked": marked, "tokens": tokens, "source_hash": sha256_text(plain)})
    if not paragraphs:
        return None
    xhtml = project / "work" / "xhtml" / (cid + ".xhtml")
    text = project / "work" / "text" / (cid + ".json")
    xhtml.write_bytes(etree.tostring(root, encoding="utf-8", xml_declaration=True, method="xml"))
    write_json(text, paragraphs)
    row.update(state="extracted", paragraphs=len(paragraphs), chapter_id=cid,
               xhtml_sha256=sha256_file(xhtml), text_sha256=sha256_file(text))
    return Chapter(cid, member, title, len(paragraphs))


def _report(project: Path, spine: list[dict[str, Any]], issues: list[dict[str, str]]) -> dict[str, Any]:
    report = {"schema": SCHEMA, "ready": not any(item["severity"] == "error" for item in issues),
              "spine": spine, "issues": issues}
    write_json(project / "work" / "source-preflight.json", report)
    return report


def _project_folders(project: Path) -> None:
    for name in ("source", "work/xhtml", "work/text"):
        (project / name).mkdir(parents=True, exist_ok=True)


def parse_book(epub_path: str | Path, project_dir: str | Path, target_lang: str = "zh-Hans", *,
               keep_image_pages: tuple[str, ...] = ()) -> dict[str, Any]:
    project = Path(project_dir)
    _project_folders(project)
    copied = project / "source" / "book.epub"
    copied.write_bytes(Path(epub_path).read_bytes())
    book = EpubBook.open(copied)
    chapters = []
    issues = []
    inventory = []
    replacements = {}
    seen_members = set()
    image_pages = set()
    try:
        try:
            corrupted = book.zip.testzip()
        except (RuntimeError, zipfile.BadZipFile) as exc:
            raise ValueError("EPUB archive cannot be verified: " + str(exc)) from exc
        if corrupted is not None:
            raise ValueError("EPUB has an unreadable ZIP member: " + corrupted)
        entries = book.zip.infolist()
        if ("mimetype" not in book.members or entries[0].filename != "mimetype"
                or entries[0].compress_type != zipfile.ZIP_STORED or book.read("mimetype") != EPUB_MIMETYPE):
            issues.append(issue("normalized_mimetype", "mimetype", "write EPUB media type first and uncompressed",
                                severity="repair"))
        for index, item in enumerate(book.spine, start=1):
            href = item.get("href", "")
            row = {"index": index, "idref": item["idref"], "href": href, "linear": item["linear"],
                   "member": href, "state": "unreadable"}
            inventory.append(row)
            mandatory = item["linear"] != "no"
            severity = "error" if mandatory else "warning"
            if not href:
                issues.append(issue("missing_spine_idref", item["idref"], "reading-order item has no manifest resource", severity=severity))
                continue
            item = book.content_item(item)
            try:
                member = book.archive_path(item["href"])
                row["member"] = member
                raw = book.read(member)
            except (KeyError, ValueError, FileNotFoundError) as exc:
                issues.append(issue("missing_spine_resource", item["href"], str(exc), severity=severity))
                continue
            if member in seen_members:
                issues.append(issue("repeated_spine_member", member, "same ZIP file occurs twice in the reading order", severity=severity))
                continue
            seen_members.add(member)
            if member != posixpath.normpath(posixpath.join(book.opf_dir, item["href"])):
                issues.append(issue("resolved_epub_url", member, item["href"], severity="repair"))
            if item["media_type"] not in {"application/xhtml+xml", "text/html", "image/svg+xml"}:
                issues.append(issue("unsupported_spine_media", member, item["media_type"], severity=severity))
                continue
            try:
                root, diagnostics = parse_content(raw, member, html_media=item["media_type"] == "text/html")
            except (ValueError, etree.XMLSyntaxError) as exc:
                issues.append(issue("unreadable_spine_document", member, str(exc), severity=severity))
                continue
            issues.extend(diagnostics)
            body = _body(root)
            if body is None and localname(root.tag) != "svg":
                issues.append(issue("missing_document_body", member, "reading-order resource has no body", severity=severity))
                continue
            title = _chapter_title(root, "Chapter %d" % index)
            cover = member in book.cover_members or bool(re.search(
                r"(?i)(?:^|[/_. -])(?:cover|coverpage|cubierta|封面)(?=$|[/_. -])", member + " " + title))
            cid = "ch%02d" % index
            has_body_text = body is not None and bool(_uncovered_text(body, set()))
            if not has_body_text:
                row["state"] = "nontext"
                has_images = body is None or any(localname(node.tag) in {"img", "image", "svg"} for node in body.iter())
                if has_images:
                    image_pages.add(member)
                    row["classification"] = "cover" if cover else "image_only"
                    if not cover:
                        confirmed = member in keep_image_pages
                        issues.append(issue("preserved_image_page" if confirmed else "image_only_page", member,
                                            "preserved as an image at the user's instruction" if confirmed
                                            else "image-only page requires classification or a text edition",
                                            severity="warning" if confirmed else severity))
                normalized = etree.tostring(root, encoding="utf-8", xml_declaration=True)
                replacements[member] = normalized
                if diagnostics:
                    path = project / "work" / "xhtml" / ("nontext-%d.xhtml" % index)
                    path.write_bytes(normalized)
                    row.update(normalized_file=path.name, xhtml_sha256=sha256_file(path))
                continue
            chapter = _store_chapter(project, cid, member, root, body, title, issues, row)
            if chapter:
                chapters.append(chapter)
                replacements[member] = (project / "work" / "xhtml" / (cid + ".xhtml")).read_bytes()
            else:
                issues.append(issue("no_extractable_text", member, "visible text could not be mapped to paragraphs", severity=severity))

        unknown = set(keep_image_pages) - image_pages
        if unknown:
            raise ValueError("--keep-image-page must identify an image-only reading-order resource: " + ", ".join(sorted(unknown)))
        issues.extend(book_link_issues(book.zip, replacements))
        report = _report(project, inventory, issues)
    finally:
        book.close()
    if not chapters:
        raise ValueError("no translatable XHTML content found in EPUB; see work/source-preflight.json")

    at = now_iso()
    digest = sha256_file(copied)
    manifest = {
        "schema": 1, "project_id": digest[7:19], "source_preflight": report,
        "book": {"title": book.metadata.get("title") or copied.stem, "author": book.metadata.get("author", ""),
                 "source_lang": book.metadata.get("language") or "en", "target_lang": target_lang,
                 "source_sha256": digest, "format": "epub", "chapter_count": len(chapters),
                 "paragraph_count": sum(ch.paragraphs for ch in chapters)},
        "stage": "parsed", "glossary_version": 0, "chapters": [ch.__dict__ for ch in chapters],
        "created_at": at, "updated_at": at, "tool": {"name": TOOL_NAME, "version": __version__},
        "usage": {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}, "provider": "mock",
    }
    write_json(project / "manifest.json", manifest)
    return manifest


def _convert_node(node: etree._Element, tokens: dict[str, dict[str, Any]], namespace: str) -> etree._Element:
    name = localname(node.tag)
    if name not in tokens:
        raise ValueError("unknown inline placeholder " + name)
    spec = tokens[name]
    original_namespace = spec.get("namespace")
    if original_namespace is not None:
        namespace = "{%s}" % original_namespace if original_namespace else ""
    tag = namespace + spec.get("tag", "span")
    new = etree.Element(tag, attrib={str(key): str(value) for key, value in (spec.get("attrib") or {}).items()})
    new.tail = node.tail
    if not spec.get("self_closing"):
        new.text = node.text
        for child in node:
            new.append(_convert_node(child, tokens, namespace))
    return new


def _namespace(el: etree._Element) -> str:
    namespace = etree.QName(el).namespace
    return "{%s}" % namespace if namespace else ""


def _set_content(el: etree._Element, text: str, tokens: dict[str, dict[str, Any]]) -> None:
    # Strict XML parsing avoids recovery that silently loses text or moves tags.
    # The fragment encoder allows only recognized placeholder syntax as markup.
    encoded = ("<root>" + xml_fragment(text) + "</root>").encode("utf-8")
    try:
        fragment = etree.fromstring(encoded, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as exc:
        raise ValueError("invalid translation markup: " + str(exc)) from exc
    children = [_convert_node(child, tokens, _namespace(el)) for child in fragment]
    for child in list(el):
        el.remove(child)
    el.text = fragment.text
    el.extend(children)


def _ensure_style(root: etree._Element, target_lang: str) -> None:
    heads = [el for el in root.iter() if localname(el.tag) == "head"]
    if not heads:
        return
    head = heads[0]
    for el in head:
        if localname(el.tag) == "style" and "bt-trans" in (el.text or ""):
            return
    style = etree.SubElement(head, _namespace(head) + "style")
    style.set("type", "text/css")
    style.text = (
        ".bt-trans{display:block;margin:0.35em 0 0.9em 0;padding:0.15em 0 0.15em 0.7em;"
        "border-left:3px solid #b9c6d6;color:#334;font-size:0.96em;}"
        ".bt-trans p{margin:0.2em 0;}"
    )


def _duplicate_anchors(block: etree._Element, taken: set[str], pid: str) -> None:
    """Preserve original public IDs, and give translated copies their own unique IDs."""
    renamed = {}
    for node in block.iter():
        keys = [key for key in ("id", "{http://www.w3.org/XML/1998/namespace}id", "name")
                if node.get(key) and (key != "name" or localname(node.tag) == "a")]
        for key in keys:
            old = node.get(key)
            value = renamed.get(old)
            if value is None:
                value = pid.replace(":", "-") + "-translated-" + old
                while value in taken:
                    value += "-copy"
                taken.add(value)
                renamed[old] = value
            node.set(key, value)
    for node in block.iter():
        for key, value in list(node.attrib.items()):
            if localname(key) == "href" and value.startswith("#") and value[1:] in renamed:
                node.set(key, "#" + renamed[value[1:]])
            if key in {"for", "headers", "aria-labelledby", "aria-describedby", "aria-controls"}:
                node.set(key, " ".join(renamed.get(part, part) for part in value.split()))


def _render_chapter(project: Path, cid: str, target_lang: str, bilingual: bool, preview: bool, *,
                    preview_issues: list[str] | None = None) -> bytes:
    xhtml_path = project / "work" / "xhtml" / (cid + ".xhtml")
    trans_path = project / "work" / "translations" / (cid + ".json")
    text_path = project / "work" / "text" / (cid + ".json")
    try:
        root = etree.fromstring(xhtml_path.read_bytes(), parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as exc:
        raise ValueError("%s: invalid project XHTML: %s" % (cid, exc)) from exc
    records = json.loads(text_path.read_text(encoding="utf-8"))
    by_source = {item["id"]: item for item in records}
    translation = json.loads(trans_path.read_text(encoding="utf-8")) if trans_path.exists() else {}
    by_id = {item["id"]: item["text"] for item in translation.get("paragraphs", [])}
    elements = [el for el in root.iter() if isinstance(el.tag, str) and el.get("data-bt-id") is not None]
    if len(elements) != len(by_source) or {el.get("data-bt-id") for el in elements} != set(by_source):
        raise ValueError("%s: parsed XHTML does not match the source paragraph IDs" % cid)
    if not preview and set(by_source) != set(by_id):
        raise ValueError("%s: missing or unexpected rendered translation IDs" % cid)

    taken = {value for node in root.iter() if isinstance(node.tag, str)
             for key in ("id", "{http://www.w3.org/XML/1998/namespace}id", "name")
             if (value := node.get(key))}
    if bilingual:
        _ensure_style(root, target_lang)
    for element in elements:
        pid = element.attrib.pop("data-bt-id")
        translated = by_id.get(pid)
        if not translated:
            if not preview:
                raise ValueError("missing rendered paragraph " + pid)
            continue
        tokens = by_source[pid].get("tokens", {})
        if not bilingual or element.getparent() is None:
            _set_content(element, translated, tokens)
            continue
        block = etree.Element(_namespace(element) + "div", {"class": "bt-trans", "lang": target_lang})
        _set_content(block, translated, tokens)
        _duplicate_anchors(block, taken, pid)
        if localname(element.tag) in {"li", "dt", "dd", "td", "th", "figcaption"}:
            # These elements have constrained siblings (e.g. cells in a table row).
            element.append(block)
        else:
            element.addnext(block)

    if preview:
        body = next((el for el in root.iter() if localname(el.tag) == "body"), root)
        notice = etree.Element(_namespace(body) + "p", {"class": "bt-preview", "lang": locale(target_lang)})
        notice.text = preview_notice(target_lang)
        body.insert(0, notice)
        for index, entry in enumerate(preview_issues or [], 1):
            message = etree.Element(_namespace(body) + "p", {"class": "bt-preview-issue"})
            message.text = entry
            body.insert(index, message)
    return etree.tostring(root, encoding="utf-8", xml_declaration=True, method="xml")


def build_book(project_dir: str | Path, output_path: str | Path, bilingual: bool = False, *, preview: bool = False) -> Path:
    project = Path(project_dir)
    manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
    target_lang = manifest.get("book", {}).get("target_lang", "zh-Hans")
    source = project / "source" / "book.epub"
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    report = manifest.get("source_preflight", {})
    source_issues = report.get("issues", [])
    replacements = {}
    for index, chapter in enumerate(manifest.get("chapters", [])):
        notices = ["源文件预检未通过：" + row["member"] + "（" + row["code"] + "）"
                   for row in source_issues if row["severity"] == "error"
                   and (index == 0 or row["member"] == chapter["href"])]
        replacements[chapter["href"]] = _render_chapter(
            project, chapter["id"], target_lang, bilingual, preview, preview_issues=notices,
        )
    for row in report.get("spine", []):
        if "normalized_file" in row:
            replacements[row["member"]] = (project / "work" / "xhtml" / row["normalized_file"]).read_bytes()

    from .epub_presentation import localize
    localize(project, manifest, replacements, bilingual=bilingual, preview=preview)

    with zipfile.ZipFile(source, "r") as zin, zipfile.ZipFile(out, "w") as zout:
        links = book_link_issues(zin, replacements)
        baseline = {(row["code"], row["member"], row["detail"]) for row in source_issues}
        introduced = [row for row in links if (row["code"], row["member"], row["detail"]) not in baseline]
        write_json(project / "work" / "output-preflight.json", {"issues": links, "introduced": introduced, "preview": preview})
        if introduced and not preview:
            raise ValueError("output preflight found a new broken link or duplicate anchor in " + introduced[0]["member"])
        names = zin.namelist()
        if not set(replacements).issubset(names):
            raise ValueError("source EPUB is missing a chapter being rebuilt")
        zout.writestr(zipfile.ZipInfo("mimetype"), EPUB_MIMETYPE, compress_type=zipfile.ZIP_STORED)
        for info in zin.infolist():
            if info.filename == "mimetype":
                continue
            data = replacements.get(info.filename)
            if data is None:
                data = zin.read(info.filename)
            else:
                info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                info.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(info, data)
    return out


def parse_html_file(path: str | Path, project_dir: str | Path, target_lang: str = "zh-Hans") -> dict[str, Any]:
    """Parse a single self-contained HTML/XHTML file as one chapter."""
    project = Path(project_dir)
    _project_folders(project)
    src = Path(path)
    data = src.read_bytes()
    (project / "source" / "book.html").write_bytes(data)
    root, issues = parse_content(data, src.name, html_media=src.suffix.lower() in {".html", ".htm"})
    body = _body(root)
    if body is None:
        raise ValueError("HTML has no body element")
    title = _chapter_title(root, src.stem)
    row = {"index": 1, "member": "book.html", "state": "unreadable", "linear": "yes"}
    chapter = _store_chapter(project, "ch01", "book.html", root, body, title, issues, row)
    report = _report(project, [row], issues)
    if chapter is None:
        raise ValueError("no translatable block content found in HTML; see work/source-preflight.json")

    manifest = {
        "schema": 1,
        "source_preflight": report,
        "project_id": sha256_bytes(data)[7:19],
        "book": {
            "title": title or src.stem,
            "author": "",
            "source_lang": "",
            "target_lang": target_lang,
            "source_sha256": sha256_bytes(data),
            "chapter_count": 1,
            "paragraph_count": chapter.paragraphs,
            "format": "html",
            "source_filename": src.name,
        },
        "stage": "parsed",
        "glossary_version": 0,
        "chapters": [chapter.__dict__],
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "tool": {"name": TOOL_NAME, "version": __version__},
        "usage": {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0},
        "provider": "mock",
    }
    write_json(project / "manifest.json", manifest)
    return manifest


def build_html_file(project_dir: str | Path, output_path: str | Path, bilingual: bool = False, *, preview: bool = False) -> Path:
    project = Path(project_dir)
    manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
    target_lang = manifest.get("book", {}).get("target_lang", "zh-Hans")
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    chapter = manifest["chapters"][0]
    out.write_bytes(_render_chapter(project, chapter["id"], target_lang, bilingual, preview))
    return out
