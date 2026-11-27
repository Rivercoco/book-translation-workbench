"""Conservative EPUB input normalization and coverage diagnostics."""
from __future__ import annotations

import codecs
import html.entities
import posixpath
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from lxml import etree

from .util import read_json, sha256_file

# Ignore literal text inside comments, CDATA, processing instructions and DTDs.
# An unknown entity remains unresolved and is reported instead of being guessed.
_ENTITIES = re.compile(
    r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|"
    r"<!DOCTYPE(?:[^\[>'\"]|'[^']*'|\"[^\"]*\")*(?:\[.*?\]\s*)?>|"
    r"&(?:(?P<name>[A-Za-z][A-Za-z0-9]+);|(?P<number>\#(?:[0-9]+|x[0-9A-Fa-f]+));)?",
    re.DOTALL,
)
_XML_NAMES = {"amp", "lt", "gt", "apos", "quot"}
_HTML5_TAGS = {"article", "aside", "audio", "canvas", "details", "figcaption", "figure", "footer", "header",
               "main", "mark", "nav", "picture", "section", "source", "summary", "time", "track", "video", "wbr"}
SCHEMA = 1


def issue(code: str, member: str, detail: str, *, severity: str = "error") -> dict[str, str]:
    return {"severity": severity, "code": code, "member": member, "detail": detail}


def xml_parser() -> etree.XMLParser:
    return etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)


def archive_location(base: str, href: str, members: set[str]) -> str:
    """Resolve an EPUB URL to a unique ZIP member without lossy case folding."""
    url = urlsplit(href)
    if url.scheme or url.netloc or not url.path or url.path.startswith("/"):
        raise ValueError("expected a relative EPUB resource URL")
    encoded = url.path
    decoded = unquote(encoded, errors="strict")
    names = {posixpath.normpath(posixpath.join(base, name)) for name in (encoded, decoded)}
    if any(name == ".." or name.startswith(("../", "/")) or "\\" in name for name in names):
        raise ValueError("EPUB resource points outside the archive")
    found = names & members
    if len(found) > 1:
        raise ValueError("percent-encoded resource URL is ambiguous")
    if not found:
        raise FileNotFoundError(href)
    return found.pop()


def _xml_encoding(raw: bytes) -> str:
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return "utf-32"
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    if raw.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if raw.startswith((b"<\x00?\x00", b"\x00<\x00?")):
        return "utf-16-le" if raw[0] else "utf-16-be"
    declaration = re.match(rb"^<\?xml[^>]*encoding\s*=\s*['\"]([\w.-]+)", raw)
    return declaration[1].decode("ascii") if declaration else "utf-8"


def _normalize_entities(raw: bytes) -> tuple[bytes, dict[str, int]]:
    encoding = _xml_encoding(raw)
    changes: dict[str, int] = {}

    def replace(match: re.Match[str]) -> str:
        text = match[0]
        if not text.startswith("&") or match["number"] is not None:
            return text
        name = match["name"]
        if name in _XML_NAMES:
            return text
        if name is None:
            changes["bare_ampersand"] = changes.get("bare_ampersand", 0) + 1
            return "&amp;"
        decoded = html.entities.html5.get(name + ";")
        if decoded is None:
            return text
        changes[name] = changes.get(name, 0) + 1
        return "".join("&#%d;" % ord(char) for char in decoded)

    normalized = _ENTITIES.sub(replace, raw.decode(encoding, errors="strict"))
    return (normalized.encode(encoding), changes) if changes else (raw, changes)


def parse_content(raw: bytes, member: str, *, html_media: bool = False) -> tuple[etree._Element, list[dict[str, str]]]:
    """Normalize known entities, then use strict XML or an explicitly flagged HTML fallback."""
    issues = []
    try:
        normal, changes = _normalize_entities(raw)
        if changes:
            issues.append(issue("normalized_entities", member, ", ".join("%s=%d" % x for x in changes.items()),
                                severity="repair"))
        root = etree.fromstring(normal, parser=xml_parser())
        if any(isinstance(element, etree._Entity) for element in root.iter()):
            raise ValueError("unresolved named entity remains in the XML tree")
        return root, issues
    except (UnicodeError, LookupError, ValueError, etree.XMLSyntaxError) as exc:
        # HTML recovery offers an inspectable preview. For declared XHTML, its
        # inferred tree is never accepted silently for a paid or formal workflow.
        parser = etree.HTMLParser(recover=True, no_network=True)
        root = etree.fromstring(raw, parser=parser)
        if root is None:
            raise ValueError("document has no recoverable content") from exc
        def significant(entry: Any) -> bool:
            if entry.level_name not in {"ERROR", "FATAL"}:
                return False
            # libxml2's HTML parser still reports ordinary HTML5 elements as
            # unknown. This is not damage in a file explicitly declared HTML.
            tag = re.fullmatch(r"Tag ([a-z0-9]+) invalid", entry.message)
            return not (entry.type_name == "HTML_UNKNOWN_TAG" and tag and tag[1] in _HTML5_TAGS)

        valid_html = html_media and not any(significant(entry) for entry in parser.error_log)
        detail = str(exc).splitlines()[0]
        if parser.error_log:
            detail += " | HTML recovery: " + parser.error_log[0].message
        issues.append(issue("html_recovery", member, detail, severity="repair" if valid_html else "error"))
        return root, issues


