"""A bounded reading sample, independently reviewed before full translation."""
from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from typing import Any

from lxml import etree

from . import glossary, names, sample_review, semantic, term_evidence, translate
from .deliver import terms, write_terms
from .draft import export_draft, records
from .epub import _set_content
from .epub_preflight import require_source_ready
from .formats import validate_output
from .labels import locale
from .markup import visible_text
from .util import atomic_output, canonical_json, read_json, sha256_text, write_json


def _file(project: Path) -> Path:
    return project / "work" / "sample.json"


def _manifest(project: Path) -> dict:
    manifest = read_json(project / "manifest.json", {}) or {}
    require_source_ready(project, manifest)
    if not manifest.get("chapters"):
        raise ValueError("project has no parsed chapters")
    if manifest.get("workflow", {}).get("sample_policy") == "skip":
        raise ValueError("sample is skipped in this project")
    return manifest


def _chapter(project: Path, cid: str) -> list[dict]:
    return read_json(project / "work" / "text" / (cid + ".json"), [])


def prepare(project: Path, chapter: str | None, start: int | None, count: int) -> dict[str, Any]:
    """Select one contiguous passage with source identity retained for import."""
    manifest = _manifest(project)
    if not 1 <= count <= 40 or (start is not None and start < 1):
        raise ValueError("sample requires a positive start and 1 to 40 paragraphs")
    chapters = [item["id"] for item in manifest["chapters"]]
    if chapter and chapter not in chapters:
        raise ValueError("unknown sample chapter: " + chapter)
    if chapter is None:
        # Favor a substantive chapter over a title page or a short blurb.
        chapter = next((cid for cid in chapters if len(rows := _chapter(project, cid)) >= count
                        and sum(len(p.get("text", "")) for p in rows) >= 350), chapters[0])
    rows = _chapter(project, chapter)
    if start is None:
        first = next((i for i, row in enumerate(rows) if len(row.get("text", "")) >= 60), 0)
        offset = min(first, max(0, len(rows) - count))
    else:
        offset = start - 1
    chosen = rows[offset:offset + count]
    if not chosen:
        raise ValueError("sample range has no paragraphs")
    path = project / "out" / "sample-draft.jsonl"
    identities = [{"id": row["id"], "source_hash": row["source_hash"]} for row in chosen]
    saved = read_json(_file(project), {}) or {}
    # A resumed session can reopen the same excerpt without clearing approval
    # or replacing the reader's unpublished edits in the exchange file.
    if saved.get("chapter") == chapter and saved.get("rows") == identities and path.is_file():
        return saved
    export_draft(project, path, [chapter], ids={p["id"] for p in chosen})
    state = {"chapter": chapter, "rows": identities, "status": "prepared", "draft": str(path)}
    write_json(_file(project), state)
    return state


def _inputs(project: Path) -> tuple[dict, dict, list[dict], dict, list[dict]]:
    manifest = _manifest(project)
    state = read_json(_file(project))
    if not state:
        raise ValueError("prepare a sample first")
    index = {row["id"]: row for row in _chapter(project, state["chapter"])}
    selected = []
    for saved in state["rows"]:
        row = index.get(saved["id"])
        if not row or row.get("source_hash") != saved["source_hash"]:
            raise ValueError("sample source changed; prepare it again")
        selected.append(row)
    config = names.config(project)
    return manifest, state, selected, names.plan(project, manifest, config), names.legacy_terms(glossary.load(project), config)


def annotate_idioms(project: Path, entries: list) -> dict:
    """Record contextual examples for the reader to approve with the sample."""
    _, state, selected, _, _ = _inputs(project)
    index = {row["id"]: visible_text(row["marked"]) for row in selected}
    if not isinstance(entries, list) or len(entries) > 16:
        raise ValueError("sample idioms must be a JSON array of at most sixteen entries")
    normalized = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("sample idiom must be an object")
        keys = ("paragraph", "source", "target", "note")
        if not all(isinstance(entry.get(key), str) and entry[key].strip() for key in keys):
            raise ValueError("sample idiom needs paragraph, source, target and note")
        item = {key: entry[key].strip() for key in keys}
        if item["source"] not in index.get(item["paragraph"], "") or any(len(item[key]) > 320 for key in keys):
            raise ValueError("sample idiom must cite source text in the current excerpt")
        normalized.append(item)
    if normalized != state.get("idioms", []):
        state.update(idioms=normalized, status="prepared")
        write_json(_file(project), state)
    return {"idioms": len(normalized)}


