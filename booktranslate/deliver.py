"""Project-local glossary and book delivery from a single translation state."""
from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from typing import Any

from . import editorial, glossary, names
from .formats import build_document, mark_built, validate_output
from .markup import visible_text
from .util import atomic_output, now_iso, read_json, sha256_file, slugify, write_csv, write_json

TERM_COLUMNS = ["source", "target", "type", "entity_id", "role", "aliases", "status", "decision_source", "reference", "locator"]


def terms(project: Path, manifest: dict, source_rows: list[dict],
          extra_forms: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    """Collect terms used in this scope and prepare portable entity records."""
    text = "\n".join(row.get("text") or visible_text(row["marked"]) for row in source_rows)
    config = names.config(project)
    glossary_rows = names.legacy_terms(glossary.load(project), config)
    result = []
    for row in glossary.subset_for_text(glossary_rows, text):
        if row["status"] in {"rejected", "deprecated"}:
            continue
        details = glossary._json_list(row.get("candidate_details"))
        chosen = next((item for item in details if item.get("target") == row["target"]), {})
        result.append({
            "source": row["source"], "target": row["target"], "type": row["type"], "entity_id": row["entity_id"],
            "role": "term", "status": row["status"], "decision_source": row["decision_source"],
            "aliases": row["aliases"],
            "reference": ", ".join(chosen.get("sources") or []),
            "locator": ", ".join(dict.fromkeys(item["locator"] for item in chosen.get("observations", []) if item.get("locator"))),
        })
    plan = names.plan(project, manifest, config)
    in_scope = {form for row in source_rows for form, _ in plan.get(row["id"], {}).get("terms", [])}
    in_scope.update(extra_forms or ())
    reusable = []
    for entity in config["entities"]:
        if not any(form["source"] in in_scope for form in entity["forms"]):
            continue
        # Include the whole entity for future use, and regenerate first
        # occurrences from the reading order of the next book.
        reusable.append({key: value for key, value in entity.items() if key != "first_id"})
        for form in entity["forms"]:
            if form["source"] not in in_scope:
                continue
            proof = form["provenance"]
            result.append({
                "source": form["source"], "target": form["target"], "type": entity.get("type", "other"),
                "entity_id": entity["id"], "role": form["role"],
                "status": "locked" if form.get("locked", entity.get("locked", False)) else "candidate",
                "decision_source": proof["kind"], "reference": proof["reference"], "locator": proof.get("locator", ""),
            })
    return sorted(result, key=lambda item: (item["source"].casefold(), item["target"])), reusable


def write_terms(project: Path, manifest: dict, source_rows: list[dict], csv_path: Path, json_path: Path, *,
                scope: str, extra_forms: set[str] | None = None) -> int:
    rows, entities = terms(project, manifest, source_rows, extra_forms)
    write_csv(csv_path, rows, TERM_COLUMNS)
    write_json(json_path, {"scope": scope, "target_lang": manifest["book"]["target_lang"],
                          "annotation": names.config(project)["annotation"], "entities": entities, "terms": rows})
    return len(rows)


def reuse(project: Path, path: Path) -> dict:
    """Reuse an exported glossary without reusing book-specific positions."""
    manifest = read_json(project / "manifest.json", {}) or {}
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("terms"), list):
        raise ValueError("not a Book Translation Workbench glossary JSON")
    if data.get("target_lang") != manifest.get("book", {}).get("target_lang"):
        raise ValueError("glossary target language differs from the project")
    names.validate_config(project, {"annotation": data.get("annotation"), "entities": data.get("entities")})
    current = names.config(project)
    occupied_ids = {entity["id"] for entity in current["entities"]}
    occupied_forms = {form["source"].casefold() for entity in current["entities"] for form in entity["forms"]}
    new = []
    skipped = []
    for entity in data["entities"]:
        forms = {form["source"].casefold() for form in entity["forms"]}
        if entity["id"] in occupied_ids or occupied_forms.intersection(forms):
            skipped.append(entity["id"])
            continue
        new.append({key: value for key, value in entity.items() if key != "first_id"})
    for row in data["terms"]:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("source", "target", "role")):
            raise ValueError("invalid row in exported glossary")
    incoming = [
        dict(row, locked="false", evidence=" · ".join(str(row.get(k, "")) for k in ("reference", "locator")).strip(" ·"))
        for row in data["terms"] if row["role"] == "term"
    ]
    merged, conflicts = glossary.merged(glossary.load(project), incoming, basis=glossary.SOURCE_IMPORT,
                                       document_hash=sha256_file(path))
    glossary.save(project, merged)
    if new:
        settings = current if (project / "work" / "names.json").exists() else data
        write_json(project / "work" / "names.json", {"annotation": settings["annotation"],
                   "entities": [*current["entities"], *new]})
    return {"terms": len(incoming), "entities": len(new), "existing_entities": skipped, "conflicts": conflicts}


