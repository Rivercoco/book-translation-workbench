"""Record meaningful sentence choices and render an accessible trial review."""
from __future__ import annotations

import re

from lxml import etree

from .labels import locale
from .markup import visible_text

COPY = {
    "zh-Hans": {
        "guide": "试阅时请留意", "tone": "语气", "wording": "用词", "terms": "术语",
        "questions": (
            "旁白和对白的口吻合适吗？哪些人物说话需要更正式、亲近或克制？",
            "哪些句子读起来生硬，或把原文的情绪说重、说轻了？",
            "有哪些人名、地名、简称或专有用语，你希望换一种写法？",
        ),
        "sentences": "需要斟酌的句子", "term_table": "关键术语复核",
        "headers": ("原文与要确认的问题", "候选译法与区别", "当前试阅与选择"),
        "term_headers": ("术语与原文语境", "候选译法及出处", "建议与确认状态"),
        "current": "当前译法", "suggestion": "建议", "confirmed": "已确认", "pending": "待确认",
        "first": "首见写法", "editorial": "译者提议", "custom": "你也可以写下自己的译法或首见标注。",
        "book": "适用于本书同类场景", "passage": "仅此处", "source_link": "查看出处",
    },
    "zh-Hant": {
        "guide": "試閱時請留意", "tone": "語氣", "wording": "用詞", "terms": "術語",
        "questions": (
            "旁白和對白的口吻合適嗎？哪些人物說話需要更正式、親近或克制？",
            "哪些句子讀起來生硬，或把原文的情緒說重、說輕了？",
            "有哪些人名、地名、簡稱或專有用語，你希望換一種寫法？",
        ),
        "sentences": "需要斟酌的句子", "term_table": "關鍵術語複核",
        "headers": ("原文與要確認的問題", "候選譯法與差異", "目前試閱與選擇"),
        "term_headers": ("術語與原文語境", "候選譯法及出處", "建議與確認狀態"),
        "current": "目前譯法", "suggestion": "建議", "confirmed": "已確認", "pending": "待確認",
        "first": "首見寫法", "editorial": "譯者提議", "custom": "你也可以寫下自己的譯法或首見標註。",
        "book": "適用於本書同類場景", "passage": "僅此處", "source_link": "查看出處",
    },
    "en": {
        "guide": "What to look for as you read", "tone": "Tone", "wording": "Wording", "terms": "Terms",
        "questions": (
            "Do the narrator and speakers sound right? Should anyone sound more formal, familiar, or restrained?",
            "Which lines sound awkward or make the emotion stronger or weaker than you expected?",
            "Would you change any names, abbreviations, or other recurring terms?",
        ),
        "sentences": "Sentences to discuss", "term_table": "Terminology review",
        "headers": ("Original and question", "Options and differences", "Current draft and decision"),
        "term_headers": ("Term and original context", "Options and sources", "Suggestion and status"),
        "current": "Current draft", "suggestion": "Suggested", "confirmed": "Confirmed", "pending": "Awaiting review",
        "first": "First mention", "editorial": "Translator's proposal", "custom": "You can supply your own wording or first-mention label.",
        "book": "Similar passages in this book", "passage": "This passage only", "source_link": "View source",
    },
}


def _text(row: dict, key: str, limit: int = 320) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f"sentence review needs a nonempty {key} of at most {limit} characters")
    return value.strip()


def proposals(entries: list, selected: list[dict], previous: list[dict]) -> list[dict]:
    """Validate the entire input against the current excerpt before updating state."""
    if not isinstance(entries, list) or len(entries) > 4:
        raise ValueError("sentence review needs a JSON array of at most four cases")
    index = {row["id"]: visible_text(row["marked"]) for row in selected}
    old = {row["id"]: row for row in previous}
    seen = set()
    result = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("each sentence review case must be an object")
        case, kind = _text(entry, "id", 24), _text(entry, "kind", 16)
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", case) or case in seen or kind not in ("tone", "wording"):
            raise ValueError("sentence review needs a unique ID and a tone or wording kind")
        seen.add(case)
        paragraph, source = _text(entry, "paragraph", 40), _text(entry, "source")
        if source not in index.get(paragraph, ""):
            raise ValueError("sentence review must cite text in its sample paragraph: " + paragraph)
        options = entry.get("options")
        if not isinstance(options, list) or not 2 <= len(options) <= 3 or not all(isinstance(option, dict) for option in options):
            raise ValueError("provide two or three sentence options and explain the difference")
        options = [{"text": _text(option, "text"), "reason": _text(option, "reason", 180)} for option in options]
        if len({option["text"] for option in options}) != len(options):
            raise ValueError("sentence review options must have different wording")
        recommended = entry.get("recommended")
        if recommended is not None and (type(recommended) is not int or not 1 <= recommended <= len(options)):
            raise ValueError("recommended must be an option number starting at 1")
        row = {"id": case, "kind": kind, "paragraph": paragraph, "source": source,
               "question": _text(entry, "question", 180), "options": options, "recommended": recommended}
        previously = old.get(case, {})
        # Reimporting an unchanged proposal keeps a reader's prior decision.
        # If the question, context or wording changed, it needs a fresh answer.
        if "decision" in previously and row == {key: value for key, value in previously.items() if key != "decision"}:
            row["decision"] = previously["decision"]
        result.append(row)
    return result


def decision(rows: list[dict], case: str, text: str, scope: str) -> dict:
    wording = _text({"wording": text}, "wording")
    if scope not in ("book", "passage"):
        raise ValueError("sentence review scope must be passage or book")
    selected = next((row for row in rows if row["id"] == case), None)
    if selected is None:
        raise ValueError("unknown sentence review case: " + case)
    # Accept the reader's own wording as well as the alternatives on display.
    return {"text": wording, "scope": scope}


