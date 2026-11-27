"""Constrained model adjudication of unpaired or low-confidence paragraph windows."""
from __future__ import annotations

import math
from typing import Any

from . import align
from .alignment_groups import _refs, pair_record, unresolved
from .budget import BudgetExceeded

_WINDOW_SIZE = 16
_Ref = tuple[int, int]


def _ref_key(ref: dict[str, Any]) -> _Ref:
    return ref["chapter"], ref["paragraph"]


def _old_refs(pair: dict[str, Any], side: str) -> list[dict[str, Any]]:
    value = pair.get(side + "_refs")
    if value is not None:
        return value
    return [{"chapter": pair["chapter_" + side], "paragraph": pair[side + "_index"], "locator": ""}]


def _span(item: dict[str, Any], side: str, count: int) -> tuple[int, int]:
    value = item.get(side + "_span")
    if value is None:
        value = item.get(side + "_index")
        if type(value) is not int:
            raise ValueError("missing integer paragraph index")
        value = [value, value + 1]
    if (not isinstance(value, list) or len(value) != 2 or any(type(i) is not int for i in value)
            or not 0 <= value[0] < value[1] <= count or value[1] - value[0] > 3):
        raise ValueError("model span is out of range or non-contiguous")
    return value[0], value[1]


def _validated(items: Any, n: int, m: int) -> list[tuple[int, int, int, int, float]]:
    if not isinstance(items, list):
        raise ValueError("model response is not a list of paragraph spans")
    spans = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("model span entry is not an object")
        a, b = _span(item, "source", n)
        c, d = _span(item, "target", m)
        raw = item.get("confidence", 0.6)
        if type(raw) not in {float, int} or not math.isfinite(raw) or not 0 <= raw <= 1:
            raise ValueError("model confidence is invalid")
        spans.append((a, b, c, d, float(raw)))
    spans.sort()
    if any(x[1] > y[0] or x[3] > y[2] for x, y in zip(spans, spans[1:])):
        raise ValueError("model spans overlap, repeat or cross")
    return [item for item in spans if item[4] >= 0.55]


def _window_slices(a: int, b: int, c: int, d: int):
    steps = max(1, math.ceil(max(b - a, d - c) / _WINDOW_SIZE))
    for j in range(steps):
        low_a, high_a = a + j * (b-a)//steps, a + (j+1) * (b-a)//steps
        low_b, high_b = c + j * (d-c)//steps, c + (j+1) * (d-c)//steps
        if low_a < high_a and low_b < high_b:
            yield low_a, high_a, low_b, high_b


def _conflicts(left: tuple[int, int, int, int], right: tuple[int, int, int, int]) -> bool:
    return not ((left[1] <= right[0] and left[3] <= right[2])
                or (right[1] <= left[0] and right[3] <= left[2]))


def refine(
    aligned: dict[str, Any], source: list[align.Chapter], target: list[align.Chapter], provider: Any,
) -> dict[str, Any]:
    pairs = [dict(pair, source_refs=_old_refs(pair, "source"), target_refs=_old_refs(pair, "target"))
             for pair in aligned.get("paragraph_pairs", [])]
    diagnostics = list(aligned.get("review_windows", []))
    refined = []
    for chapter in aligned.get("chapter_pairs", []):
        lchapters = chapter.get("source_chapters", [chapter["source_index"]])
        rchapters = chapter.get("target_chapters", [chapter["target_index"]])
        if any(row["reason"] == "reordered_paragraph_anchors" and row.get("source_chapters") == lchapters
               for row in diagnostics):
            continue  # A non-monotonic version difference needs an explicit user mapping.
        left, lrefs = _refs(source, lchapters[0], lchapters[-1] + 1)
        right, rrefs = _refs(target, rchapters[0], rchapters[-1] + 1)
        li = {_ref_key(ref): i for i, ref in enumerate(lrefs)}
        ri = {_ref_key(ref): i for i, ref in enumerate(rrefs)}

        def bounds(pair: dict[str, Any]) -> tuple[int, int, int, int]:
            a, b = (li[_ref_key(pair["source_refs"][pos])] for pos in (0, -1))
            c, d = (ri[_ref_key(pair["target_refs"][pos])] for pos in (0, -1))
            return a, b + 1, c, d + 1

        group = [pair for pair in pairs if pair["chapter_source"] in lchapters and pair["chapter_target"] in rchapters]
        fixed = sorted(bounds(pair) for pair in group if pair["confidence"] != "low")
        a = c = 0
        added = []
        for b, next_a, d, next_c in [*fixed, (len(left), len(left), len(right), len(right))]:
            for lo_a, hi_a, lo_b, hi_b in _window_slices(a, b, c, d):
                try:
                    response = provider.align_paragraphs(left[lo_a:hi_a], right[lo_b:hi_b])
                    checked = _validated(response, hi_a - lo_a, hi_b - lo_b)
                except BudgetExceeded:
                    raise
                except Exception as exc:
                    diagnostics.append({"reason": "local_refinement_rejected", "source_chapters": lchapters,
                                        "target_chapters": rchapters, "source": [lo_a, hi_a],
                                        "target": [lo_b, hi_b], "detail": type(exc).__name__})
                    continue
                for i, j, k, l, value in checked:
                    op = (lo_a+i, lo_a+j, lo_b+k, lo_b+l, value)
                    added.append(pair_record(left, right, lrefs, rrefs, op, "medium", chapter,
                                             "bilingual_pair_llm", {"adjudicated_window": True}))
            a, c = next_a, next_c
        if added:
            new_bounds = [bounds(pair) for pair in added]
            # A partial model response may supersede only low pairs conflicting
            # with a validated proposal. Other low and all fixed pairs survive.
            replaced = {id(pair) for pair in group if pair["confidence"] == "low"
                        and any(_conflicts(bounds(pair), new) for new in new_bounds)}
            pairs = [pair for pair in pairs if id(pair) not in replaced] + added
            refined.extend(lchapters)

    pairs.sort(key=lambda pair: (pair["chapter_source"], pair["source_index"]))
    return dict(aligned, paragraph_pairs=pairs, llm_chapters=sorted(set(refined)),
                unmatched_paragraph_ranges=unresolved(source, target, pairs), review_windows=diagnostics)
