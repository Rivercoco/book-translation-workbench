"""Local, human-readable queues for uncertain reference alignment."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

from .chaptering import Document
from .util import atomic_write_text, write_json

REASONS = {
    "reordered_chapter_anchors": "章节疑似重排",
    "reordered_paragraph_anchors": "段落疑似重排",
    "local_refinement_rejected": "局部细化未通过校验",
    "unpaired": "没有配对",
    "low_confidence": "低置信区间",
    "medium": "中置信候选",
    "low": "低置信候选",
}


def _locations(document: Document, refs: list[dict]) -> list[dict]:
    """Convert internal zero-based refs into one-based per-chapter spans."""
    groups = []
    for ref in refs:
        chapter, paragraph = ref["chapter"], ref["paragraph"] + 1
        if groups and groups[-1]["chapter"] == chapter + 1 and groups[-1]["stop"] + 1 == paragraph:
            groups[-1]["stop"] = paragraph
        else:
            entry = document.chapters[chapter]
            groups.append({"chapter": chapter + 1, "title": entry.title, "locator": entry.locator,
                           "start": paragraph, "stop": paragraph})
    return groups


def _chapter_spans(document: Document, chapters: list[int]) -> list[dict]:
    return [
        {"chapter": index + 1, "title": document.chapters[index].title, "locator": document.chapters[index].locator,
         "start": 1, "stop": len(document.chapters[index].paragraphs)}
        for index in chapters if 0 <= index < len(document.chapters)
    ]


def queue(source: Document, target: Document, alignment: dict) -> list[dict]:
    """Keep inferred spans separate from unmatched windows and chapter context."""
    docs = {"source": source, "target": target}
    rows = []
    for warning in alignment.get("review_windows", []):
        item = {"kind": warning["reason"]}
        for side, doc in docs.items():
            chapters = warning.get(side + "_chapters", [])
            if chapters and side in warning:
                refs = [{"chapter": idx, "paragraph": j} for idx in chapters for j in range(len(doc.chapters[idx].paragraphs))]
                lo, hi = warning[side]
                item[side] = _locations(doc, refs[lo:hi])
            else:
                item[side] = _chapter_spans(doc, chapters)
        rows.append(item)
    for region in alignment.get("unmatched_paragraph_ranges", []):
        side, idx = region["side"], region["chapter"]
        opposite = "target" if side == "source" else "source"
        # The opposite chapter is only a search area. A gap has no inferred
        # counterpart, so do not pair it with nearby text as evidence.
        chapter_context = next((pair.get(opposite + "_chapters", []) for pair in alignment["chapter_pairs"]
                                if idx in pair.get(side + "_chapters", [])), [])
        refs = [{"chapter": idx, "paragraph": i} for i in range(region["start"], region["end"])]
        rows.append({"kind": region["reason"], side: _locations(docs[side], refs), opposite: [],
                     "context": {opposite: _chapter_spans(docs[opposite], chapter_context)}})
    for confidence in ("low", "medium"):
        for pair in alignment.get("paragraph_pairs", []):
            if pair["confidence"] == confidence:
                rows.append({"kind": confidence, "score": pair["score"], "method": pair["method"],
                             **{side: _locations(doc, pair.get(side + "_refs", [])) for side, doc in docs.items()}})
    return [dict(row, id=f"a{index:06}") for index, row in enumerate(rows, 1)]


def _excerpt(doc: Document, span: dict) -> str:
    chapter = doc.chapters[span["chapter"] - 1]
    left, right = span["start"] - 1, span["stop"]
    # Give short first/last examples for an extensive omitted range.
    selected = sorted({left, right - 1})
    return "\n".join(f"- p{i + 1} {chapter.paragraphs[i][:260]}" for i in selected if left <= i < right)


def write_review(project: Path, source: Document, target: Document, alignment: dict, limit: int) -> dict:
    rows = queue(source, target, alignment)
    summary = dict(Counter(row["kind"] for row in rows))
    eligible = alignment["identity"]["eligible_for_evidence"]
    body = {"identity": alignment["identity"], "counts": summary, "items": rows}
    path = project / "work"
    write_json(path / "alignment-review.json", body)
    lines = ["# 参考译本对齐审阅", "", f"作品 {source.title} / {target.title}", "",
             f"待核对 {len(rows)} 项，正文显示前 {min(limit, len(rows))} 项。全部位置见 alignment-review.json。",
             "章节和段落编号从 1 开始，区间包括首尾。" if eligible
             else "当前配对仅供预览。请先确认是同一作品，并解决输入问题。", ""]
    for row in rows[:limit]:
        lines.extend([f"## {row['id']} {REASONS.get(row['kind'], row['kind'])}", ""])
        for side, name, doc in (("source", "原文", source), ("target", "译本", target)):
            spans = row.get(side, [])
            for span in spans:
                name_text = re.sub(r"[\r\n]+", " ", span["title"])
                lines.append(f"**{name}** 第 {span['chapter']} 章 {name_text}，第 {span['start']}–{span['stop']} 段。")
                if span["locator"]:
                    lines.append(f"位置 `{span['locator']}`")
                lines.append(_excerpt(doc, span))
            if not spans:
                context = row.get("context", {}).get(side, [])
                overview = "、".join(f"第 {item['chapter']} 章 {item['title']}" for item in context)
                lines.append(f"**{name}** 待寻找对应范围。" + (f"可检查 {overview}。" if overview else ""))
            lines.append("")
    atomic_write_text(path / "alignment-review.md", "\n".join(lines) + "\n")
    return {"count": len(rows), "counts": summary, "shown": min(limit, len(rows))}
