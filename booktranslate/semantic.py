"""Cheap bilingual checks and a source-linked queue for semantic review."""
from __future__ import annotations

from decimal import Decimal
import re
from typing import Any
import unicodedata

_NUMBER = re.compile(r"(?<![A-Za-z0-9.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?![A-Za-z0-9]|\.\d)")
_VERSION = re.compile(r"\b[rv](\d+\.\d+)\b", re.I)
_EURO_DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_ZH_DATE = re.compile(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日")
_CHINESE = re.compile(r"[零〇一二两三四五六七八九十百千万亿]+(?:点[零〇一二两三四五六七八九]+)?")
_DIGITS = {key: value for value, group in enumerate(("零〇", "一", "二两", "三", "四", "五", "六", "七", "八", "九")) for key in group}
_SCALES = {"十": 10, "百": 100, "千": 1000, "万": 10000, "亿": 100000000}
_EN_NEG = re.compile(r"\b(?:not|never|no|nothing|nobody|neither|without|cannot|\w+n['’]t)\b", re.I)
_ZH_NEG = re.compile(r"没有|毫无|未曾|从未|并未|不能|并非|并不|绝不|不会|不了|没|无|不见|不可|不再|不知|不想|不(?:是|做|敢|愿|肯|让)|未[能必有见到免]")
# A lexical discrepancy is useful when a clause explicitly negates a
# proposition. Modifiers like "invisible", "without" and "not to comment"
# commonly have affirmative equivalents and are left to editorial sampling.
_EN_EXPLICIT_NEG = re.compile(
    r"\b(?:never|cannot|\w+n['’]t|(?:do|does|did|is|are|was|were|has|have|had|will|would|can|could|should|must)\s+not)\b"
    r"|^\W*no\s+(?=\w)", re.I,
)
_ZH_EXPLICIT_NEG = re.compile(r"没有|毫无|未曾|从未|并未|不能|并非|并不|绝不|不会|不是|不再")
_FULL_TURN = re.compile(r"\b360\s*(?:°|degrees?\b)", re.I)
_VESSEL_PURSUIT = re.compile(
    r"\b(?:clos(?:e[sd]?|ing)\s+in\s+on|chas(?:e[sd]?|ing)|pursu(?:e[sd]?|ing))\s+"
    r"(?:[A-Za-z]+(?:[’'-][A-Za-z]+)?\s+){0,4}(?:ship|ships|freighter|frigate|vessel|craft|boat)\b", re.I,
)
_PURSUIT_ZH = re.compile(r"追赶|追击|追上|尾随|逼近|追近|追逐|迫近|越追|追向|追了|靠近")
_VESSEL_ZH = re.compile(r"舰|船|艇|飞行器|号")
# Normalize only the glyph variants used by the QA dictionaries. This
# affects comparison text, not the manuscript or the saved translation.
_ZH_COMPARE = str.maketrans("兩萬億點沒無從並絕會見讓鐘時頭", "两万亿点没无从并绝会见让钟时头")
_DIALOGUE = re.compile(r"[“”\"「」『』]")
_SPEECH = re.compile(r"\b(?:said|asked|replied|shouted|answered|whispered)\b", re.I)
_ACTION = re.compile(r"\b(?:hit|shot|struck|died|killed|fired|opened|closed|took|left|fell|ran|gave|heard|saw|ordered|found)\b", re.I)
_UNITS = {
    "mile": (r"miles?", r"英里"),
    "kilometer": (r"km|kilomet(?:er|re)s?", r"公里|千米|km"),
    "meter": (r"met(?:er|re)s?", r"米|公尺"),
    "second": (r"seconds?|secs?", r"秒"),
    "minute": (r"minutes?|mins?", r"分钟|分"),
    "hour": (r"hours?|hrs?", r"小时|钟头"),
    "percent": (r"%|percent", r"%|百分之"),
}


def _chinese_number(text: str) -> Decimal:
    """Map common written Chinese integers and decimal digits to a value."""
    whole, _, fractional = text.partition("点")
    if all(char in _DIGITS for char in whole):
        whole_value = int("".join(str(_DIGITS[char]) for char in whole))
    else:
        total = section = digit = 0
        for char in whole:
            if char in _DIGITS:
                digit = _DIGITS[char]
                continue
            scale = _SCALES[char]
            if scale < 10000:
                section += (digit or 1) * scale
            else:
                total += (section + digit or 1) * scale
                section = 0
            digit = 0
        whole_value = total + section + digit
    decimal = "".join(str(_DIGITS[char]) for char in fractional)
    return Decimal(f"{whole_value}.{decimal}" if decimal else whole_value)


def risks(source: str, target: str, *, english_to_chinese: bool) -> list[tuple[str, str]]:
    """Return signals for review, leaving conversions and other ambiguity to a reviewer."""
    source = unicodedata.normalize("NFKC", source)
    target = unicodedata.normalize("NFKC", target)
    if english_to_chinese:
        target = target.translate(_ZH_COMPARE)
    result = []
    dates = {(int(y), int(m), int(d)) for d, m, y in _EURO_DATE.findall(source) if 1 <= int(m) <= 12 and 1 <= int(d) <= 31}
    if dates:
        target_dates = {(int(y), int(m), int(d)) for d, m, y in _EURO_DATE.findall(target)}
        target_dates.update((int(y), int(m), int(d)) for y, m, d in _ZH_DATE.findall(target))
        if dates - target_dates:
            result.append(("date", "请核对日期"))
        source = _EURO_DATE.sub("", source)
        target = _ZH_DATE.sub("", _EURO_DATE.sub("", target))
    src_numbers = {Decimal(m.group().replace(",", "")) for m in _NUMBER.finditer(_VERSION.sub(r"\1", source))}
    dst_numbers = {Decimal(m.group().replace(",", "")) for m in _NUMBER.finditer(_VERSION.sub(r"\1", target))}
    if english_to_chinese:
        dst_numbers.update(_chinese_number(m.group()) for m in _CHINESE.finditer(target))
    missing = src_numbers - dst_numbers
    if english_to_chinese and re.search(r"四面八方|全方位|一整圈|全周", target) and _FULL_TURN.search(source):
        # Preserve any independent use of the number elsewhere in the source.
        if not any(Decimal(m.group().replace(",", "")) == 360 for m in _NUMBER.finditer(_FULL_TURN.sub("", source))):
            missing.discard(Decimal(360))
    if missing:
        result.append(("number", "核对原文数值 " + "、".join(str(number) for number in sorted(missing))))
    if english_to_chinese:
        for en, zh in _UNITS.values():
            if re.search(r"(?<!\w)\d+(?:\.\d+)?\s*(?:" + en + r")(?!\w)", source, re.I):
                if not re.search(zh, target, re.I):
                    result.append(("unit", "请核对单位或换算"))
                    break
        # Restrict polarity checks to straightforward clauses, where opposite
        # wording is particularly expensive to miss and cheap to verify.
        words = re.findall(r"[A-Za-z]+", source)
        explicit_mismatch = ((_EN_EXPLICIT_NEG.search(source) and not _ZH_NEG.search(target))
                             or (_ZH_EXPLICIT_NEG.search(target) and not _EN_NEG.search(source)))
        if 5 <= len(words) <= 30 and explicit_mismatch:
            result.append(("polarity", "请核对否定、双重否定或意译是否改变原意"))
        if scene := _VESSEL_PURSUIT.search(source):
            pursuit_clauses = [clause for clause in re.split(r"[。.!?;,\n]", target) if _PURSUIT_ZH.search(clause)]
            # A vessel elsewhere in the paragraph may be the pursuer. Check
            # the translated pursuit clause and let a reviewer accept anaphora.
            if pursuit_clauses and not any(_VESSEL_ZH.search(clause) for clause in pursuit_clauses):
                result.append(("clause_object", "核对追击对象是否保留 · " + scene.group()))
    return result


def localized_original_title(source: str, target: str) -> bool:
    """A localized 'Original title:' label may intentionally retain its value."""
    prefix = re.fullmatch(r"\s*Original title:\s*(\S.*?)\s*", source, re.I)
    label = re.fullmatch(r"\s*(?:原书名|原書名|原名|原文書名|原文书名)\s*[:：]\s*(\S.*?)\s*", target)
    return bool(prefix and label and prefix[1] == label[1])


def sample_kind(source: str) -> str:
    if _DIALOGUE.search(source) and (_SPEECH.search(source) or _ACTION.search(source)):
        return "speaker"
    return "action" if _ACTION.search(source) else ""


def item(chapter: str, pid: str, code: str, note: str, source: str, target: str) -> dict[str, Any]:
    return {"chapter": chapter, "id": pid, "code": code, "note": note, "source": source, "target": target}
