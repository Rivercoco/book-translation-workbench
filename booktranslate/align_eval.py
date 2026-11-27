from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import align


def load_cases(path: str | Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("cases", [])
    return list(data)


def _metrics(pred: set[tuple], truth: set[tuple]) -> dict[str, float]:
    tp = len(pred & truth)
    precision = tp / len(pred) if pred else 0.0
    recall = tp / len(truth) if truth else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "predicted": len(pred),
        "expected": len(truth),
        "matched": tp,
    }


def evaluate_case(case: dict[str, Any]) -> dict[str, Any]:
    source = [align.Chapter(item.get("title", ""), item.get("paragraphs", [])) for item in case.get("source", [])]
    target = [align.Chapter(item.get("title", ""), item.get("paragraphs", [])) for item in case.get("target", [])]
    result = align.align_documents(source, target)

    chapter_pred = {(item["source_index"], item["target_index"]) for item in result["chapter_pairs"]}
    chapter_true = {tuple(item) for item in case.get("expected_chapters", [])}

    paragraph_pred = {
        (item["chapter_source"], item["chapter_target"], item["source_index"], item["target_index"])
        for item in result["paragraph_pairs"]
    }
    paragraph_true = {tuple(item) for item in case.get("expected_paragraphs", [])}

    supported = bool(case.get("supported", True))
    high_medium = {
        (item["chapter_source"], item["chapter_target"], item["source_index"], item["target_index"])
        for item in result["paragraph_pairs"] if item["confidence"] in ("high", "medium")
    }
    return {
        "name": case.get("name", ""),
        "supported": supported,
        "chapter": _metrics(chapter_pred, chapter_true),
        "paragraph": _metrics(paragraph_pred, paragraph_true),
        "paragraph_high_medium": _metrics(high_medium, paragraph_true),
        "quarantined_low": sum(1 for item in result["paragraph_pairs"] if item["confidence"] == "low"),
        "unmatched_source_chapters": result["unmatched_source_chapters"],
    }


def evaluate_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    results = [evaluate_case(case) for case in cases]
    supported = [item for item in results if item["supported"]]
    total_pred = sum(item["paragraph"]["predicted"] for item in supported)
    total_truth = sum(item["paragraph"]["expected"] for item in supported)
    total_match = sum(item["paragraph"]["matched"] for item in supported)
    hm_pred = sum(item["paragraph_high_medium"]["predicted"] for item in supported)
    hm_match = sum(item["paragraph_high_medium"]["matched"] for item in supported)
    return {
        "cases": results,
        "summary": {
            "supported_cases": len(supported),
            "paragraph_micro_precision": round(total_match / total_pred, 4) if total_pred else 0.0,
            "paragraph_micro_recall": round(total_match / total_truth, 4) if total_truth else 0.0,
            "high_medium_precision": round(hm_match / hm_pred, 4) if hm_pred else 0.0,
        },
    }
