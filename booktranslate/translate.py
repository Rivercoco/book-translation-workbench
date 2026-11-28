from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

from . import glossary as glossary_mod
from . import names
from .epub_preflight import require_source_ready
from .llm import InvalidModelOutput
from .markup import placeholder_ok, visible_text
from .util import canonical_json, now_iso, read_json, sha256_text, token_estimate, write_json


# Increment this revision when the translation prompt or response contract changes.
PROMPT_VERSION = 2
FROZEN_STAGES = {"glossary_frozen", "translating", "translated_sample", "translated", "qa_passed", "built"}


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def marked_text(paragraph: dict[str, Any]) -> str:
    return paragraph.get("marked") or paragraph.get("text") or ""


def chunk_paragraphs(paragraphs: list[dict[str, Any]], max_tokens: int = 2200, max_paras: int = 12) -> list[list[dict[str, Any]]]:
    chunks: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_tokens = 0
    for paragraph in paragraphs:
        size = token_estimate(marked_text(paragraph))
        if current and (current_tokens + size > max_tokens or len(current) >= max_paras):
            chunks.append(current)
            current = []
            current_tokens = 0
        current.append(paragraph)
        current_tokens += size
    if current:
        chunks.append(current)
    return chunks


def glossary_frozen(manifest: dict[str, Any]) -> bool:
    return int(manifest.get("glossary_version", 0)) > 0 and manifest.get("stage") in FROZEN_STAGES


def translation_profile(provider: Any, manifest: dict[str, Any]) -> dict[str, Any]:
    profile = {
        "provider": provider.name,
        "model": provider.model,
        # The endpoint differentiates deployments serving the same model name.
        # Hash the complete string so URLs containing credentials never enter metadata.
        "endpoint_hash": sha256_text(getattr(provider, "base_url", "")),
        "max_tokens": getattr(provider, "max_tokens", None),
        "target_lang": manifest.get("book", {}).get("target_lang", "zh-Hans"),
        "prompt_version": PROMPT_VERSION,
    }
    if provider.name == "openai" and profile["target_lang"] != "zh-Hans":
        # Old API builds used a Chinese prompt even when tagged otherwise.
        profile["target_prompt"] = profile["target_lang"]
    style = manifest.get("workflow", {}).get("style")
    if provider.name == "openai" and style:
        profile["style"] = style
    return profile