def set_choices(project: Path, data: list) -> dict:
    _, state, selected, _, _ = _inputs(project)
    previous = state.get("sentences", [])
    choices = sample_review.proposals(data, selected, previous)
    if choices != previous:
        state.update(sentences=choices, status="prepared")
        write_json(_file(project), state)
    return {"sentences": choices}


def choose(project: Path, case: str, text: str, scope: str) -> dict:
    _, state, _, _, _ = _inputs(project)
    rows = state.get("sentences", [])
    choice = sample_review.decision(rows, case, text, scope)
    for row in rows:
        if row["id"] == case and row.get("decision") != choice:
            row["decision"] = choice
            state["status"] = "prepared"
            write_json(_file(project), state)
            break
    return {"id": case, "decision": choice}


def _key(project: Path, manifest: dict, state: dict, selected: list[dict], plan: dict, rows: list[dict]) -> str:
    # Reuse the same source, applicable terms and annotation inputs as a
    # regular request, while keeping excerpt API drafts out of final caches.
    requests = translate.chapter_requests(project, state["chapter"], selected, rows,
                                          {"target_lang": manifest["book"]["target_lang"],
                                           "style": manifest.get("workflow", {}).get("style", "")}, name_plan=plan)
    return sha256_text(canonical_json([request["key"] for request in requests]))


def generate(project: Path, provider: Any) -> dict:
    """An explicitly authorized provider can translate only the selected sample."""
    manifest, state, selected, plan, rows = _inputs(project)
    if provider.name == "mock":
        raise ValueError("a reader sample requires authored text or a real provider")
    if not translate.glossary_frozen(manifest):
        raise ValueError("glossary is not frozen; run: bt glossary apply")
    provider.target_lang = manifest["book"]["target_lang"]
    out = {}
    profile = translate.translation_profile(provider, manifest)
    for request in translate.chapter_requests(project, state["chapter"], selected, rows, profile, name_plan=plan):
        for target in translate._translate_chunk(provider, request["chunk"], request["terms"], request["context"]):
            out[target["id"]] = target["text"]
    # Keep a provider identity for a future session without saving the API
    # endpoint URL or its credentials in the project.
    state["api"] = {"key": _key(project, manifest, state, selected, plan, rows), "targets": out,
                    "profile": {key: profile[key] for key in ("provider", "model", "endpoint_hash")}}
    state["status"] = "prepared"
    write_json(_file(project), state)
    return {"paragraphs": len(out)}


def _review(project: Path) -> tuple[dict, dict, list[dict], list[str], list[dict], str]:
    manifest, state, selected, plan, legacy = _inputs(project)
    if not translate.glossary_frozen(manifest):
        raise ValueError("glossary is not frozen; run: bt glossary apply")
    saved = records(project)
    provider = state.get("api", {})
    api = provider.get("targets", {}) if provider.get("key") == _key(project, manifest, state, selected, plan, legacy) else {}
    rendered = []
    for row in selected:
        pid = row["id"]
        draft = saved.get(pid, {})
        text = draft.get("target") if draft.get("source_hash") == row["source_hash"] else api.get(pid)
        if issue := translate.paragraph_issue(row, text or "", mock=False):
            raise ValueError(f"sample paragraph {pid}: {issue}")
        entry = plan.get(pid, {})
        annotated = names.annotate(text, entry)
        visible = visible_text(annotated)
        legacy_locks = glossary.subset_for_text([r for r in legacy if r["locked"] == "true"], row.get("text") or visible_text(row["marked"]))
        for locked in legacy_locks:
            if locked["target"] not in visible:
                raise ValueError(f"sample paragraph {pid}: locked term {locked['target']!r} is missing")
        for target, longer in entry.get("locked", []):
            if names.missing_target(visible, target, longer):
                raise ValueError(f"sample paragraph {pid}: locked name {target!r} is missing")
        for target, note in entry.get("notes", []):
            if visible.count(target + note) != 1:
                raise ValueError(f"sample paragraph {pid}: first-mention label {target + note!r} is missing or repeated")
        rendered.append(annotated)
    by_id = {row["id"]: visible_text(text) for row, text in zip(selected, rendered, strict=True)}
    for item in state.get("idioms", []):
        if item["target"] not in by_id[item["paragraph"]]:
            raise ValueError("sample idiom rendering differs from the draft: " + item["paragraph"])
    sentence_choices = state.get("sentences", [])
    sample_review.check_decisions(sentence_choices, by_id)
    highlights, _ = terms(project, manifest, selected)
    name_review = term_evidence.review(project)
    empty_reason = term_evidence.screening(project)[1] if manifest.get("workflow", {}).get("guided") else ""
    fingerprint = sha256_text(canonical_json([
        state["rows"], manifest["book"]["target_lang"], rendered, highlights,
        manifest.get("workflow", {}).get("style", ""),
        *([state["idioms"]] if state.get("idioms") else []),
        *([name_review] if name_review else []),
        *([empty_reason] if empty_reason else []),
        *([sentence_choices] if sentence_choices else []),
    ]))
    return manifest, state, selected, rendered, name_review, fingerprint


