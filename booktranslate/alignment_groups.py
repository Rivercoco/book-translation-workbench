"""Monotonic alignment of chapter and paragraph ranges with explicit coverage."""
from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache
from typing import Any, Callable

from . import align

# These are proposal thresholds, not calibrated probabilities. A lexical match
# with no distinctive shared evidence is never classified as high confidence.
_MAX_GROUP = 3
_MAX_WINDOW = 2000
_NAMES = re.compile(r"(?<![A-Za-z])(?:[A-Z][A-Z0-9]{2,}|[0-9]{2,})(?![A-Za-z])")
_Operation = tuple[int, int, int, int, float]


def _path(
    n: int, m: int, score: Callable[[int, int, int, int], float],
    *, group: int = 1, width: int = 12, gap_cost: float = 0.21,
) -> list[_Operation]:
    """Find an ordered path in a sparse band proportional to both window lengths."""
    if not n or not m:
        return []
    width = max(width, math.ceil(m / n) + group)
    values = {(0, 0): 0.0}
    route = {}
    for i in range(n + 1):
        center = round(i * m / n)
        for j in range(max(0, center - width), min(m, center + width) + 1):
            if i == j == 0:
                continue
            options = []
            if (i - 1, j) in values:
                options.append((values[i - 1, j] - gap_cost, (i - 1, i, j, j, 0.0)))
            if (i, j - 1) in values:
                options.append((values[i, j - 1] - gap_cost, (i, i, j - 1, j, 0.0)))
            for left in range(1, min(group, i) + 1):
                for right in range(1, min(group, j) + 1):
                    prev = (i - left, j - right)
                    if prev not in values:
                        continue
                    quality = score(prev[0], i, prev[1], j)
                    if quality < 0.43:
                        continue
                    # A larger group pays a complexity cost so ordinary aligned
                    # paragraphs remain 1:1 when the evidence is comparable.
                    excess = left + right - 2
                    value = values[prev] + (quality - 0.60) * 1.9 - 0.08 * excess
                    options.append((value, (prev[0], i, prev[1], j, quality)))
            if options:
                values[i, j], route[i, j] = max(options, key=lambda item: item[0])

    path = []
    i, j = n, m
    while (i or j) and (i, j) in route:
        a, b, c, d, quality = route[i, j]
        if a < b and c < d:
            path.append((a, b, c, d, quality))
        i, j = a, c
    return list(reversed(path))


def _manual_groups(
    data: list[dict[str, list[int]]] | None, n: int, m: int,
) -> list[tuple[int, int, int, int]]:
    if data is None:
        return []
    if not isinstance(data, list):
        raise ValueError("chapter map must be a JSON array")
    groups = []
    for item in data:
        if not isinstance(item, dict) or set(item) != {"source", "target"}:
            raise ValueError("chapter map entries need source and target arrays")
        bounds = []
        for key, count in (("source", n), ("target", m)):
            values = item[key]
            if (not isinstance(values, list) or not values or any(type(i) is not int for i in values)
                    or not 1 <= values[0] <= values[-1] <= count
                    or values != list(range(values[0], values[-1] + 1))):
                raise ValueError("chapter map %s must be a contiguous, in-range list of 1-based indices" % key)
            bounds.extend((values[0] - 1, values[-1]))
        groups.append(tuple(bounds))
    groups.sort()
    if any(a[1] > b[0] or a[3] > b[2] for a, b in zip(groups, groups[1:])):
        raise ValueError("chapter map entries must be ordered and non-overlapping")
    return groups


def _chapter_paths(
    source: list[align.Chapter], target: list[align.Chapter], manual: list[tuple[int, int, int, int]],
) -> tuple[list[tuple[_Operation, str]], list[dict[str, Any]]]:
    paths = []
    notes = []
    a = b = 0
    for c, d, e, f in [*manual, (len(source), len(source), len(target), len(target))]:
        left = source[a:c]
        right = target[b:e]
        lc = [align.chapter_number(ch.title) for ch in left]
        rc = [align.chapter_number(ch.title) for ch in right]
        lcount, rcount = Counter(lc), Counter(rc)
        positions = {num: i for i, num in enumerate(rc) if num is not None and rcount[num] == 1}
        anchors = [(i, positions[num]) for i, num in enumerate(lc) if lcount[num] == 1 and num in positions]
        if any(y[1] <= x[1] for x, y in zip(anchors, anchors[1:])):
            notes.append({"reason": "reordered_chapter_anchors", "source_chapters": list(range(a, c)),
                          "target_chapters": list(range(b, e))})
            anchors = []
            reordered = True
        else:
            reordered = False

        if not reordered:
            p = q = 0
            for x, y in [*anchors, (len(left), len(right))]:
                def score(i: int, _j: int, k: int, _l: int) -> float:
                    si, ti = p + i, q + k
                    # Ordinal mismatches cannot be rescued by similar file sizes.
                    if lc[si] is not None and rc[ti] is not None and lc[si] != rc[ti]:
                        return 0.0
                    return align.chapter_score(left[si], right[ti], si, len(left), ti, len(right))

                paths.extend(((a+p+i, a+p+j, b+q+k, b+q+l, quality), "chapter_structure")
                             for i, j, k, l, quality in _path(x-p, y-q, score))
                if x < len(left):
                    paths.append(((a+x, a+x+1, b+y, b+y+1, 1.0), "chapter_number"))
                p, q = x + 1, y + 1
        if c < d:
            paths.append(((c, d, e, f, 1.0), "manual"))
        a, b = d, f
    return paths, notes


