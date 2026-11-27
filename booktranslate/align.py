from __future__ import annotations

import math
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

_DIGITS = re.compile(r"\d+")
_CN_NUM = re.compile(r"[零〇一二三四五六七八九十百千两]+")
_PUNCT = re.compile(r"[,.!?;:，。！？；：、\"“”'‘’()（）\[\]【】]")

_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000}
_EN_NUM = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}


def _cn_to_int(text: str) -> int:
    total = 0
    section = 0
    number = 0
    for char in text:
        if char in _CN_DIGIT:
            number = _CN_DIGIT[char]
        elif char in _CN_UNIT:
            unit = _CN_UNIT[char]
            section += (number or 1) * unit
            number = 0
    return section + number


def _number_tokens(text: str) -> set[int]:
    out: set[int] = set()
    for value in _DIGITS.findall(text or ""):
        try:
            out.add(int(value))
        except ValueError:
            pass
    for value in _CN_NUM.findall(text or ""):
        number = _cn_to_int(value)
        if number:
            out.add(number)
    for word in re.findall(r"[A-Za-z]+", text or ""):
        number = _EN_NUM.get(word.casefold())
        if number:
            out.add(number)
    return out


def chapter_number(title: str) -> int | None:
    """Return a single chapter anchor from a standalone heading, including compounds."""
    chinese = re.fullmatch(r"第\s*([0-9０-９零〇一二三四五六七八九十百千两]+)\s*[章回]", title.strip())
    if chinese:
        value = chinese[1]
        return int(value) if value.isdecimal() else _cn_to_int(value)
    english = re.fullmatch(r"chapter\s+([\w -]+)", title.strip(), re.IGNORECASE)
    if not english:
        return None
    value = english[1].strip().casefold()
    if value.isdecimal():
        return int(value)
    words = re.findall(r"[a-z]+", value)
    if words and all(word in _EN_NUM for word in words):
        return sum(_EN_NUM[word] for word in words)
    roman = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
    if re.fullmatch(r"m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})", value):
        return sum(-roman[c] if i + 1 < len(value) and roman[c] < roman[value[i + 1]] else roman[c]
                   for i, c in enumerate(value))
    return None


@dataclass
class Chapter:
    title: str
    paragraphs: list[str]
    locator: str = ""


def _digits(text: str) -> set[str]:
    return set(_DIGITS.findall(text or ""))


def _punct_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for char in _PUNCT.findall(text or ""):
        counts[char] = counts.get(char, 0) + 1
    return counts


def _cosine(a: dict[str, int], b: dict[str, int]) -> float:
    if not a or not b:
        return 0.5
    keys = set(a) | set(b)
    dot = sum(a.get(k, 0) * b.get(k, 0) for k in keys)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    if na == 0 or nb == 0:
        return 0.5
    return dot / (na * nb)


def _digit_score(a: str, b: str) -> float:
    da, db = _digits(a), _digits(b)
    if not da and not db:
        return 0.5
    if not da or not db:
        return 0.0
    return len(da & db) / len(da | db)


def _length_score(a: str, b: str, target_factor: float = 0.6) -> float:
    la = max(1, len(a or ""))
    lb = max(1, int(len(b or "") * target_factor))
    return min(la, lb) / max(la, lb)


def _position_score(i: int, n: int, j: int, m: int) -> float:
    if n <= 0 or m <= 0:
        return 0.5
    return 1.0 - abs((i / n) - (j / m))


def _sentence_count(text: str) -> int:
    return max(1, len(re.findall(r"[.!?。！？]+", text or "")) + 1)