def _safe_tokens(row: dict) -> dict:
    allowed = {"em", "strong", "b", "i", "u", "s", "sup", "sub", "span", "br"}
    # A standalone excerpt has no book assets. Preserve emphasis without
    # carrying over URLs, scripts, images or references into this preview.
    return {key: {"tag": spec["tag"] if spec["tag"] in allowed else "span",
                  "self_closing": spec["self_closing"]}
            for key, spec in row.get("tokens", {}).items()}


def build(project: Path) -> dict:
    manifest, state, selected, rendered, name_review, fingerprint = _review(project)
    screened, empty_reason = term_evidence.screening(project)
    guided = manifest.get("workflow", {}).get("guided", False)
    if guided and not screened:
        raise ValueError("screen key terms with bt names shortlist or record --empty-reason before building the trial")
    book = manifest["book"]
    target = book["target_lang"]
    bilingual = book.get("output_edition") != "target-only"
    title = {"zh-Hans": "试译节选", "zh-Hant": "試譯節選", "en": "Translation sample"}[locale(target)]
    root = etree.Element("html", lang=target)
    head = etree.SubElement(root, "head")
    etree.SubElement(head, "meta", charset="utf-8")
    etree.SubElement(head, "title").text = title
    etree.SubElement(head, "style").text = (
        "body{max-width:42rem;margin:3rem auto;padding:0 1rem;font:1.12rem/1.8 serif}"
        "section,aside{margin:1.25rem 0}p{margin:.25rem 0}.source{color:#526173;font-size:.95em}"
        ".review-scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;min-width:31rem;font-size:.9em}"
        "caption{text-align:left;font-size:1.25em;font-weight:bold;margin:.5rem 0}"
        "th,td{border:1px solid #b7b7b7;padding:.65rem;text-align:left;vertical-align:top;overflow-wrap:anywhere}"
        "th[scope=col]{background:#f0f2f4}td ul{margin:0;padding-left:1.35rem}"
    )
    body = etree.SubElement(root, "body")
    etree.SubElement(body, "h1").text = title
    for row, text in zip(selected, rendered, strict=True):
        section = etree.SubElement(body, "section")
        tokens = _safe_tokens(row)
        if bilingual:
            original = etree.SubElement(section, "p", {"class": "source", "lang": book.get("source_lang") or "und"})
            _set_content(original, row["marked"], tokens)
        _set_content(etree.SubElement(section, "p", lang=target), text, tokens)
    style = manifest.get("workflow", {}).get("style", "")
    idioms = state.get("idioms", [])
    if style or idioms:
        # Treat translator-provided notes as text so HTML in the manuscript
        # or notes cannot inject executable content into the preview.
        review = etree.SubElement(body, "aside")
        captions = {"zh-Hans": ("文风与语气", "待确认的俚语与惯用语"),
                    "zh-Hant": ("文風與語氣", "待確認的俚語與慣用語"),
                    "en": ("Style and voice", "Idioms for review")}
        style_title, idiom_title = captions[locale(target)]
        if style:
            etree.SubElement(review, "h2").text = style_title
            etree.SubElement(review, "p").text = style
        if idioms:
            etree.SubElement(review, "h2").text = idiom_title
            listing = etree.SubElement(review, "ul")
            for entry in idioms:
                etree.SubElement(listing, "li").text = (
                    f'{entry["paragraph"]} · {entry["source"]} → {entry["target"]} · {entry["note"]}'
                )
    sentence_choices = state.get("sentences", [])
    draft = {row["id"]: visible_text(text) for row, text in zip(selected, rendered, strict=True)}
    sample_review.render(body, target, book.get("source_lang") or "und", sentence_choices, name_review, draft,
                         guided=manifest.get("workflow", {}).get("sample_policy") == "review",
                         empty_reason=empty_reason if guided else "")
    paths = [project / "out" / name for name in ("sample.html", "sample-glossary.csv", "sample-glossary.json")]
    with ExitStack() as stack:
        for path in paths:
            validate_output(project, path)
        html, csv_path, json_path = [stack.enter_context(atomic_output(path)) for path in paths]
        html.write_bytes(etree.tostring(root, method="html", encoding="utf-8", doctype="<!doctype html>"))
        count = write_terms(project, manifest, selected, csv_path, json_path, scope="sample",
                            extra_forms={item["source"] for item in name_review} if guided else None)
    approved = state.get("status") == "approved" and state.get("fingerprint") == fingerprint
    state.update(status="approved" if approved else "ready", fingerprint=fingerprint)
    write_json(_file(project), state)
    language_checks = (book.get("source_lang", "").lower().startswith("en") and target.lower().startswith("zh"))
    risks = [{"id": row["id"], "code": code, "note": note}
             for row, text in zip(selected, rendered, strict=True)
             for code, note in semantic.risks(visible_text(row["marked"]), visible_text(text), english_to_chinese=language_checks)]
    return {"path": str(paths[0]), "glossary": [str(p) for p in paths[1:]], "terms": count,
            "paragraphs": len(selected), "status": state["status"], "style": style, "idioms": idioms,
            "language_checks": {"english_to_chinese": language_checks}, "semantic_risks": risks,
            "name_review": name_review, "sentence_review": sentence_choices}


