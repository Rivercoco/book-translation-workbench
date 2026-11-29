from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import glossary as glossary_mod
from .epub_preflight import source_errors
from .draft import records as draft_records
from . import editorial, names, semantic
from .markup import visible_text
from .translate import PROMPT_VERSION, chapter_requests, glossary_frozen, index_translations, marked_text, paragraph_issue
from .util import atomic_write_text, now_iso, read_json, sha256_text, write_json


class QualityError(RuntimeError):
    """A formal export failed checks on the current project data."""


def _latin_ratio(text: str) -> float:
    return len(re.findall(r"[A-Za-z]", text)) / max(1, len(text))


def run_qa(
    project: str | Path, allow_untranslated: bool = False, allow_missing: bool = False,
    *, for_export: bool = False,
) -> dict[str, Any]:
    project = Path(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    profile = manifest.get("translation_profile") or {}
    rows = glossary_mod.load(project)
    hard = source_errors(project, manifest)
    term_errors: list[str] = []
    warnings: list[str] = []
    risks: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    stats = {"chapters": 0, "paragraphs": 0, "missing": 0, "placeholder_mismatch": 0, "empty": 0, "untranslated": 0}
    chapters = manifest.get("chapters", [])
    partial = allow_missing or allow_untranslated
    if not chapters:
        hard.append("project has no source chapters")
    if not glossary_frozen(manifest):
        hard.append("glossary is not frozen")
    if (
        not isinstance(profile, dict) or not profile.get("provider") or not profile.get("model")
        or profile.get("prompt_version") != PROMPT_VERSION
        or profile.get("target_lang") != manifest.get("book", {}).get("target_lang", "zh-Hans")
        or (profile.get("provider") == "openai" and profile.get("target_lang") != "zh-Hans"
            and profile.get("target_prompt") != profile.get("target_lang"))
        or (profile.get("provider") == "openai" and profile.get("style", "")
            != manifest.get("workflow", {}).get("style", ""))
    ):
        hard.append("missing or outdated translation profile (run bt translate)")
        profile = {}
    if for_export and profile.get("provider") == "mock":
        hard.append("mock translations can only be exported with --preview")

    data = names.config(project)
    rows = names.legacy_terms(rows, data)
    name_plan = names.plan(project, manifest, data) if chapters else {}
    positions = {form + suffix: pid for pid, entry in name_plan.items() for form, suffix in entry["notes"]}
    drafts = draft_records(project) if profile.get("provider") == "draft" else None
    locked_rows = [row for row in rows if row.get("locked") == "true"]
    chinese = manifest.get("book", {}).get("target_lang", "zh-Hans").lower().startswith("zh")
    english = manifest.get("book", {}).get("source_lang", "").lower().startswith("en")
    for chapter in chapters:
        cid = chapter["id"]
        source_path = project / "work" / "text" / (cid + ".json")
        trans_path = project / "work" / "translations" / (cid + ".json")
        try:
            source = read_json(source_path, [])
            if not source or len(source) != chapter.get("paragraphs") or len({p["id"] for p in source}) != len(source):
                hard.append("%s: missing, incomplete or duplicate source paragraphs" % cid)
                continue
            trans = read_json(trans_path)
            if not trans:
                if not allow_missing:
                    hard.append("%s: missing translation (run bt translate)" % cid)
                continue
            if not isinstance(trans, dict):
                raise ValueError("invalid chapter translation")
            by_id = index_translations(trans.get("paragraphs"), {p["id"] for p in source})
        except (ValueError, KeyError, TypeError) as exc:
            hard.append("%s: %s" % (cid, exc))
            continue

        stats["chapters"] += 1
        stats["paragraphs"] += len(source)
        expected_keys = [request["key"] for request in chapter_requests(project, cid, source, rows, profile, drafts, name_plan)]
        # Derive the current keys instead of trusting old QA reports or the global
        # glossary version. Source, provider, relevant terms and context can all drift.
        if trans.get("chapter_id") != cid or trans.get("profile") != profile or trans.get("chunk_keys") != expected_keys:
            hard.append("%s: stale translation or mismatched model/source/terms (run bt translate)" % cid)
        if trans.get("provider") != profile.get("provider") or trans.get("model") != profile.get("model"):
            hard.append("%s: translation provider or model does not match the project" % cid)
        hashes = {item["id"]: item.get("source_hash") for item in trans["paragraphs"]}
        mock = trans.get("provider") == "mock"
        sampled = set()
        for paragraph in source:
            pid = paragraph["id"]
            if pid not in by_id:
                hard.append("%s: missing paragraph %s" % (cid, pid))
                stats["missing"] += 1
                continue
            if hashes[pid] != paragraph.get("source_hash", ""):
                hard.append("%s: stale paragraph source hash %s" % (cid, pid))
            src, target = marked_text(paragraph), by_id[pid]
            issue = paragraph_issue(paragraph, target, mock, allow_untranslated)
            if issue:
                hard.append("%s: %s %s" % (cid, issue, pid))
                field = {"empty translation": "empty", "placeholder mismatch": "placeholder_mismatch",
                         "unchanged source sentence": "untranslated"}.get(issue)
                if field:
                    stats[field] += 1
                continue
            for row in glossary_mod.subset_for_text(locked_rows, paragraph.get("text") or src):
                if row["target"] not in visible_text(target):
                    term_errors.append("%s: locked term %r -> %r missing in %s" % (cid, row["source"], row["target"], pid))
            entry = name_plan.get(pid, {})
            visible = visible_text(target)
            for form, longer in entry.get("locked", []):
                if names.missing_target(visible, form, longer):
                    term_errors.append(f"{cid}: locked name form {form!r} missing in {pid}")
            for form, suffix in entry.get("notes", []):
                if visible.count(form + suffix) != 1:
                    term_errors.append(f"{cid}: first-mention label {form + suffix!r} expected once in {pid}")
                # First-mention English is metadata, so it should not skew the
                # untranslated, number or length signals for the Chinese text.
                visible = visible.replace(suffix, "", 1)
            for label, expected in positions.items():
                if pid != expected and label in visible:
                    term_errors.append(f"{cid}: repeated first-mention label {label!r} in {pid}")
            if mock:
                continue
            source_text = visible_text(src)
            # Bind an editorial finding to the exact authored draft used in
            # this report, even when the output adds a first-mention label.
            draft = drafts.get(pid, {}) if drafts is not None else {}
            identity = {"source_hash": paragraph["source_hash"],
                        "target_hash": sha256_text(draft.get("target", target))}
            if (chinese and not allow_untranslated and _latin_ratio(visible) > 0.7
                    and re.search(r"[A-Za-z]", source_text)
                    and not semantic.localized_original_title(source_text, visible)):
                warnings.append("%s: possible untranslated paragraph %s" % (cid, pid))
                stats["untranslated"] += 1
                risks.append(dict(semantic.item(cid, pid, "untranslated", "核对残留原文或保留的专名", source_text, visible), **identity))
            # English words normally take many more characters than Chinese.
            # Length is only a signal for substantive paragraphs, not headings.
            ratio = len(visible) / max(1, len(source_text))
            if len(source_text) >= 35 and (ratio < (0.2 if chinese else 0.35) or ratio > 3.0):
                warnings.append("%s: unusual length ratio %.2f at %s" % (cid, ratio, pid))
            for code, note in semantic.risks(source_text, visible, english_to_chinese=english and chinese):
                risks.append(dict(semantic.item(cid, pid, code, note, source_text, visible), **identity))
            kind = semantic.sample_kind(source_text) if english and chinese else ""
            if kind and kind not in sampled:
                sampled.add(kind)
                note = "核对说话人、受话人和发言归属" if kind == "speaker" else "核对动作、实施者和结果"
                samples.append(dict(semantic.item(cid, pid, kind, note, source_text, visible), **identity))

    seen_targets: dict[str, tuple[str, str]] = {}
    seen_sources: dict[str, str] = {}
    for row in rows:
        if row.get("status") == glossary_mod.STATUS_DEPRECATED or row.get("superseded_by"):
            continue
        source, target, entity = row["source"], row["target"], row["entity_id"]
        if not source or not target:
            continue
        if source in seen_sources and seen_sources[source] != target:
            term_errors.append("glossary: source %r has multiple targets %r / %r" % (source, seen_sources[source], target))
        seen_sources[source] = target
        if target in seen_targets:
            previous_source, previous_entity = seen_targets[target]
            if previous_source != source and previous_entity != entity:
                warnings.append("glossary: target %r shared by %r and %r (different entities)" % (target, previous_source, source))
        else:
            seen_targets[target] = (source, entity)

    structure_errors = list(hard)
    hard.extend(term_errors)
    # Confirmed findings are human/Agent comparisons tied to source and
    # rewrite fingerprints. Heuristics alone remain advisory.
    defects = [item for item in editorial.queue(project, qa_report={})
               if item["priority"] == "blocking" and item["status"] == "pending"] if not hard else []
    hard.extend(f'{item["paragraph"]}: confirmed semantic defect {item["id"]} — {item["note"]}' for item in defects)
    result = {"ok": not hard, "hard": hard, "structural_errors": structure_errors, "terminology_errors": term_errors,
              "warnings": warnings, "semantic_risks": risks, "semantic_samples": samples,
              "confirmed_defects": [{"id": item["id"], "paragraph": item["paragraph"], "note": item["note"],
                                     "source_excerpt": item["source_excerpt"]} for item in defects],
              "revision": editorial.revision(project, manifest),
              "language_checks": {"english_to_chinese": english and chinese, "possible_untranslated_latin": chinese},
              "stats": stats, "partial": partial, "at": now_iso()}
    write_json(project / "qa.json", result)
    write_report(project, result)
    # Sample checks and mock runs never confer formal QA status.
    if not partial and profile.get("provider") != "mock":
        if not hard and manifest.get("stage") != "built":
            manifest["stage"] = "qa_passed"
            manifest["updated_at"] = now_iso()
            write_json(project / "manifest.json", manifest)
        elif hard and manifest.get("stage") in ("qa_passed", "built"):
            manifest["stage"] = "translated"
            manifest.pop("handoff", None)
            manifest["updated_at"] = now_iso()
            write_json(project / "manifest.json", manifest)
    return result


def write_report(project: Path, result: dict[str, Any]) -> None:
    lines = [
        "# QA 报告",
        "",
        "- 结果: " + ("通过" if result["ok"] else "有硬错误"),
        "- 范围: " + ("抽样或宽松检查" if result["partial"] else "全书检查"),
        "- 章数: %(chapters)s" % result["stats"],
        "- 段落数: %(paragraphs)s" % result["stats"],
        "- 缺失: %(missing)s" % result["stats"],
        "- 占位符不匹配: %(placeholder_mismatch)s" % result["stats"],
        "- 空译: %(empty)s" % result["stats"],
        "",
        "## 结构错误",
        "",
    ]
    lines.extend(["- " + item for item in result["structural_errors"]] or ["- 无"])
    lines.extend(["", "## 术语错误", ""])
    lines.extend(["- " + item for item in result["terminology_errors"]] or ["- 无"])
    lines.extend(["", "## 尚未修正的已确认语义问题", ""])
    lines.extend(f'- {item["paragraph"]} · {item["source_excerpt"]} · {item["note"]}'
                 for item in result["confirmed_defects"])
    if not result["confirmed_defects"]:
        lines.append("- 无")
    lines.extend(["", "## 语义风险与抽查", ""])
    lines.extend(f"- {item['id']} · {item['note']}" for item in result["semantic_risks"])
    lines.append(f"- 建议核对 {len(result['semantic_samples'])} 段对话或动作。qa.json 提供对应原文和译文。")
    lines.extend(["", "## 其他提示", ""])
    lines.extend(["- " + item for item in result["warnings"]] or ["- 无"])
    atomic_write_text(project / "qa-report.md", "\n".join(lines) + "\n")
