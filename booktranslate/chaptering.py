"""Build logical chapters from EPUB file, navigation and in-text boundaries."""
from __future__ import annotations

import posixpath
import re
from bisect import bisect_left
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from lxml import etree

from . import align
from .epub import EpubBook, _body, _chapter_title, _collect_blocks, _norm, localname
from .epub_preflight import archive_location, parse_content, xml_parser


@dataclass
class Navigation:
    id: str
    title: str
    member: str
    fragment: str
    depth: int
    has_children: bool


@dataclass
class Document:
    chapters: list[align.Chapter]
    title: str
    author: str = ""
    language: str = ""
    scope: str = ""
    diagnostics: list[dict[str, str]] = field(default_factory=list)
    contents: list[Navigation] = field(default_factory=list)
    excluded_pages: list[dict[str, str]] = field(default_factory=list)


_STANDALONE_CHAPTER = re.compile(
    r"(?i)^(?:chapter\s+[\w -]{1,32}|第\s*[0-9０-９零〇一二三四五六七八九十百千两]+\s*[章回])$"
)


_FRONTMATTER = re.compile(
    r"(?i)^(?:table of contents|contents|目录(?:\s+contents)?|目次|版权信息|版权页|copyright(?: page| information)?|"
    r"créditos|封面|cover(?: page)?)[\s。:：]*$"
)


def _excluded_page(root: etree._Element, body: etree._Element, title: str,
                   nav_titles: list[str], blocks: list[etree._Element]) -> str:
    """Exclude contents/rights pages from the parallel chapter index."""
    for node in (root, body):
        types = node.get("{http://www.idpf.org/2007/ops}type", "").split()
        if set(types) & {"toc", "copyright-page", "cover"}:
            return "frontmatter"
    if any(_FRONTMATTER.fullmatch(value) for value in [title, *nav_titles]):
        return "frontmatter"
    # Some legacy EPUBs use an unlabelled page of links with one linked chapter
    # name per paragraph. Avoid seeding dozens of false chapter anchors there.
    linked_headings = sum(
        _STANDALONE_CHAPTER.fullmatch(_norm("".join(block.itertext()))) is not None
        and any(localname(node.tag) == "a" and node.get("href") for node in block.iter())
        for block in blocks
    )
    return "linked_contents" if linked_headings >= 3 and linked_headings / max(1, len(blocks)) >= 0.60 else ""


def _nav_target(book: EpubBook, navigation_member: str, href: str) -> tuple[str, str]:
    if not href:
        return "", ""
    url = urlsplit(href)
    member = (archive_location(posixpath.dirname(navigation_member), href, book.members)
              if url.path else navigation_member)
    return member, unquote(url.fragment, errors="strict")


def navigation(book: EpubBook) -> list[Navigation]:
    """Read EPUB 3 nav when present, and use EPUB 2 NCX as a fallback."""
    modern = next((item for item in book.manifest.values() if "nav" in item["properties"].split()), None)
    legacy = next((item for item in book.manifest.values() if item["media_type"] == "application/x-dtbncx+xml"), None)
    for item in (modern, legacy):
        if item is None:
            continue
        try:
            member = book.archive_path(item["href"])
            tree = etree.fromstring(book.read(member), parser=xml_parser())
        except (ValueError, FileNotFoundError, etree.XMLSyntaxError):
            continue
        found = []
        if item is modern:
            containers = [node for node in tree.iter() if localname(node.tag) == "nav" and (
                "toc" in node.get("{http://www.idpf.org/2007/ops}type", "").split()
                or "doc-toc" in node.get("role", "").split())]
            if containers:
                lists = [node for node in containers[0] if localname(node.tag) == "ol"]
                if lists:
                    _walk_toc(book, member, lists[0], 0, False, found)
        else:
            container = next((node for node in tree.iter() if localname(node.tag) == "navmap"), None)
            if container is not None:
                _walk_toc(book, member, container, 0, True, found)
        if found:
            return found
    return []


def _walk_toc(book: EpubBook, member: str, parent: etree._Element, depth: int,
              ncx: bool, output: list[Navigation]) -> None:
    for entry in parent:
        if localname(entry.tag) != ("navpoint" if ncx else "li"):
            continue
        labels = [node for node in entry if localname(node.tag) in ({"navlabel"} if ncx else {"a", "span"})]
        title = _norm("".join(labels[0].itertext())) if labels else ""
        children = ([entry] if ncx and any(localname(node.tag) == "navpoint" for node in entry)
                    else [node for node in entry if not ncx and localname(node.tag) == "ol"])
        if ncx:
            href = next((node.get("src", "") for node in entry if localname(node.tag) == "content"), "")
        else:
            href = labels[0].get("href", "") if labels else ""
        try:
            destination, fragment = _nav_target(book, member, href)
        except (FileNotFoundError, ValueError):
            destination, fragment = "", ""
        output.append(Navigation("n%d" % (len(output) + 1), title, destination, fragment, depth, bool(children)))
        for child in children:
            _walk_toc(book, member, child, depth + 1, ncx, output)


def contents(path: str | Path) -> list[dict[str, Any]]:
    book = EpubBook.open(path)
    try:
        return [asdict(row) for row in navigation(book)]
    finally:
        book.close()