def _word_anchors(text: str) -> set[str]:
    return set(_NAMES.findall(text))


def _ratio(left: list[str], right: list[str]) -> float:
    # Median-free ratio adapts across language, typography and edition, and is
    # bounded to prevent a large appendix from changing the expected size too much.
    return max(0.30, min(3.0, sum(map(len, right)) / max(1, sum(map(len, left)))))


def _paragraph_score(a: str, b: str, position: float, ratio: float, shared: bool) -> float:
    expected = max(1, round(len(a) * ratio))
    actual = max(1, len(b))
    length = min(expected, actual) / max(expected, actual)
    sentences_a, sentences_b = align._sentence_count(a), align._sentence_count(b)
    sentences = 1 - abs(sentences_a - sentences_b) / max(sentences_a, sentences_b)
    punctuation = align._cosine(align._punct_counts(a), align._punct_counts(b))
    return 0.44 * length + 0.17 * position + 0.12 * sentences + 0.10 * punctuation + (0.17 if shared else 0.06)


def _paragraph_anchors(left: list[str], right: list[str], ratio: float) -> tuple[list[tuple[int, int]], bool]:
    left_keys, right_keys = list(map(_word_anchors, left)), list(map(_word_anchors, right))
    lc, rc = Counter(word for keys in left_keys for word in keys), Counter(word for keys in right_keys for word in keys)
    positions = {word: i for i, keys in enumerate(right_keys) for word in keys
                 if lc[word] == 1 and rc[word] == 1}
    proposals = []
    for i, keys in enumerate(left_keys):
        hits = {positions[word] for word in keys if word in positions}
        if len(hits) != 1:
            continue
        j = hits.pop()
        expected = max(1.0, len(left[i]) * ratio)
        relative = len(right[j]) / expected
        if 0.55 <= relative <= 1.8:
            proposals.append((i, j))
    unique_targets = Counter(j for _, j in proposals)
    anchors = [(i, j) for i, j in proposals if unique_targets[j] == 1]
    reordered = any(y[1] <= x[1] for x, y in zip(anchors, anchors[1:]))
    return ([] if reordered else anchors), reordered


def _group_text(text: list[str], a: int, b: int) -> str:
    return "\n\n".join(text[a:b])


def _paragraph_paths(
    left: list[str], right: list[str], embedder: Any,
) -> tuple[list[tuple[_Operation, str, Any]], list[dict[str, Any]]]:
    ratio = _ratio(left, right)
    anchors, reordered = _paragraph_anchors(left, right, ratio)
    if reordered:
        return [], [{"reason": "reordered_paragraph_anchors", "source": [0, len(left)], "target": [0, len(right)]}]
    paths = []
    notes = []
    start_a = start_b = 0
    for a, b in [*anchors, (len(left), len(right))]:
        x, y = left[start_a:a], right[start_b:b]
        # A very long window with no anchor is reported, keeping time and memory
        # predictable even when one side has a large appendix or missing volume.
        if max(len(x), len(y)) > _MAX_WINDOW:
            notes.append({"reason": "window_too_large_without_anchor", "source": [start_a, a],
                          "target": [start_b, b]})
        elif x and y:
            @lru_cache(maxsize=None)
            def group_text(side: int, begin: int, end: int) -> tuple[str, set[str]]:
                text = _group_text(x if side == 0 else y, begin, end)
                return text, _word_anchors(text)

            def vector_table(side: int, text: list[str]) -> dict[tuple[int, int], Any]:
                spans = [(i, j) for i in range(len(text)) for j in range(i+1, min(i+_MAX_GROUP, len(text))+1)]
                return dict(zip(spans, embedder.encode([group_text(side, i, j)[0] for i, j in spans])))

            vx, vy = (vector_table(0, x), vector_table(1, y)) if embedder else ({}, {})

            @lru_cache(maxsize=None)
            def compare(i: int, j: int, k: int, l: int) -> tuple[float, bool, float | None]:
                aa, ak = group_text(0, i, j)
                bb, bk = group_text(1, k, l)
                shared = bool(ak & bk)
                position = 1 - abs((i+j)/(2*len(x)) - (k+l)/(2*len(y)))
                value = _paragraph_score(aa, bb, position, ratio, shared)
                semantic = None
                if vx and vy:
                    semantic = max(0.0, align._cosine_vec(vx[i, j], vy[k, l]))
                    value = 0.40 * value + 0.60 * semantic
                return value, shared, semantic

            def score(i: int, j: int, k: int, l: int) -> float:
                return compare(i, j, k, l)[0]

            width = min(45, max(12, int(0.12 * len(y))))
            for i, j, k, l, quality in _path(len(x), len(y), score, group=_MAX_GROUP, width=width):
                _, shared, semantic = compare(i, j, k, l)
                confidence = "medium" if quality >= 0.54 else "low"
                if quality >= 0.76 and (shared or (semantic is not None and semantic >= 0.74
                                                   and getattr(embedder, "name", "") != "hash")):
                    confidence = "high"
                paths.append(((start_a+i, start_a+j, start_b+k, start_b+l, quality), confidence,
                              {"shared_anchor": shared, "semantic_score": semantic}))
        if a < len(left):
            paths.append(((a, a+1, b, b+1, 0.92), "high", {"shared_anchor": True, "semantic_score": None}))
        start_a, start_b = a+1, b+1
    return paths, notes