def source_errors(project: Path, manifest: dict[str, Any]) -> list[str]:
    """Ensure formal and paid paths use the same verified input and work files as init."""
    book = manifest.get("book", {})
    ext = book.get("format")
    if ext in {"txt", "md"}:
        source = project / "source" / ("book." + ext)
        if not source.is_file() or sha256_file(source) != book.get("source_sha256"):
            return ["original project input changed or is missing; reinitialize and verify it"]
        return []
    if ext not in {"epub", "html"}:
        return []
    report = manifest.get("source_preflight")
    if not report or report.get("schema") != SCHEMA:
        return ["source preflight is missing; reinitialize this EPUB/HTML with the current version"]
    messages = ["%s [%s]: %s" % (row["member"], row["code"], row["detail"])
                for row in report["issues"] if row["severity"] == "error"]
    source = project / "source" / ("book." + ext)
    if not source.is_file() or sha256_file(source) != manifest["book"].get("source_sha256"):
        messages.append("original project input changed or is missing; reinitialize and verify it")
    active = {item["id"]: item for item in manifest.get("chapters", [])}
    declared = {item["chapter_id"]: item for item in report["spine"] if item["state"] == "extracted"}
    if set(active) != set(declared):
        messages.append("working chapter list does not match the verified source reading order")
    for cid in set(active) & set(declared):
        item = declared[cid]
        xhtml = project / "work" / "xhtml" / (cid + ".xhtml")
        text = project / "work" / "text" / (cid + ".json")
        if not xhtml.is_file() or not text.is_file():
            messages.append(cid + ": verified work files are missing")
        elif sha256_file(xhtml) != item["xhtml_sha256"]:
            messages.append(cid + ": verified XHTML changed after source preflight")
        elif sha256_file(text) != item["text_sha256"]:
            messages.append(cid + ": extracted source paragraphs changed after source preflight")
        elif active[cid].get("href") != item["member"]:
            messages.append(cid + ": working chapter member differs from source preflight")
    for row in report["spine"]:
        if "normalized_file" in row:
            file = project / "work" / "xhtml" / row["normalized_file"]
            if not file.is_file() or sha256_file(file) != row["xhtml_sha256"]:
                messages.append(row["member"] + ": normalized reading-order resource changed after preflight")
    return messages


def require_source_ready(project: Path, manifest: dict[str, Any] | None = None) -> None:
    if manifest is None:
        manifest = read_json(project / "manifest.json", {}) or {}
    messages = source_errors(project, manifest)
    if messages:
        raise ValueError("source preflight blocked: " + messages[0] + "; see work/source-preflight.json")


def book_link_issues(archive: Any, replacements: dict[str, bytes]) -> list[dict[str, str]]:
    """Check local content links and fragment targets without following remote URLs."""
    identifiers: dict[str, set[str]] = {}
    trees = {}
    errors = []
    members = set(archive.namelist())
    for member in sorted(members):
        if not member.lower().endswith((".xhtml", ".html", ".htm", ".svg", ".ncx")):
            continue
        data = replacements.get(member)
        if data is None:
            data = archive.read(member)
        try:
            tree, _ = parse_content(data, member, html_media=member.lower().endswith((".htm", ".html")))
        except (ValueError, etree.XMLSyntaxError):
            continue  # The source preflight reports unreadable spine members separately.
        trees[member] = tree
        ids = set()
        duplicates = set()
        for node in tree.iter():
            if not isinstance(node.tag, str):
                continue
            keys = {node.get("id"), node.get("{http://www.w3.org/XML/1998/namespace}id")}
            if node.tag.rsplit("}", 1)[-1].lower() == "a":
                keys.add(node.get("name"))
            for value in keys - {None, ""}:
                if value in ids:
                    duplicates.add(value)
                ids.add(value)
        identifiers[member] = ids
        errors.extend(issue("duplicate_anchor", member, value) for value in sorted(duplicates))

    missing = set()
    for member, tree in trees.items():
        for node in tree.iter():
            if not isinstance(node.tag, str):
                continue
            for attr, href in node.attrib.items():
                if attr.rsplit("}", 1)[-1] not in {"href", "src", "poster"} or not href.strip():
                    continue
                try:
                    url = urlsplit(href)
                    if url.scheme or url.netloc:
                        continue
                    dest = archive_location(posixpath.dirname(member), href, members) if url.path else member
                    fragment = unquote(url.fragment, errors="strict")
                except (FileNotFoundError, ValueError):
                    missing.add((member, href, "missing_link_resource"))
                    continue
                if fragment and dest in identifiers and fragment not in identifiers[dest]:
                    missing.add((member, href, "missing_link_fragment"))
    errors.extend(issue(code, member, href, severity="warning") for member, href, code in sorted(missing))
    return errors