def _select(nav: list[Navigation], value: str) -> tuple[Navigation, Navigation | None]:
    def unique(selector: str) -> tuple[int, Navigation]:
        candidates = [(i, row) for i, row in enumerate(nav) if selector in {
            row.id, row.title, row.member + ("#" + row.fragment if row.fragment else ""),
        }]
        if len(candidates) != 1:
            raise ValueError("TOC boundary must identify one readable entry: " + selector)
        index, row = candidates[0]
        if row.member:
            return index, row
        if row.has_children:
            for child in nav[index + 1:]:
                if child.depth <= row.depth:
                    break
                if child.member:
                    return index, replace(row, member=child.member, fragment=child.fragment)
        raise ValueError("TOC boundary has no readable destination: " + selector)

    start, separator, stop = value.partition("..")
    index, first = unique(start.strip())
    if separator:
        last = unique(stop.strip())[1]
    elif first.has_children:
        last = next((row for row in nav[index + 1:] if row.depth <= first.depth and row.member), None)
    else:
        raise ValueError("flat TOC scope requires START..STOP (STOP is exclusive)")
    return first, last


def _offsets(body: etree._Element, blocks: list[etree._Element]) -> dict[str, int]:
    """Map a fragment to its containing paragraph or the next paragraph in reading order."""
    order = {node: i for i, node in enumerate(body.iter())}
    block_order = [order[block] for block in blocks]
    block_pos = {block: i for i, block in enumerate(blocks)}
    result = {}
    for node, position in order.items():
        if not isinstance(node.tag, str):
            continue
        key = node.get("id") or node.get("{http://www.w3.org/XML/1998/namespace}id")
        if not key and localname(node.tag) == "a":
            key = node.get("name")
        if not key:
            continue
        offset = next((block_pos[parent] for parent in (node, *node.iterancestors()) if parent in block_pos), None)
        value = offset if offset is not None else bisect_left(block_order, position)
        if key in result and result[key] != value:
            result[key] = -1  # Invalid duplicate fragments may never be used as boundaries.
        else:
            result[key] = value
    return result


def load_epub(path: str | Path, scope: str = "") -> Document:
    book = EpubBook.open(path)
    try:
        nav = navigation(book)
        first, last = _select(nav, scope) if scope else (None, None)
        rows = []
        diagnostics = []
        physical_order = {}
        for line, ref in enumerate(book.spine):
            item = book.content_item(ref)
            try:
                member = book.archive_path(item.get("href", ""))
                physical_order.setdefault(member, line)
            except (ValueError, FileNotFoundError):
                member = ""
            rows.append((line, ref, item, member))
        for boundary in (first, last):
            if boundary and boundary.member not in physical_order:
                raise ValueError("TOC boundary is outside the reading order: " + boundary.title)
        start = physical_order[first.member] if first else 0
        end = physical_order[last.member] if last else len(rows)
        if start > end:
            raise ValueError("volume boundaries are reversed in the EPUB spine")
        chapters = []
        excluded = []
        for line, ref, item, member in rows:
            if line < start or line > end or (line == end and last and not last.fragment):
                continue
            if not member:
                if ref.get("linear") != "no":
                    diagnostics.append({"member": item.get("href", ref.get("idref", "")), "code": "missing_resource"})
                continue
            if item.get("media_type") not in {"application/xhtml+xml", "text/html"}:
                continue
            try:
                tree, warnings = parse_content(book.read(member), member, html_media=item.get("media_type") == "text/html")
            except (ValueError, etree.XMLSyntaxError):
                diagnostics.append({"member": member, "code": "invalid_content"})
                continue
            diagnostics.extend({"member": member, "code": row["code"]} for row in warnings if row["severity"] == "error")
            body = _body(tree)
            if body is None:
                diagnostics.append({"member": member, "code": "missing_body"})
                continue
            blocks = []
            _collect_blocks(body, blocks)
            title = _chapter_title(tree, "Chapter")
            page_kind = _excluded_page(tree, body, title, [row.title for row in nav if row.member == member], blocks)
            if page_kind and not (first and line == start and first.fragment) and not (last and line == end and last.fragment):
                excluded.append({"member": member, "reason": page_kind})
                continue
            positions = {"": 0, **_offsets(body, blocks)}
            nav_in_file = [entry for entry in nav if entry.member == member and entry.fragment in positions]
            bounds = {0: _chapter_title(tree, "Chapter")}
            volume_low, volume_high = 0, len(blocks)
            if first and line == start and first.fragment:
                volume_low = positions.get(first.fragment, -1)
            if last and line == end and last.fragment:
                volume_high = positions.get(last.fragment, -1)
            if volume_low < 0 or volume_high < 0 or volume_low > volume_high:
                raise ValueError("invalid or ambiguous volume fragment in " + member)
            for entry in nav_in_file:
                if not entry.has_children and 0 <= positions[entry.fragment] < len(blocks):
                    bounds[positions[entry.fragment]] = entry.title
            texts = [_norm("".join(block.itertext())) for block in blocks]
            for i, label in enumerate(texts):
                if _STANDALONE_CHAPTER.fullmatch(label) and align.chapter_number(label) is not None:
                    bounds[i] = label
            boundaries = sorted({volume_low, volume_high, *(pos for pos in bounds if volume_low < pos < volume_high)})
            for begin, stop in zip(boundaries, boundaries[1:]):
                text = [line for line in texts[begin:stop] if line]
                if text:
                    title = bounds.get(begin) or (first.title if first and line == start else _chapter_title(tree, "Chapter"))
                    chapters.append(align.Chapter(title, text, locator="%s#p%d-%d" % (member, begin + 1, stop)))
        if not chapters:
            raise ValueError("selected EPUB scope has no readable paragraphs")
        return Document(chapters, book.metadata["title"], book.metadata["author"], book.metadata["language"],
                        scope, diagnostics, nav, excluded)
    finally:
        book.close()
