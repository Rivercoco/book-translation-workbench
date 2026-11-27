from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from typing import Any

from . import glossary as glossary_mod
from .util import now_iso, read_json, write_json

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。！？])\s+")


def _similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.casefold(), b.casefold()).ratio()


def _last_token(value: str) -> str:
    parts = [p for p in re.split(r"\s+", value.strip()) if p]
    return parts[-1].casefold() if parts else ""


def _cooccurrence(text: str, a: str, b: str) -> int:
    pa = glossary_mod._term_pattern(a)
    pb = glossary_mod._term_pattern(b)
    count = 0
    for sentence in _SENTENCE_SPLIT.split(text or ""):
        if pa.search(sentence) and pb.search(sentence):
            count += 1
    return count


def find_pairs(project: str | Path, threshold: float = 0.82, limit: int = 50) -> list[dict[str, Any]]:
    project = Path(project)
    rows = glossary_mod.load(project)
    text = glossary_mod.book_text(project)
    pairs: list[dict[str, Any]] = []
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a = rows[i]
            b = rows[j]
            sa = a["source"]
            sb = b["source"]
            if glossary_mod._norm_source(sa) == glossary_mod._norm_source(sb):
                continue
            sim = _similarity(sa, sb)
            same_last = _last_token(sa) and _last_token(sa) == _last_token(sb)
            contained = sa.casefold() in sb.casefold() or sb.casefold() in sa.casefold()
            if sim < threshold and not same_last and not contained:
                continue
            co = _cooccurrence(text, sa, sb)
            same_target = bool(a.get("target")) and glossary_mod._norm_source(a.get("target")) == glossary_mod._norm_source(b.get("target"))
            if co > 0:
                recommendation = "distinct"
                reason = "两个名字在同一句中出现，作为不同施动者；不能合并"
            elif same_target:
                recommendation = "collision"
                reason = "两个不同来源使用同一中文译名；必须强制区分"
            elif sim >= 0.9:
                recommendation = "possible_alias"
                reason = "拼写高度相似且从不共现；可能是同一人的不同拼写，也可能是两个人"
            else:
                recommendation = "review"
                reason = "姓名形式相近；需要人工确认"
            pairs.append({
                "a": sa,
                "b": sb,
                "a_id": a.get("id"),
                "b_id": b.get("id"),
                "a_target": a.get("target", ""),
                "b_target": b.get("target", ""),
                "similarity": round(sim, 3),
                "cooccurrence": co,
                "same_last_token": bool(same_last),
                "contained": bool(contained),
                "same_target": same_target,
                "recommendation": recommendation,
                "reason": reason,
            })
    order = {"collision": 0, "distinct": 1, "possible_alias": 2, "review": 3}
    pairs.sort(key=lambda p: (order.get(p["recommendation"], 9), -p["cooccurrence"], -p["similarity"]))
    return pairs[:limit]


def collisions(project: str | Path) -> list[dict[str, Any]]:
    project = Path(project)
    rows = glossary_mod.load(project)
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        target = row.get("target", "").strip()
        if not target:
            continue
        groups.setdefault(glossary_mod._norm_source(target), []).append(row)
    out: list[dict[str, Any]] = []
    for _, items in groups.items():
        if len(items) < 2:
            continue
        sources = {glossary_mod._norm_source(item["source"]) for item in items}
        if len(sources) < 2:
            continue
        out.append({
            "target": items[0].get("target", ""),
            "items": [
                {
                    "id": item.get("id"),
                    "source": item.get("source"),
                    "entity_id": item.get("entity_id"),
                    "status": item.get("status"),
                }
                for item in items
            ],
        })
    out.sort(key=lambda g: g["target"])
    return out


def write_reports(project: str | Path, pairs: list[dict[str, Any]], collisions_list: list[dict[str, Any]]) -> dict[str, str]:
    project = Path(project)
    entity_json = {
        "generated_at": now_iso(),
        "pairs": pairs,
        "collisions": collisions_list,
    }
    write_json(project / "entity-report.json", entity_json)

    lines = [
        "# 实体与译名碰撞报告",
        "",
        "本报告只给证据和建议，不自动合并。默认保持分开；合并需要正证或用户确认。",
        "",
        "## 相似姓名对",
        "",
    ]
    if not pairs:
        lines.append("（无）")
    for pair in pairs:
        lines.append("### %s / %s" % (pair["a"], pair["b"]))
        lines.append("")
        lines.append("- 相似度: %s" % pair["similarity"])
        lines.append("- 同句共现: %s" % pair["cooccurrence"])
        lines.append("- 当前译名: %s / %s" % (pair["a_target"] or "（空）", pair["b_target"] or "（空）"))
        lines.append("- 建议: %s" % pair["recommendation"])
        lines.append("- 理由: %s" % pair["reason"])
        lines.append("")

    lines.extend(["## 译名碰撞", ""])
    if not collisions_list:
        lines.append("（无）")
    for group in collisions_list:
        lines.append("### %s" % group["target"])
        lines.append("")
        for item in group["items"]:
            lines.append("- %s（%s，entity=%s，status=%s）" % (
                item.get("source"), item.get("id"), item.get("entity_id"), item.get("status")))
        lines.append("- 建议: 至少为一个角色改译名（不同汉字/加姓氏/保留原文），避免读者混淆")
        lines.append("")

    report = project / "entity-report.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"entity_json": str(project / "entity-report.json"), "entity_md": str(report)}