def approve(project: Path) -> dict:
    manifest, state, _, _, name_review, fingerprint = _review(project)
    if state.get("status") not in {"ready", "approved"} or state.get("fingerprint") != fingerprint:
        raise ValueError("build the current sample before approving it")
    if manifest.get("workflow", {}).get("guided") and not term_evidence.screening(project)[0]:
        raise ValueError("screen key terms with bt names shortlist before approving the trial")
    if manifest.get("workflow", {}).get("sample_policy") == "review":
        waiting = [row["id"] for row in state.get("sentences", []) if not row.get("decision")]
        if waiting:
            raise ValueError("record a decision for sentence review cases before approving: " + ", ".join(waiting))
        awaiting = [item["source"] for item in name_review if not item["decision"]]
        if awaiting:
            raise ValueError("record a decision for shortlisted names before approving: " + ", ".join(awaiting))
    state["status"] = "approved"
    state["approved_style"] = manifest.get("workflow", {}).get("style", "")
    write_json(_file(project), state)
    from .editorial import accept_current
    accept_current(project, {row["id"] for row in state["rows"]})
    return {"status": state["status"], "target_lang": manifest["book"]["target_lang"],
            "style": state["approved_style"], "idioms": state.get("idioms", []),
            "sentence_review": state.get("sentences", [])}


def current_preview(project: Path, state: dict) -> bool:
    """Check that the last displayed trial reflects the saved choices."""
    if state.get("status") not in {"ready", "approved"} or not (project / "out" / "sample.html").is_file():
        return False
    try:
        manifest, _, _, _, _, fingerprint = _review(project)
        return (fingerprint == state.get("fingerprint")
                and (not manifest.get("workflow", {}).get("guided") or term_evidence.screening(project)[0]))
    except ValueError:
        return False


def pending(project: Path) -> bool:
    """Require explicit approval only in the guided review workflow."""
    manifest = read_json(project / "manifest.json", {}) or {}
    if manifest.get("workflow", {}).get("sample_policy") != "review":
        return False
    state = read_json(_file(project), {}) or {}
    if state.get("status") != "approved":
        return True
    try:
        return _review(project)[-1] != state.get("fingerprint")
    except ValueError:
        return True


def allowed_drafts(project: Path) -> set[str] | None:
    if not pending(project):
        return None
    state = read_json(_file(project), {}) or {}
    return {row["id"] for row in state.get("rows", [])}
