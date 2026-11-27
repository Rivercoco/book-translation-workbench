"""Offline interchange for translations authored in Codex or by a human."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .epub_preflight import require_source_ready
from .llm import Provider, ProviderError
from .util import atomic_write_text, read_json, write_json


def records(project: Path) -> dict[str, dict[str, str]]:
    """Read the draft input once for use by the importer, translator and QA."""
    return read_json(project / "work" / "drafts.json", {}) or {}


class DraftProvider(Provider):
    """Provide exact authored text without an API, inference or mock output."""

    name = "draft"

    def __init__(self, drafts: dict[str, dict[str, str]]) -> None:
        super().__init__(model="authored")
        self.drafts = drafts

    def translate(self, paragraphs: list[dict[str, str]], glossary: list[str], context: str) -> list[dict[str, str]]:
        result = []
        for paragraph in paragraphs:
            pid = paragraph["id"]
            if pid not in self.drafts:
                raise ProviderError("draft text is missing for " + pid)
            result.append({"id": pid, "text": self.drafts[pid]["target"]})
        return result


def _sources(project: Path, manifest: dict[str, Any], chapters: list[str]) -> list[list[dict[str, Any]]]:
    known = [chapter["id"] for chapter in manifest.get("chapters", [])]
    if unknown := set(chapters).difference(known):
        raise ValueError("unknown chapter: " + ", ".join(sorted(unknown)))
    return [read_json(project / "work" / "text" / (cid + ".json"), []) for cid in known if not chapters or cid in chapters]


def export_draft(project: Path, output: Path, chapters: list[str], *, ids: set[str] | None = None) -> dict[str, int]:
    """Expose immutable paragraph identity and editable target text as JSON Lines."""
    manifest = read_json(project / "manifest.json", {}) or {}
    require_source_ready(project, manifest)
    root = project.resolve()
    target_file = output.resolve()
    protected = {"manifest.json", "glossary.csv", "review.csv", "review.md", "qa.json", "qa-report.md"}
    if (target_file.parent == root and target_file.name in protected) or any(
        target_file.is_relative_to(root / directory) for directory in ("source", "work", "registry", "packs")
    ):
        raise ValueError("write the draft interchange file outside project records or under project/out")
    stored = records(project)
    lines = []
    for group in _sources(project, manifest, chapters):
        for row in group:
            if ids is not None and row["id"] not in ids:
                continue
            entry = {"id": row["id"], "source_hash": row["source_hash"], "source": row["marked"], "target": ""}
            saved = stored.get(row["id"], {})
            if saved.get("source_hash") == row["source_hash"]:
                entry["target"] = saved["target"]
            lines.append(json.dumps(entry, ensure_ascii=False))
    atomic_write_text(output, "\n".join(lines) + "\n")
    return {"paragraphs": len(lines)}


def import_draft(project: Path, path: Path, *, allowed: set[str] | None = None) -> dict[str, Any]:
    """Validate the whole input before merging edited rows and rendering complete chapters."""
    from .translate import glossary_frozen, paragraph_issue

    manifest = read_json(project / "manifest.json", {}) or {}
    require_source_ready(project, manifest)
    if not glossary_frozen(manifest):
        raise ValueError("glossary is not frozen; run: bt glossary apply")
    groups = _sources(project, manifest, [])
    source = {row["id"]: row for group in groups for row in group}
    found = set()
    incoming = {}
    with path.open(encoding="utf-8-sig") as file:
        for line_no, line in enumerate(file, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                raise ValueError(f"draft line {line_no}: expected a paragraph object with an ID")
            pid = row["id"]
            if pid not in source or pid in found:
                raise ValueError("unknown or duplicate draft paragraph: " + pid)
            found.add(pid)
            if row.get("source_hash") != source[pid]["source_hash"]:
                raise ValueError("stale draft source hash: " + pid)
            target = row.get("target")
            if not isinstance(target, str):
                raise ValueError("draft target must be text: " + pid)
            # Blank fields let users hand back a partially filled export.
            # They never remove an earlier authored paragraph.
            if target == "":
                continue
            if allowed is not None and pid not in allowed:
                raise ValueError("approve the sample before importing a paragraph outside it: " + pid)
            if issue := paragraph_issue(source[pid], target, mock=False):
                raise ValueError(f"{pid}: {issue}")
            incoming[pid] = {"source_hash": row["source_hash"], "target": target}
    merged = records(project)
    changed = sum(merged.get(pid) != row for pid, row in incoming.items())
    merged.update(incoming)
    write_json(project / "work" / "drafts.json", merged)
    return dict(received=len(incoming), changed=changed, **apply_drafts(project))


def apply_drafts(project: Path) -> dict[str, Any]:
    """Rebuild changed blocks from stored input, including new naming rules."""
    from .translate import glossary_frozen, translate_book

    manifest = read_json(project / "manifest.json", {}) or {}
    require_source_ready(project, manifest)
    if not glossary_frozen(manifest):
        raise ValueError("glossary is not frozen; run: bt glossary apply")
    groups = _sources(project, manifest, [])
    source = {row["id"]: row for group in groups for row in group}
    merged = records(project)
    valid = {pid for pid, row in merged.items() if pid in source and row.get("source_hash") == source[pid]["source_hash"]}
    complete = {
        chapter["id"] for chapter, group in zip(manifest["chapters"], groups, strict=True)
        if group and all(row["id"] in valid for row in group)
    }
    result = {"drafted": len(valid), "remaining": len(source) - len(valid), "chapters": 0, "reused_blocks": 0}
    if complete:
        result.update(translate_book(project, DraftProvider({pid: merged[pid] for pid in valid}), chapter_ids=complete))
    return result