def _refs(chapters: list[align.Chapter], start: int, stop: int) -> tuple[list[str], list[dict[str, Any]]]:
    text, refs = [], []
    for ci in range(start, stop):
        for pi, paragraph in enumerate(chapters[ci].paragraphs):
            text.append(paragraph)
            refs.append({"chapter": ci, "paragraph": pi, "locator": chapters[ci].locator})
    return text, refs


def pair_record(left: list[str], right: list[str], lrefs: list[dict[str, Any]], rrefs: list[dict[str, Any]],
                op: _Operation, confidence: str, chapter: dict[str, Any],
                method: str, evidence: dict[str, Any]) -> dict[str, Any]:
    a, b, c, d, value = op
    source, target = lrefs[a:b], rrefs[c:d]
    return {
        "chapter_source": source[0]["chapter"], "chapter_target": target[0]["chapter"],
        "source_index": source[0]["paragraph"], "target_index": target[0]["paragraph"],
        "source_refs": source, "target_refs": target,
        "source": _group_text(left, a, b), "target": _group_text(right, c, d),
        "chapter_score": chapter["score"], "chapter_confidence": chapter["confidence"],
        "score": round(value, 4), "confidence": confidence, "method": method, **evidence,
    }


def unresolved(
    source: list[align.Chapter], target: list[align.Chapter], pairs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Account for every unpaired paragraph on both sides, including low score windows."""
    regions = []
    for side, chapters in (("source", source), ("target", target)):
        accepted: set[tuple[int, int]] = set()
        proposed: set[tuple[int, int]] = set()
        for pair in pairs:
            keys = {(ref["chapter"], ref["paragraph"]) for ref in pair[side + "_refs"]}
            proposed.update(keys)
            if pair["confidence"] != "low":
                accepted.update(keys)
        for ci, chapter in enumerate(chapters):
            start = 0
            while start < len(chapter.paragraphs):
                if (ci, start) in accepted:
                    start += 1
                    continue
                reason = "low_confidence" if (ci, start) in proposed else "unpaired"
                end = start + 1
                while end < len(chapter.paragraphs) and (ci, end) not in accepted and (
                    ((ci, end) in proposed) == (reason == "low_confidence")
                ):
                    end += 1
                regions.append({"side": side, "chapter": ci, "start": start, "end": end,
                                "locator": chapter.locator, "reason": reason})
                start = end
    return regions


def align_grouped(
    source: list[align.Chapter], target: list[align.Chapter], embedder: Any = None,
    chapter_map: list[dict[str, list[int]]] | None = None,
) -> dict[str, Any]:
    manual = _manual_groups(chapter_map, len(source), len(target))
    chapter_paths, notes = _chapter_paths(source, target, manual)
    chapter_pairs = []
    pairs = []
    covered_source, covered_target = set(), set()
    for (a, b, c, d, score), method in chapter_paths:
        chapter = {"source_index": a, "target_index": c, "source_chapters": list(range(a, b)),
                   "target_chapters": list(range(c, d)), "score": round(score, 4),
                   "confidence": align._confidence(score), "method": method}
        chapter_pairs.append(chapter)
        covered_source.update(range(a, b))
        covered_target.update(range(c, d))
        left, lrefs = _refs(source, a, b)
        right, rrefs = _refs(target, c, d)
        path, pending = _paragraph_paths(left, right, embedder)
        notes.extend(dict(item, source_chapters=chapter["source_chapters"],
                          target_chapters=chapter["target_chapters"]) for item in pending)
        for op, confidence, evidence in path:
            method = "bilingual_pair_embedding" if embedder else "bilingual_pair_dp"
            pairs.append(pair_record(left, right, lrefs, rrefs, op, confidence, chapter, method, evidence))
    return {
        "alignment_version": 2, "chapter_pairs": chapter_pairs, "paragraph_pairs": pairs,
        "unmatched_source_chapters": sorted(set(range(len(source))) - covered_source),
        "unmatched_target_chapters": sorted(set(range(len(target))) - covered_target),
        "unmatched_paragraph_ranges": unresolved(source, target, pairs),
        "review_windows": notes,
    }