def check_decisions(rows: list[dict], draft: dict) -> None:
    for row in rows:
        if (selected := row.get("decision")) and selected["text"] not in draft[row["paragraph"]]:
            raise ValueError("chosen sentence wording is missing from the current draft: " + row["id"])


def _table(parent, caption: str, headers: tuple):
    # A small horizontal scroll area keeps real table headers available to
    # screen readers and prevents the entire trial from scrolling sideways.
    container = etree.SubElement(parent, "div", {"class": "review-scroll", "tabindex": "0", "aria-label": caption})
    table = etree.SubElement(container, "table")
    etree.SubElement(table, "caption").text = caption
    header = etree.SubElement(etree.SubElement(table, "thead"), "tr")
    for title in headers:
        etree.SubElement(header, "th", scope="col").text = title
    return etree.SubElement(table, "tbody")


def render(body, target: str, source: str, sentences: list[dict], terms: list[dict], draft: dict,
           guided: bool, empty_reason: str = "") -> None:
    copy = COPY[locale(target)]
    if guided:
        section = etree.SubElement(body, "aside", {"class": "reader-guide"})
        etree.SubElement(section, "h2").text = copy["guide"]
        prompts = etree.SubElement(section, "ul")
        for key, question in zip(("tone", "wording", "terms"), copy["questions"], strict=True):
            item = etree.SubElement(prompts, "li")
            etree.SubElement(item, "strong").text = copy[key]
            item[-1].tail = " · " + question
    if sentences:
        section = etree.SubElement(body, "aside", {"class": "sentence-review"})
        table = _table(section, copy["sentences"], copy["headers"])
        for item in sentences:
            row = etree.SubElement(table, "tr")
            original = etree.SubElement(row, "th", scope="row")
            etree.SubElement(original, "p").text = f'{item["id"]} · {copy[item["kind"]]} · {item["paragraph"]}'
            etree.SubElement(original, "p", lang=source).text = item["source"]
            etree.SubElement(original, "p").text = item["question"]
            listing = etree.SubElement(etree.SubElement(row, "td"), "ul")
            for number, option in enumerate(item["options"], 1):
                label = f'{"ABC"[number-1]} · {option["text"]}'
                note = f' · {copy["suggestion"]}' if number == item["recommended"] else ""
                entry = etree.SubElement(listing, "li")
                etree.SubElement(entry, "strong").text = label + note
                entry[-1].tail = " · " + option["reason"]
            current = etree.SubElement(row, "td")
            visible = draft[item["paragraph"]]
            excerpt = visible[:320] + ("…" if len(visible) > 320 else "")
            etree.SubElement(current, "p").text = f'{copy["current"]} · {excerpt}'
            choice = item.get("decision")
            etree.SubElement(current, "p").text = (
                f'{copy["confirmed"]} · {choice["text"]} · {copy[choice["scope"]]}' if choice else copy["pending"]
            )
    if empty_reason:
        section = etree.SubElement(body, "aside", {"class": "name-review"})
        etree.SubElement(section, "h2").text = copy["term_table"]
        etree.SubElement(section, "p").text = empty_reason
    if terms:
        section = etree.SubElement(body, "aside", {"class": "name-review"})
        if terms[0].get("row_id"):
            etree.SubElement(section, "p").text = copy["custom"]
        table = _table(section, copy["term_table"], copy["term_headers"])
        for item in terms:
            row = etree.SubElement(table, "tr")
            term = etree.SubElement(row, "th", scope="row")
            etree.SubElement(term, "p").text = " · ".join(filter(None, (item.get("row_id"), item["source"])))
            etree.SubElement(term, "p").text = item["reason"]
            if item.get("excerpt"):
                etree.SubElement(term, "p", lang=source).text = f'{item["paragraph"]} · {item["excerpt"]}'
            listing = etree.SubElement(etree.SubElement(row, "td"), "ul")
            options = {option["target"]: option["reason"] for option in item.get("options", [])}
            sourced = {candidate["target"] for candidate in item["candidates"]}
            if item.get("row_id"):
                for alternative in (item["current"], item["suggested"]):
                    if alternative and alternative not in sourced:
                        options.setdefault(alternative, "")
            for label, reason in options.items():
                parts = (label, reason, copy["editorial"] if label not in sourced else "")
                etree.SubElement(listing, "li").text = " · ".join(filter(None, parts))
            for candidate in item["candidates"]:
                for evidence in candidate["evidence"]:
                    entry = etree.SubElement(listing, "li")
                    labels = [candidate["target"], evidence["label"], evidence["locator"],
                              evidence["edition"], evidence["context"]]
                    entry.text = " · ".join(filter(None, labels))
                    if evidence.get("url"):
                        etree.SubElement(entry, "a", href=evidence["url"], rel="noreferrer").text = " · " + copy["source_link"]
            status = etree.SubElement(row, "td")
            etree.SubElement(status, "p").text = f'{copy["current"]} · {item["current"]}'
            if item["suggested"]:
                etree.SubElement(status, "p").text = f'{copy["suggestion"]} · {item["suggested"]}'
            for variant in item.get("first_mention", []):
                etree.SubElement(status, "p").text = f'{copy["first"]} · {variant["source"]} → {variant["text"]}'
            etree.SubElement(status, "p").text = (
                f'{copy["confirmed"]} · {item["decision"]}' if item["decision"] else copy["pending"]
            )
