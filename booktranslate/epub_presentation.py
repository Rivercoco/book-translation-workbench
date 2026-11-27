"""Localize the EPUB package and navigation while preserving destinations."""
from __future__ import annotations

import posixpath
from pathlib import Path
from urllib.parse import urlsplit

from lxml import etree

from .epub_preflight import archive_location, xml_parser
from .labels import edition_suffix
from .markup import visible_text
from .util import read_json

DC = "{http://purl.org/dc/elements/1.1/}"
XML_LANGUAGE = "{http://www.w3.org/XML/1998/namespace}lang"
EPUB_TYPE = "{http://www.idpf.org/2007/ops}type"


def _key(text: str) -> str:
    return " ".join(text.split()).casefold()


def _heading_index(project: Path, manifest: dict) -> tuple[dict, set[str]]:
    headings = {}
    translated = set()
    for chapter in manifest["chapters"]:
        cid, member = chapter["id"], chapter["href"]
        result = read_json(project / "work" / "translations" / (cid + ".json"), {}) or {}
        if not result.get("paragraphs"):
            continue
        translated.add(member)
        targets = {row["id"]: row["text"] for row in result["paragraphs"]}
        # Match only leading body labels to avoid mistaking prose for a
        # chapter name when multiple TOC entries share an XHTML document.
        source = read_json(project / "work" / "text" / (cid + ".json"), [])
        for paragraph in source[:4]:
            label = paragraph.get("text", "")
            target = visible_text(targets.get(paragraph["id"], "")).strip()
            if label and target and len(label) <= 150:
                headings[(member, _key(label))] = target
    return headings, translated


def localize(project: Path, manifest: dict, updates: dict[str, bytes], *, bilingual: bool, preview: bool) -> None:
    from .epub import EpubBook

    info = manifest["book"]
    language = info["target_lang"]
    book = EpubBook.open(project / "source" / "book.epub")
    try:
        headings, translated = _heading_index(project, manifest)
        mixed = bilingual or (preview and len(translated) < len(manifest["chapters"]))
        source_language = info.get("source_lang") or book.metadata["language"]
        title = info.get("target_title") or book.metadata["title"]
        title += edition_suffix(language, source_language, bilingual, preview)

        def tree(member):
            raw = updates[member] if member in updates else book.read(member)
            return etree.fromstring(raw, parser=xml_parser())

        def publish(member, root):
            updates[member] = etree.tostring(root, encoding="utf-8", xml_declaration=True)

        package = tree(book.opf_path)
        meta = package.find("./{*}metadata")
        langs = meta.findall(DC + "language")
        wanted = [source_language or language]
        if translated:
            wanted = list(dict.fromkeys([source_language, language])) if mixed and source_language else [language]
        # Retain referenced metadata IDs and remove refinements for discarded
        # language elements when publishing a target-only edition.
        for idx, value in enumerate(wanted):
            node = langs[idx] if idx < len(langs) else etree.SubElement(meta, DC + "language")
            node.text = value
        for node in langs[len(wanted):]:
            if node_id := node.get("id"):
                for refinement in meta.xpath('./*[@refines=$ref]', ref="#" + node_id):
                    meta.remove(refinement)
            meta.remove(node)
        node = meta.find(DC + "title")
        if node is None:
            node = etree.SubElement(meta, DC + "title")
        node.text = title
        publish(book.opf_path, package)

        def label_for(node, href, member):
            old = " ".join("".join(node.itertext()).split())
            target = info.get("toc_labels", {}).get(old)
            if target is None and href:
                try:
                    path = urlsplit(href)
                    if path.scheme or path.netloc:
                        return
                    dest = archive_location(posixpath.dirname(member), href, book.members) if path.path else member
                except (ValueError, FileNotFoundError):
                    return
                target = headings.get((dest, _key(old)))
            if target and target != old:
                node.text = f"{target} / {old}" if bilingual and old else target
                # Preserve inline elements, attributes and destinations.
                for child in node.iterdescendants():
                    if isinstance(child.tag, str):
                        child.text = None
                    child.tail = None

        for item in book.manifest.values():
            ncx = item["media_type"] == "application/x-dtbncx+xml"
            nav = "nav" in item["properties"].split()
            if not (ncx or nav):
                continue
            try:
                member = book.archive_path(item["href"])
                root = tree(member)
            except (ValueError, FileNotFoundError, etree.XMLSyntaxError) as exc:
                if preview:
                    continue
                raise ValueError("unable to localize EPUB navigation " + item["href"]) from exc
            if ncx:
                node = root.find("./{*}docTitle/{*}text")
                if node is not None:
                    node.text = title
                for point in root.findall(".//{*}navPoint"):
                    node, content = point.find("./{*}navLabel/{*}text"), point.find("./{*}content")
                    if node is not None and content is not None:
                        label_for(node, content.get("src", ""), member)
            else:
                for toc in root.findall(".//{*}nav"):
                    if "toc" not in (toc.get(EPUB_TYPE) or "").split():
                        continue
                    for anchor in toc.findall(".//{*}a"):
                        label_for(anchor, anchor.get("href", ""), member)
                    for span in toc.findall(".//{*}li/{*}span"):
                        label_for(span, "", member)
            publish(member, root)
        if not bilingual:
            for member in translated:
                root = tree(member)
                root.set(XML_LANGUAGE, language)
                root.set("lang", language)
                node = root.find("./{*}head/{*}title")
                if node is not None and (heading := headings.get((member, _key(node.text or "")))):
                    node.text = heading
                publish(member, root)
    finally:
        book.close()
