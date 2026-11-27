from __future__ import annotations

import csv
import io
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

from . import TOOL_NAME, __version__, glossary as glossary_mod, registry as registry_mod
from .util import atomic_output, now_iso, read_csv, read_json, sha256_bytes, slugify, write_json

PACK_SCHEMA = 1
PUBLIC_FIELDS = ["source", "target", "type"]
PUBLIC_TYPES = {"person", "place", "org", "work", "invented", "title", "other"}
PACK_README = """# Book Translation Workbench Pack

This is a portable translation project pack.

- manifest.json: metadata, versions, rights, file hashes
- glossary.csv: the reviewed glossary
- entities.json: characters and places derived from the glossary
- alignment/: paragraph-level source/target pairs (private by default)
- materials/: sources, decisions, QA report, cost
- LICENSE: rights for each asset

Import with: bt pack import <this-file> --project <project>
"""


def _pack_id(manifest: dict[str, Any], series: str) -> str:
    title = manifest.get("book", {}).get("title", "book")
    target = manifest.get("book", {}).get("target_lang", "zh-Hans")
    return "%s-%s-%s" % (slugify(series, "series"), slugify(target, "zh"), slugify(title, "book"))


def _entities(rows: list[dict[str, Any]]) -> dict[str, Any]:
    people = []
    places = []
    for row in rows:
        item = {
            "source": row.get("source", ""),
            "target": row.get("target", ""),
            "aliases": row.get("aliases", ""),
            "entity_id": row.get("entity_id", ""),
            "gender": row.get("gender", ""),
            "confidence": row.get("confidence", ""),
            "confidence_band": row.get("confidence_band", ""),
            "status": row.get("status", ""),
            "decision_source": row.get("decision_source", ""),
            "notes": row.get("notes", ""),
        }
        if row.get("type") == "person":
            people.append(item)
        elif row.get("type") == "place":
            places.append(item)
    return {"people": people, "places": places}