def _cosine_vec(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


def paragraph_score(a: str, b: str, i: int, n: int, j: int, m: int) -> float:
    """Lexical/structural similarity for a source/target paragraph pair."""
    length = _length_score(a, b)
    position = _position_score(i, n, j, m)
    digits = _digit_score(a, b)
    punct = _cosine(_punct_counts(a), _punct_counts(b))
    sentences = 1.0 - abs(_sentence_count(a) - _sentence_count(b)) / max(_sentence_count(a), _sentence_count(b))
    return 0.35 * length + 0.25 * position + 0.15 * digits + 0.15 * punct + 0.10 * sentences


def chapter_score(a: Chapter, b: Chapter, i: int, n: int, j: int, m: int) -> float:
    title_ratio = SequenceMatcher(None, a.title.casefold(), b.title.casefold()).ratio()
    na, nb = _number_tokens(a.title), _number_tokens(b.title)
    if na and nb:
        numbers = len(na & nb) / len(na | nb)
    elif not na and not nb:
        numbers = 0.35
    else:
        numbers = 0.0
    count_ratio = min(len(a.paragraphs), len(b.paragraphs)) / max(1, max(len(a.paragraphs), len(b.paragraphs)))
    position = _position_score(i, n, j, m)
    first = 0.0
    if a.paragraphs and b.paragraphs:
        first = _length_score(a.paragraphs[0], b.paragraphs[0])
    return 0.45 * numbers + 0.15 * title_ratio + 0.20 * count_ratio + 0.10 * position + 0.10 * first


def _confidence(score: float) -> str:
    if score >= 0.62:
        return "high"
    if score >= 0.45:
        return "medium"
    return "low"


def _dp_align(
    n: int,
    m: int,
    score_fn,
    gap_penalty: float = -0.55,
    band: int | None = None,
    min_score: float = 0.30,
) -> list[dict[str, Any]]:
    if n == 0 or m == 0:
        return []
    if band is None:
        band = max(12, int(0.30 * max(n, m)))
    neg = -1e9
    dp = [[neg] * (m + 1) for _ in range(n + 1)]
    bt: list[list[str | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            if i == 0 and j == 0:
                continue
            if band is not None and abs(i - j) > band:
                continue
            best = neg
            op: str | None = None
            if i > 0 and j > 0:
                value = dp[i - 1][j - 1] + score_fn(i - 1, j - 1)
                if value > best:
                    best, op = value, "match"
            if i > 0:
                value = dp[i - 1][j] + gap_penalty
                if value > best:
                    best, op = value, "up"
            if j > 0:
                value = dp[i][j - 1] + gap_penalty
                if value > best:
                    best, op = value, "left"
            dp[i][j] = best
            bt[i][j] = op

    pairs: list[dict[str, Any]] = []
    i, j = n, m
    while i > 0 or j > 0:
        op = bt[i][j]
        if op == "match":
            score = score_fn(i - 1, j - 1)
            if score >= min_score:
                pairs.append({
                    "source_index": i - 1,
                    "target_index": j - 1,
                    "score": round(score, 4),
                    "confidence": _confidence(score),
                })
            i -= 1
            j -= 1
        elif op == "up":
            i -= 1
        elif op == "left":
            j -= 1
        else:
            break
    pairs.reverse()
    return pairs


def align_paragraphs(
    source: list[str],
    target: list[str],
    band: int | None = None,
    embedder: Any = None,
) -> list[dict[str, Any]]:
    n, m = len(source), len(target)
    if embedder is None:
        return _dp_align(
            n, m,
            lambda i, j: paragraph_score(source[i], target[j], i, n, j, m),
            band=band,
        )
    source_vectors = embedder.encode(source)
    target_vectors = embedder.encode(target)
    return _dp_align(
        n, m,
        lambda i, j: (
            0.55 * paragraph_score(source[i], target[j], i, n, j, m)
            + 0.45 * _cosine_vec(source_vectors[i], target_vectors[j])
        ),
        band=band,
    )


def align_chapters(source: list[Chapter], target: list[Chapter], band: int | None = None) -> list[dict[str, Any]]:
    n, m = len(source), len(target)
    return _dp_align(
        n, m,
        lambda i, j: chapter_score(source[i], target[j], i, n, j, m),
        band=band,
    )


def align_documents(source: list[Chapter], target: list[Chapter], embedder: Any = None, *,
                    grouped: bool = False,
                    chapter_map: list[dict[str, list[int]]] | None = None) -> dict[str, Any]:
    if grouped or chapter_map is not None:
        from .alignment_groups import align_grouped
        return align_grouped(source, target, embedder, chapter_map)
    chapter_pairs = align_chapters(source, target)
    pairs: list[dict[str, Any]] = []
    unmatched_source: list[int] = []
    matched_source = {item["source_index"] for item in chapter_pairs}
    for index in range(len(source)):
        if index not in matched_source:
            unmatched_source.append(index)
    for item in chapter_pairs:
        sci = item["source_index"]
        tci = item["target_index"]
        source_chapter = source[sci]
        target_chapter = target[tci]
        paragraph_pairs = align_paragraphs(
            source_chapter.paragraphs, target_chapter.paragraphs, embedder=embedder)
        for pair in paragraph_pairs:
            pairs.append({
                "chapter_source": sci,
                "chapter_target": tci,
                "chapter_score": item["score"],
                "chapter_confidence": item["confidence"],
                "source_index": pair["source_index"],
                "target_index": pair["target_index"],
                "source": source_chapter.paragraphs[pair["source_index"]],
                "target": target_chapter.paragraphs[pair["target_index"]],
                "score": pair["score"],
                "confidence": pair["confidence"],
            })
    return {
        "chapter_pairs": chapter_pairs,
        "paragraph_pairs": pairs,
        "unmatched_source_chapters": unmatched_source,
    }