def chapter_requests(
    project: Path, chapter_id: str, paragraphs: list[dict[str, Any]], rows: list[dict[str, Any]], profile: dict[str, Any],
    draft_records: dict[str, dict[str, str]] | None = None,
    name_plan: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build requests and content keys from the same inputs used by cache and QA."""
    summary_path = project / "work" / "summaries" / (chapter_id + ".md")
    summary = summary_path.read_text(encoding="utf-8").strip() if summary_path.exists() else ""
    from .editorial import context_notes

    requests: list[dict[str, Any]] = []
    cursor = 0
    for chunk in chunk_paragraphs(paragraphs):
        preceding = paragraphs[max(0, cursor - 2):cursor]
        previous = "\n".join(marked_text(p) for p in preceding)
        # Search visible words so an inline tag splitting a name cannot hide it.
        text = "\n".join(p.get("text") or visible_text(marked_text(p)) for p in chunk)
        prior_text = "\n".join(p.get("text") or visible_text(marked_text(p)) for p in preceding)
        hits = glossary_mod.subset_for_text(rows, text)
        relevant_people = glossary_mod.subset_for_text(rows, text + "\n" + prior_text)
        terms = glossary_mod.glossary_lines(hits)
        style = profile.get("style", "")
        context = "\n".join(part for part in (("Reader's style: " + style) if style else "", summary,
                                                glossary_mod.character_card(relevant_people), previous) if part)
        if profile.get("provider") == "openai":
            notes = context_notes(project, chunk)
            if notes:
                excerpt = "\n".join(f'{note["paragraph"]} [{note["kind"]}] {note["text"]}' for note in notes)
                context = "\n".join(filter(None, (context,
                    "Earlier translation notes for context. Idiom examples apply to their original situations:", excerpt)))
        strict_terms = [(row["source"], row["target"], row.get("aliases", "")) for row in hits if row.get("locked") == "true"]
        # The full parsed paragraph includes plain text, inline attributes and source hashes.
        # Do not use the global glossary version here. Unrelated edits should reuse this block.
        inputs = {
            "profile": profile, "source": chunk, "terms": terms, "strict_terms": strict_terms, "context": context,
        }
        # Include authored text only in its own block's identity. Existing
        # remote and mock projects retain their earlier cache keys.
        if draft_records is not None:
            inputs["draft"] = [draft_records.get(p["id"]) for p in chunk]
        if name_plan:
            entries = {p["id"]: name_plan[p["id"]] for p in chunk if p["id"] in name_plan}
            if entries:
                name_terms = dict.fromkeys(
                    f"{source} => {target}" for entry in entries.values() for source, target in entry["terms"]
                )
                terms = [*terms, *name_terms]
                inputs["names"] = entries
        key = sha256_text(canonical_json(inputs)).removeprefix("sha256:")
        requests.append({"key": key, "chunk": chunk, "terms": terms, "context": context})
        cursor += len(chunk)
    return requests


def index_translations(items: Any, expected_ids: set[str]) -> dict[str, str]:
    """Reject duplicate or foreign IDs instead of silently overwriting their text."""
    if not isinstance(items, list):
        raise ValueError("translated paragraphs must be a list")
    indexed: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("text"), str):
            raise ValueError("invalid translation paragraph record")
        pid = item["id"]
        if pid in indexed or pid not in expected_ids:
            raise ValueError("duplicate or unexpected paragraph ID " + pid)
        indexed[pid] = item["text"]
    return indexed


def paragraph_issue(paragraph: dict[str, Any], target: str, mock: bool, allow_untranslated: bool = False) -> str:
    if not target.strip():
        return "empty translation"
    source = marked_text(paragraph)
    if paragraph.get("tokens") and not placeholder_ok(source, target):
        return "placeholder mismatch"
    if any(not (char in "\t\n\r" or 0x20 <= ord(char) <= 0xD7FF or 0xE000 <= ord(char) <= 0xFFFD or 0x10000 <= ord(char) <= 0x10FFFF) for char in target):
        return "invalid text character"
    source_visible = " ".join(visible_text(source).split())
    target_visible = " ".join(visible_text(target).split())
    if source_visible and not target_visible:
        return "empty translation"
    # Let short names/acronyms, numbers and punctuation remain unchanged. An
    # unchanged Latin-script sentence is instead a reliable missing-translation signal.
    if not mock and not allow_untranslated and len(re.findall(r"[A-Za-z]+", source_visible)) >= 2:
        if source_visible == target_visible:
            return "unchanged source sentence"
    return ""


def _translate_chunk(
    provider: Any, chunk: list[dict[str, Any]], terms: list[str], context: str,
) -> list[dict[str, str]]:
    try:
        result = provider.translate(
            [{"id": paragraph["id"], "marked": marked_text(paragraph)} for paragraph in chunk], terms, context,
        )
        try:
            indexed = index_translations(result, {paragraph["id"] for paragraph in chunk})
        except ValueError as exc:
            raise InvalidModelOutput(str(exc)) from exc
    except InvalidModelOutput:
        # Smaller requests can repair malformed JSON or truncation. Transport,
        # configuration and budget failures propagate without splitting or charging again.
        if len(chunk) == 1:
            raise
        midpoint = len(chunk) // 2
        return (
            _translate_chunk(provider, chunk[:midpoint], terms, context)
            + _translate_chunk(provider, chunk[midpoint:], terms, context)
        )

    output: list[dict[str, str]] = []
    for paragraph in chunk:
        pid = paragraph["id"]
        text = indexed.get(pid, "")
        issue = paragraph_issue(paragraph, text, provider.name == "mock")
        if issue:
            if len(chunk) == 1:
                raise InvalidModelOutput("%s: %s" % (pid, issue))
            # Keep good siblings and re-request just the failed paragraph, with
            # the earlier source text retained as context for local coherence.
            context_before = "\n".join(marked_text(item) for item in chunk[:len(output)][-2:])
            repaired = _translate_chunk(provider, [paragraph], terms, "\n".join(filter(None, (context, context_before))))
            output.extend(repaired)
        else:
            output.append({"id": pid, "text": text})
    return output


def _load_cached(path: Path, key: str, chunk: list[dict[str, Any]], mock: bool) -> list[dict[str, str]] | None:
    try:
        cache = read_json(path) or {}
        if not isinstance(cache, dict) or cache.get("key") != key:
            return None
        items = cache.get("paragraphs")
        index = index_translations(items, {paragraph["id"] for paragraph in chunk})
        if all(not paragraph_issue(paragraph, index.get(paragraph["id"], ""), mock) for paragraph in chunk):
            return items
    except ValueError:
        # A malformed cache record is never evidence of a completed block.
        return None
    return None


def _translate_chapter(
    project: Path, provider: Any, chapter_id: str, manifest: dict[str, Any], rows: list[dict[str, Any]], force: bool,
    name_plan: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    paragraphs = read_json(project / "work" / "text" / (chapter_id + ".json"), []) or []
    if not paragraphs:
        raise RuntimeError("chapter not found: " + chapter_id)
    profile = translation_profile(provider, manifest)
    requests = chapter_requests(project, chapter_id, paragraphs, rows, profile, getattr(provider, "drafts", None), name_plan)
    cache_dir = project / "work" / "translation-cache" / chapter_id
    chapter_path = project / "work" / "translations" / (chapter_id + ".json")
    existing: dict[str, Any] = {}
    existing_items: dict[str, str] = {}
    if not force:
        try:
            candidate = read_json(chapter_path, {}) or {}
            if isinstance(candidate, dict) and candidate.get("profile") == profile and isinstance(candidate.get("chunk_keys"), list):
                items = candidate.get("paragraphs")
                # Validate the saved IDs independently of the new chapter. An edit
                # elsewhere can remove an ID without invalidating unchanged blocks.
                if isinstance(items, list):
                    ids = {item.get("id") for item in items if isinstance(item, dict) and isinstance(item.get("id"), str)}
                    existing_items = index_translations(items, ids)
                    existing = candidate
        except ValueError:
            pass
    translated: list[dict[str, str]] = []
    reused = 0
    for request in requests:
        key, chunk = request["key"], request["chunk"]
        path = cache_dir / (key + ".json")
        items = None
        if key in existing.get("chunk_keys", []):
            # Preserve edits made directly to a still-current chapter translation.
            if all(not paragraph_issue(paragraph, existing_items.get(paragraph["id"], ""), provider.name == "mock") for paragraph in chunk):
                items = [{"id": paragraph["id"], "text": existing_items[paragraph["id"]]} for paragraph in chunk]
        if items is None and not force:
            items = _load_cached(path, key, chunk, provider.name == "mock")
        if items is None:
            items = _translate_chunk(provider, chunk, request["terms"], request["context"])
            for item in items:
                if item["id"] in name_plan:
                    item["text"] = names.annotate(item["text"], name_plan[item["id"]])
            # Commit each complete block before moving to the next paid request.
            write_json(path, {"key": key, "paragraphs": items})
        else:
            reused += 1
        translated.extend(items)
        log("  %s: %d/%d paragraphs" % (chapter_id, len(translated), len(paragraphs)))

    hashes = {paragraph["id"]: paragraph.get("source_hash", "") for paragraph in paragraphs}
    payload = {
        "chapter_id": chapter_id,
        "glossary_version": manifest["glossary_version"],
        "profile": profile,
        "provider": provider.name,
        "model": provider.model,
        "created_at": now_iso(),
        "chunk_keys": [request["key"] for request in requests],
        "paragraphs": [dict(item, source_hash=hashes[item["id"]]) for item in translated],
        "warnings": [],
        "reused_blocks": reused,
    }
    write_json(chapter_path, payload)
    return payload


def _translation_inputs(project: Path, *, allow_empty: bool = False) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    manifest = read_json(project / "manifest.json", {}) or {}
    if not glossary_frozen(manifest):
        raise RuntimeError("glossary is not frozen; run: bt glossary apply")
    rows = glossary_mod.load(project)
    if not rows and not allow_empty and not manifest.get("workflow", {}).get("sample_policy"):
        raise RuntimeError("glossary is empty; run glossary extract/review/apply first")
    return manifest, rows


def translate_chapter(
    project: str | Path, provider: Any, chapter_id: str, force: bool = False, budget_usd: float | None = None
) -> dict[str, Any]:
    project = Path(project)
    data = names.config(project)
    manifest, rows = _translation_inputs(project, allow_empty=provider.name == "draft" or bool(data["entities"]))
    provider.target_lang = manifest["book"]["target_lang"]
    if provider.name != "mock":
        require_source_ready(project, manifest)
    if budget_usd is not None:
        provider.configure_budget(project, budget_usd)
    return _translate_chapter(project, provider, chapter_id, manifest, names.legacy_terms(rows, data), force,
                              names.plan(project, manifest, data))


def translate_book(
    project: str | Path, provider: Any, sample: int = 0, force: bool = False, budget_usd: float | None = None,
    *, chapter_ids: set[str] | None = None,
) -> dict[str, Any]:
    project = Path(project)
    data = names.config(project)
    manifest, rows = _translation_inputs(project, allow_empty=provider.name == "draft" or bool(data["entities"]))
    provider.target_lang = manifest["book"]["target_lang"]
    rows = names.legacy_terms(rows, data)
    if provider.name != "mock":
        require_source_ready(project, manifest)
    if sample < 0:
        raise ValueError("--sample must be non-negative")
    all_chapters = manifest.get("chapters", [])
    chapters = all_chapters[:sample] if sample else all_chapters
    if chapter_ids is not None:
        chapters = [ch for ch in chapters if ch["id"] in chapter_ids]
    if not chapters:
        raise RuntimeError("no chapters to translate")
    name_plan = names.plan(project, manifest, data)
    if budget_usd is not None:
        provider.configure_budget(project, budget_usd)

    manifest["stage"] = "translating"
    manifest.pop("handoff", None)
    manifest["provider"] = provider.name
    manifest["model"] = provider.model
    manifest["translation_profile"] = translation_profile(provider, manifest)
    write_json(project / "manifest.json", manifest)

    reused = 0
    for chapter in chapters:
        result = _translate_chapter(project, provider, chapter["id"], manifest, rows, force, name_plan)
        reused += result["reused_blocks"]

    manifest["stage"] = "translated" if len(chapters) == len(all_chapters) else "translated_sample"
    manifest["updated_at"] = now_iso()
    manifest["usage"] = provider.usage.as_dict()
    write_json(project / "manifest.json", manifest)
    return {"chapters": len(chapters), "warnings": 0, "reused_blocks": reused, "usage": manifest["usage"]}