def _alignment(project: Path, manifest: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for chapter in manifest.get("chapters", []):
        cid = chapter["id"]
        source_path = project / "work" / "text" / (cid + ".json")
        trans_path = project / "work" / "translations" / (cid + ".json")
        if not source_path.exists() or not trans_path.exists():
            continue
        source = read_json(source_path, []) or []
        trans = read_json(trans_path, {}) or {}
        by_id = {p["id"]: p.get("text", "") for p in trans.get("paragraphs", [])}
        lines = []
        for para in source:
            lines.append(json.dumps({
                "id": para["id"],
                "source": para.get("text", ""),
                "target": by_id.get(para["id"], ""),
                "source_hash": para.get("source_hash", ""),
            }, ensure_ascii=False))
        out["alignment/" + cid + ".jsonl"] = "\n".join(lines) + ("\n" if lines else "")
    return out


def save_pack(
    project: str | Path,
    series: str = "",
    out: str | Path | None = None,
    include_alignment: bool = True,
) -> Path:
    project = Path(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    rows = glossary_mod.load(project)
    series_name = series or manifest.get("book", {}).get("title", "standalone")
    pack_id = _pack_id(manifest, series_name)
    pack_dir = Path(out) if out else project / "packs"
    pack_dir.mkdir(parents=True, exist_ok=True)
    pack_path = pack_dir / (pack_id + ".btpack")

    files: dict[str, bytes] = {}
    files["glossary.csv"] = (project / "glossary.csv").read_bytes() if (project / "glossary.csv").exists() else b""
    files["entities.json"] = json.dumps(_entities(rows), ensure_ascii=False, indent=2).encode("utf-8")
    if include_alignment:
        for rel, body in _alignment(project, manifest).items():
            files[rel] = body.encode("utf-8")
    sources_path = project / "work" / "sources.json"
    files["materials/sources.json"] = sources_path.read_bytes() if sources_path.exists() else b"[]\n"
    history_path = project / "work" / "glossary-history.jsonl"
    files["materials/decisions.jsonl"] = history_path.read_bytes() if history_path.exists() else b""
    qa_path = project / "qa-report.md"
    files["materials/qa-report.md"] = qa_path.read_bytes() if qa_path.exists() else b""
    # Retain project-local provenance in a verified private pack. Public
    # publication continues to rebuild its separate field whitelist.
    names_path = project / "work" / "names.json"
    if names_path.exists():
        files["materials/names.json"] = names_path.read_bytes()
    files["materials/cost.json"] = json.dumps(manifest.get("usage", {}), ensure_ascii=False, indent=2).encode("utf-8")
    files["README.md"] = PACK_README.encode("utf-8")
    files["LICENSE"] = ("Glossary: CC-BY-4.0\nAlignment: private (not for redistribution)\nSource text: user-owned\n").encode("utf-8")

    hashes = {name: sha256_bytes(body) for name, body in sorted(files.items())}
    pack_manifest = {
        "schema": PACK_SCHEMA,
        "pack_id": pack_id,
        "created_at": now_iso(),
        "series": {"id": slugify(series_name, "series"), "title": series_name},
        "volume": {
            "title": manifest.get("book", {}).get("title", ""),
            "number": manifest.get("book", {}).get("volume"),
            "series_id": manifest.get("book", {}).get("series_id", ""),
            "edition": manifest.get("book", {}).get("edition", ""),
            "author": manifest.get("book", {}).get("author", ""),
            "source_lang": manifest.get("book", {}).get("source_lang", ""),
            "target_lang": manifest.get("book", {}).get("target_lang", ""),
            "source_sha256": manifest.get("book", {}).get("source_sha256", ""),
            "chapter_count": manifest.get("book", {}).get("chapter_count", 0),
            "paragraph_count": manifest.get("book", {}).get("paragraph_count", 0),
        },
        "glossary_version": manifest.get("glossary_version", 0),
        "glossary_stats": glossary_mod.stats(rows),
        "references": registry_mod.list_references(project),
        "alignment": {
            "included": include_alignment,
            "paragraphs": sum(body.count(b"\n") for name, body in files.items() if name.startswith("alignment/")),
        },
        "rights": {
            "glossary": "CC-BY-4.0",
            "alignment": "private" if include_alignment else "excluded",
            "source_text": "user-owned",
        },
        "tool": {"name": TOOL_NAME, "version": __version__},
        "files": hashes,
    }
    files["manifest.json"] = json.dumps(pack_manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")

    with atomic_output(pack_path) as temp, zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(files):
            zf.writestr(name, files[name])
    record_handoff(project, "packed", pack_id=pack_id)
    return pack_path


def record_handoff(project: str | Path, status: str, pack_id: str = "", reason: str = "") -> dict[str, Any]:
    project = Path(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    manifest["handoff"] = {
        "status": status,
        "at": now_iso(),
        "pack_id": pack_id,
        "reason": reason,
    }
    write_json(project / "manifest.json", manifest)
    return manifest["handoff"]


def decline_handoff(project: str | Path, reason: str = "") -> dict[str, Any]:
    return record_handoff(project, "declined", reason=reason)


def export_pack(pack_path: str | Path, out_path: str | Path) -> Path:
    src = Path(pack_path)
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    return dst


def _read_pack(pack_path: str | Path) -> tuple[dict[str, Any], dict[str, bytes]]:
    with zipfile.ZipFile(pack_path, "r") as zf:
        names = zf.namelist()
        if len(set(names)) != len(names):
            raise ValueError("pack contains duplicate file names")
        if "manifest.json" not in names:
            raise ValueError("not a translation pack: missing manifest.json")
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        body = {name: zf.read(name) for name in names if name != "manifest.json"}
    return manifest, body


def _verify_contents(manifest: dict[str, Any], body: dict[str, bytes], force: bool = False) -> dict[str, Any]:
    if int(manifest.get("schema", 0)) > PACK_SCHEMA:
        raise ValueError("pack schema %s is newer than supported %s" % (manifest.get("schema"), PACK_SCHEMA))
    expected = manifest.get("files", {}) or {}
    problems = []
    for name, digest in expected.items():
        if name not in body:
            problems.append("missing " + name)
        elif sha256_bytes(body[name]) != digest:
            problems.append("hash mismatch " + name)
    extra = [name for name in body if name not in expected]
    result = {"ok": not problems, "problems": problems, "extra": extra, "manifest": manifest}
    if problems and not force:
        raise ValueError("pack verification failed: " + "; ".join(problems))
    return result


def verify_pack(pack_path: str | Path, force: bool = False) -> dict[str, Any]:
    return _verify_contents(*_read_pack(pack_path), force=force)


def import_pack(project: str | Path, pack_path: str | Path, force: bool = False) -> dict[str, Any]:
    project = Path(project)
    manifest, body = _read_pack(pack_path)
    verified = _verify_contents(manifest, body, force=force)
    if "glossary.csv" not in body:
        raise ValueError("pack has no glossary.csv")
    tmp = project / "work" / "imported-glossary.csv"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_bytes(body["glossary.csv"])
    incoming = [_norm(row) for row in read_csv(tmp)]
    rows = glossary_mod.load(project)
    document_hash = sha256_bytes(body["glossary.csv"])
    merged_rows, conflicts = glossary_mod.merged(
        rows, incoming, basis=glossary_mod.SOURCE_IMPORT, document_hash=document_hash,
    )
    glossary_mod.save(project, merged_rows)

    record_path = project / "work" / "imported-packs.json"
    records = read_json(record_path, []) or []
    if not any(record.get("document_hash") == document_hash for record in records):
        records.append({
            "pack_id": manifest.get("pack_id"),
            "schema": manifest.get("schema"),
            "imported_at": now_iso(),
            "glossary_version": manifest.get("glossary_version"),
            "terms": len(incoming),
            "conflicts": len(conflicts),
            "verified": verified["ok"],
            "document_hash": document_hash,
        })
    write_json(record_path, records)
    return {"pack_id": manifest.get("pack_id"), "terms": len(incoming), "conflicts": len(conflicts), "verified": verified["ok"]}


def _norm(row: dict[str, Any]) -> dict[str, Any]:
    out = {key: str(row.get(key, "") or "") for key in glossary_mod.GLOSSARY_FIELDS}
    out["locked"] = "false"
    out["status"] = "candidate"
    return out


def diff_pack(project: str | Path, pack_path: str | Path) -> dict[str, Any]:
    project = Path(project)
    manifest, body = _read_pack(pack_path)
    if "glossary.csv" not in body:
        raise ValueError("pack has no glossary.csv")
    tmp = project / "work" / "diff-glossary.csv"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_bytes(body["glossary.csv"])
    incoming = {row["source"].casefold(): row for row in read_csv(tmp)}
    current = {row["source"].casefold(): row for row in glossary_mod.load(project)}
    added = sorted(set(incoming) - set(current))
    removed = sorted(set(current) - set(incoming))
    changed = []
    for key in sorted(set(incoming) & set(current)):
        if (incoming[key].get("target") or "") != (current[key].get("target") or ""):
            changed.append({
                "source": incoming[key].get("source"),
                "current": current[key].get("target"),
                "incoming": incoming[key].get("target"),
            })
    return {"added": added, "removed": removed, "changed": changed, "pack_id": manifest.get("pack_id")}


def publish_pack(pack_path: str | Path, out_path: str | Path, license_name: str = "CC-BY-4.0") -> Path:
    out = Path(out_path)
    if out.resolve() == Path(pack_path).resolve():
        raise ValueError("public pack must use a different path from the input pack")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]{0,63}", license_name):
        raise ValueError("public license must be a short license identifier")
    manifest, body = _read_pack(pack_path)
    _verify_contents(manifest, body)
    glossary_body = body.get("glossary.csv")
    if not glossary_body or not manifest.get("files", {}).get("glossary.csv"):
        raise ValueError("public pack requires a verified glossary.csv")
    reader = csv.DictReader(io.StringIO(glossary_body.decode("utf-8-sig"), newline=""))
    if not {"source", "target"}.issubset(reader.fieldnames or []):
        raise ValueError("glossary.csv must have source and target columns")
    public_rows: list[dict[str, str]] = []
    for row in reader:
        source, target = (row.get("source") or "").strip(), (row.get("target") or "").strip()
        if not source or not target or row.get("status") in {"deprecated", "rejected"} or row.get("superseded_by"):
            continue
        kind = row.get("type")
        public_rows.append({"source": source, "target": target, "type": kind if kind in PUBLIC_TYPES else "other"})

    # Reconstruct every public file. Never copy arbitrary private fields, nested
    # metadata, notes, candidate excerpts, or descriptive files from the input.
    output_csv = io.StringIO(newline="")
    writer = csv.DictWriter(output_csv, fieldnames=PUBLIC_FIELDS)
    writer.writeheader()
    writer.writerows(public_rows)
    public_glossary = output_csv.getvalue().encode("utf-8-sig")
    entities = {
        group: [{"source": row["source"], "target": row["target"]} for row in public_rows if row["type"] == kind]
        for group, kind in (("people", "person"), ("places", "place"))
    }
    files = {
        "glossary.csv": public_glossary,
        "entities.json": json.dumps(entities, ensure_ascii=False, indent=2).encode("utf-8"),
        "README.md": b"# Public Book Translation Workbench Glossary\n\nImport with: bt pack import <this-file> --project <project>\n",
        "LICENSE": ("Glossary: %s\nAlignment: excluded\nSource text: not included\n" % license_name).encode("utf-8"),
    }
    public_manifest = {
        "schema": PACK_SCHEMA,
        "kind": "public-glossary",
        "pack_id": "public-" + sha256_bytes(public_glossary).split(":")[1][:24],
        "alignment": {"included": False, "paragraphs": 0},
        "rights": {"glossary": license_name, "alignment": "excluded", "source_text": "not-included"},
        "tool": {"name": TOOL_NAME, "version": __version__},
        "files": {name: sha256_bytes(data) for name, data in files.items()},
    }
    files["manifest.json"] = json.dumps(public_manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    with atomic_output(out) as temp, zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(files):
            zf.writestr(name, files[name])
    return out


def summary(project: str | Path) -> dict[str, Any]:
    project = Path(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    rows = glossary_mod.load(project)
    translated = len(list((project / "work" / "translations").glob("*.json"))) if (project / "work" / "translations").exists() else 0
    return {
        "title": manifest.get("book", {}).get("title", ""),
        "format": manifest.get("book", {}).get("format", "epub"),
        "volume": manifest.get("book", {}).get("volume"),
        "series_id": manifest.get("book", {}).get("series_id", ""),
        "edition": manifest.get("book", {}).get("edition", ""),
        "alignment_backend": (manifest.get("alignment", {}) or {}).get("backend", ""),
        "stage": manifest.get("stage", ""),
        "glossary_version": manifest.get("glossary_version", 0),
        "glossary": glossary_mod.stats(rows),
        "chapters": len(manifest.get("chapters", [])),
        "translated_chapters": translated,
        "usage": manifest.get("usage", {}),
        "handoff": manifest.get("handoff"),
        "references": manifest.get("references", []),
        "review_policy": manifest.get("review_policy"),
        "pricing": manifest.get("pricing"),
    }