def books(project: Path, requested: list[tuple[Path, bool]], *, preview: bool, epubcheck: str | None = None) -> dict[str, Any]:
    """Stage all requested editions and their local glossary before publishing."""
    manifest = read_json(project / "manifest.json", {}) or {}
    folder = requested[0][0].parent
    book = manifest.get("book", {})
    stem = slugify(book.get("target_title") or book.get("title", ""), "book") + "-" + manifest.get("project_id", "project")
    sidecars = [folder / (stem + "." + suffix) for suffix in ("glossary.csv", "glossary.json", "coverage.json")] if not preview else []
    outputs = [path for path, _ in requested] + sidecars
    if len({path.resolve() for path in outputs}) != len(outputs):
        raise ValueError("book output and glossary/coverage files must have distinct paths")
    for path in outputs:
        validate_output(project, path)

    glossary_count = 0
    with ExitStack() as stack:
        staged = {path: stack.enter_context(atomic_output(path, suffix=path.suffix)) for path in outputs}
        for path, bilingual in requested:
            build_document(project, staged[path], bilingual=bilingual, preview=preview, epubcheck=epubcheck, record_build=False)
        if not preview:
            source = []
            chapter_ids = []
            for ch in manifest["chapters"]:
                chapter_ids.append({"id": ch["id"], "title": ch["title"], "paragraphs": ch["paragraphs"]})
                source.extend(read_json(project / "work" / "text" / (ch["id"] + ".json"), []))
            glossary_count = write_terms(project, manifest, source, staged[sidecars[0]], staged[sidecars[1]], scope="full")
            report = read_json(project / "qa.json", {})
            reviews = editorial.queue(project, qa_report=report)
            write_json(staged[sidecars[2]], {
                "created": now_iso(), "target_lang": manifest["book"]["target_lang"],
                "chapters": chapter_ids, "translated_paragraphs": len(source),
                "preserved_source_pages": [
                    {"member": entry.get("member", ""), "classification": entry.get("classification", "")}
                    for entry in manifest.get("source_preflight", {}).get("spine", [])
                    if entry.get("state") == "nontext" or entry.get("classification") == "cover"
                ],
                "source_notices": manifest.get("source_preflight", {}).get("issues", []),
                "warnings": report.get("warnings", []),
                "editorial_review": [
                    {key: item[key] for key in ("id", "paragraph", "kind", "note", "status", "priority")}
                    for item in reviews
                ],
                "semantic_review": [{"id": item["id"], "code": item["code"], "note": item["note"]}
                                    for item in report.get("semantic_risks", [])],
            })
    if not preview:
        # Save the receipt after both editions and all sidecars have been
        # published. Resume can distinguish ready-to-build from deliverable.
        files = [str(path.resolve()) for path in outputs]
        edition = "both" if len(requested) == 2 else "bilingual" if requested[0][1] else "target-only"
        mark_built(project)
        # Glossary packing has its own handoff state. Keep it independent of
        # the receipt so packing does not cause a redundant book export.
        write_json(project / "work" / "delivery.json", {
            "revision": report["revision"], "edition": edition, "files": files,
            "sha256": {path: sha256_file(Path(path)) for path in files},
        })
    return {"editions": [{"path": str(path), "bilingual": bilingual} for path, bilingual in requested],
            "preview": preview, "glossary": [str(p) for p in sidecars[:2]], "terms": glossary_count,
            "coverage": str(sidecars[2]) if sidecars else None}
