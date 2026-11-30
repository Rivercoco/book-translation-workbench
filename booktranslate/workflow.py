"""Initialize or resume a book without replacing an existing project."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from .draft import records
from .formats import parse_document
from .util import read_json, sha256_file, write_json

EDITIONS = ("target-only", "bilingual", "both")
SAMPLE_POLICIES = ("review", "auto", "skip")


def language_tag(tag: str) -> str:
    """Accept BCP 47 shaped tags without guessing a language from a filename."""
    if not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", tag):
        raise ValueError("invalid target language tag: " + tag)
    parts = tag.split("-")
    return "-".join([parts[0].lower(), *(
        part.title() if len(part) == 4 and part.isalpha() else
        part.upper() if len(part) == 2 and part.isalpha() else part.lower()
        for part in parts[1:]
    )])


def start(project: Path, source: Path, target: str, references: list[Path], *,
          edition: str | None = None, sample_policy: str | None = None,
          guided: bool = False) -> dict[str, Any]:
    target = language_tag(target)
    source = source.resolve()
    source_hash = sha256_file(source)
    library = []
    seen = set()
    for path in references:
        path = path.resolve()
        digest = sha256_file(path)
        if digest == source_hash:
            raise ValueError(f"the target book and reference are the same file contents: {path.name}")
        if digest not in seen:
            library.append({"path": str(path), "sha256": digest})
            seen.add(digest)

    manifest = read_json(project / "manifest.json")
    resumed = manifest is not None
    if resumed:
        book = manifest["book"]
        if book.get("source_sha256") != source_hash:
            raise ValueError("project already belongs to another book")
        if language_tag(book["target_lang"]) != target:
            raise ValueError("project already uses another target language")
    else:
        manifest = parse_document(source, project, target_lang=target)
    workflow = manifest.setdefault("workflow", {})
    # Keep the original file path for output-overwrite protection. The
    # project also holds a verified copy for reproducible translation.
    workflow.setdefault("source_path", str(source))
    if references:
        workflow["references"] = library
    if edition:
        manifest["book"]["output_edition"] = edition
    if sample_policy:
        workflow["sample_policy"] = sample_policy
    workflow.setdefault("sample_policy", "review")
    if guided:
        # Full-book Agent tasks can pick up the saved execution route in a new
        # session. Standalone CLI callers keep their existing workflow.
        workflow["guided"] = True
    write_json(project / "manifest.json", manifest)
    return {"resumed": resumed, "book": manifest["book"], "workflow": workflow,
            "ready": manifest.get("source_preflight", {}).get("ready", True)}


def progress(project: Path) -> dict[str, Any]:
    """Summarize current chapter coverage without reusing an old QA verdict."""
    from . import glossary, names, sample as trial, translate

    manifest = read_json(project / "manifest.json", {}) or {}
    drafted = records(project)
    profile = dict(manifest.get("translation_profile") or {})
    book = manifest.get("book", {})
    if profile.get("provider") == "openai":
        profile["target_lang"] = book.get("target_lang", "zh-Hans")
        if profile["target_lang"] != "zh-Hans":
            profile["target_prompt"] = profile["target_lang"]
        profile.pop("style", None)
        if style := manifest.get("workflow", {}).get("style"):
            profile["style"] = style
    config = names.config(project)
    plan = names.plan(project, manifest, config) if manifest.get("chapters") else {}
    legacy = names.legacy_terms(glossary.load(project), config)
    rows = []
    for chapter in manifest.get("chapters", []):
        cid = chapter["id"]
        path = project / "work" / "text" / (cid + ".json")
        source = read_json(path, []) or []
        payload = read_json(project / "work" / "translations" / (cid + ".json"), {}) or {}
        rendered = {p["id"]: p.get("source_hash") for p in payload.get("paragraphs", [])}
        written = sum(
            rendered.get(p["id"]) == p.get("source_hash")
            or drafted.get(p["id"], {}).get("source_hash") == p.get("source_hash")
            for p in source
        )
        affected = []
        if payload and profile:
            old_keys = set(payload.get("chunk_keys", []))
            drafts = drafted if profile.get("provider") == "draft" else None
            for request in translate.chapter_requests(project, cid, source, legacy, profile, drafts, plan):
                if request["key"] not in old_keys:
                    affected.extend(p["id"] for p in request["chunk"] if p["id"] in rendered)
        rows.append({"id": cid, "title": chapter["title"], "source": len(source), "written": written,
                     "needs_recheck": affected})
    sample = read_json(project / "work" / "sample.json", {}) or {}
    sample_status = sample.get("status")
    policy = manifest.get("workflow", {}).get("sample_policy")
    if policy == "skip":
        sample_status = "skipped"
    elif sample_status == "approved" and trial.pending(project):
        sample_status = "needs_review"
    return {"phase": manifest.get("stage"), "chapters": rows, "workflow": manifest.get("workflow", {}),
            "sample_status": sample_status}
