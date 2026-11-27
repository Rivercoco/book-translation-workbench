from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import TOOL_NAME, __version__
from .util import now_iso, read_json, sha256_bytes, sha256_text, write_json

_HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s+|(?:chapter\s+(?:\d+|[ivxlcdm]+))\b|第\s*[0-9零一二三四五六七八九十百千两]+\s*[章节卷部回篇])",
    re.IGNORECASE | re.MULTILINE,
)

_ENCODINGS = ("utf-8", "gb18030", "big5")


def detect_encoding(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if data.startswith(b"\xff\xfe"):
        return "utf-16-le"
    if data.startswith(b"\xfe\xff"):
        return "utf-16-be"
    if data.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
        return "utf-32"
    return "unknown"


def decode(data: bytes) -> str:
    enc = detect_encoding(data)
    if enc == "utf-8-sig":
        return data.decode("utf-8-sig")
    if enc in ("utf-16-le", "utf-16-be"):
        return data.decode(enc)
    if enc == "utf-32":
        return data.decode("utf-32")
    for candidate in _ENCODINGS:
        try:
            return data.decode(candidate)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def split_paragraphs(body: str) -> list[str]:
    body = (body or "").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", body)
    out: list[str] = []
    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        out.append(" ".join(lines))
    return out


def split_chapters(text: str, max_virtual_paragraphs: int = 200) -> list[tuple[str, list[str]]]:
    matches = list(_HEADING_RE.finditer(text))
    if not matches:
        paragraphs = split_paragraphs(text)
        if not paragraphs:
            return []
        if len(paragraphs) <= max_virtual_paragraphs:
            return [("", paragraphs)]
        chapters: list[tuple[str, list[str]]] = []
        for i in range(0, len(paragraphs), max_virtual_paragraphs):
            chapters.append(("第 %d 部分" % (i // max_virtual_paragraphs + 1), paragraphs[i:i + max_virtual_paragraphs]))
        return chapters

    chapters: list[tuple[str, list[str]]] = []
    if matches and matches[0].start() > 0:
        pre = split_paragraphs(text[: matches[0].start()])
        if pre:
            chapters.append(("", pre))
    for i, match in enumerate(matches):
        title = text[match.start(): match.end()].strip()
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = split_paragraphs(text[start:end])
        if body:
            chapters.append((title, body))
    return chapters


def parse_plain(path: str | Path, project_dir: str | Path, target_lang: str, kind: str) -> dict[str, Any]:
    project = Path(project_dir)
    source_dir = project / "source"
    work_text = project / "work" / "text"
    for d in (source_dir, work_text):
        d.mkdir(parents=True, exist_ok=True)

    src = Path(path)
    data = src.read_bytes()
    text = decode(data)
    copied = source_dir / ("book." + kind)
    copied.write_bytes(data)

    chapters = split_chapters(text)
    if not chapters:
        raise ValueError("no paragraphs found in %s" % kind)

    chapter_records: list[dict[str, Any]] = []
    paragraph_total = 0
    for index, (title, paras) in enumerate(chapters, start=1):
        cid = "ch%02d" % index
        records: list[dict[str, Any]] = []
        for pindex, para in enumerate(paras, start=1):
            pid = "%s:p%04d" % (cid, pindex)
            records.append({
                "id": pid,
                "tag": "p",
                "text": para,
                "marked": para,
                "tokens": {},
                "source_hash": sha256_text(para),
            })
        write_json(work_text / (cid + ".json"), records)
        chapter_records.append({"id": cid, "href": "", "title": title, "paragraphs": len(records)})
        paragraph_total += len(records)

    manifest = {
        "schema": 1,
        "project_id": sha256_bytes(data)[7:19],
        "book": {
            "title": src.stem,
            "author": "",
            "source_lang": "",
            "target_lang": target_lang,
            "source_sha256": sha256_bytes(data),
            "chapter_count": len(chapter_records),
            "paragraph_count": paragraph_total,
            "format": kind,
            "source_filename": src.name,
        },
        "stage": "parsed",
        "glossary_version": 0,
        "chapters": chapter_records,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "tool": {"name": TOOL_NAME, "version": __version__},
        "usage": {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0},
        "provider": "mock",
    }
    write_json(project / "manifest.json", manifest)
    return manifest


def build_plain(project_dir: str | Path, output_path: str | Path, bilingual: bool = False, *, preview: bool = False) -> Path:
    from .labels import preview_notice, text_roles

    project = Path(project_dir)
    manifest = read_json(project / "manifest.json", {}) or {}
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    target_lang = manifest.get("book", {}).get("target_lang", "zh-Hans")
    source_label, target_label, missing_label = text_roles(target_lang)
    lines: list[str] = [preview_notice(target_lang), ""] if preview else []
    for chapter in manifest.get("chapters", []):
        cid = chapter["id"]
        title = chapter.get("title", "")
        source_path = project / "work" / "text" / (cid + ".json")
        trans_path = project / "work" / "translations" / (cid + ".json")
        source = read_json(source_path, []) or []
        by_id: dict[str, str] = {}
        if trans_path.exists():
            trans = read_json(trans_path, {}) or {}
            by_id = {p["id"]: p.get("text", "") for p in trans.get("paragraphs", [])}
        if title:
            lines.append(title)
            lines.append("")
        for para in source:
            src = para.get("text", "")
            tgt = by_id.get(para["id"])
            if tgt is None:
                if not preview:
                    raise ValueError("missing rendered paragraph " + para["id"])
                tgt = missing_label + src
            if bilingual:
                lines.append(source_label + src)
                lines.append("")
                lines.append(target_label + tgt)
            else:
                lines.append(tgt)
            lines.append("")

    out.write_text("\n".join(lines), encoding="utf-8")

    return out
