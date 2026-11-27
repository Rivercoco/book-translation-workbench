"""Reader-facing labels for Traditional/Simplified Chinese and English."""
from __future__ import annotations


def locale(tag: str) -> str:
    parts = tag.lower().split("-")
    if parts[0] != "zh":
        return "en"
    return "zh-Hant" if {"hant", "tw", "hk", "mo"}.intersection(parts) else "zh-Hans"


def preview_notice(tag: str) -> str:
    return {
        "zh-Hans": "【预览：可能含未译原文或模拟译文】",
        "zh-Hant": "【預覽：可能含未譯原文或模擬譯文】",
        "en": "[Preview: may contain untranslated source or mock translations]",
    }[locale(tag)]


def edition_suffix(tag: str, source: str, bilingual: bool, preview: bool) -> str:
    lang = locale(tag)
    pair = source.lower().startswith("en")
    bilingual_label = {
        "zh-Hans": "（中英对照）" if pair else "（双语对照）",
        "zh-Hant": "（中英對照）" if pair else "（雙語對照）",
        "en": " (bilingual)",
    }
    preview_label = {"zh-Hans": "（试译）", "zh-Hant": "（試譯）", "en": " (preview)"}
    return (bilingual_label[lang] if bilingual else "") + (preview_label[lang] if preview else "")


def text_roles(tag: str) -> tuple[str, str, str]:
    return {
        "zh-Hans": ("【原文】", "【译文】", "【缺译，原文】"),
        "zh-Hant": ("【原文】", "【譯文】", "【缺譯，原文】"),
        "en": ("[Source] ", "[Translation] ", "[Untranslated source] "),
    }[locale(tag)]
