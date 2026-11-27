from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .formats import detect_format
from .util import now_iso, read_json, sha256_file, sha256_text, slugify, write_json

DEFAULT_AUTHORITY = {
    "official_omnibus": 0.90,
    "official_volume": 0.85,
    "reference_csv": 0.60,
    "reference_book": 0.50,
    "fan_translation": 0.50,
    "guide": 0.40,
    "related": 0.40,
    "machine_translation": 0.30,
    "other": 0.40,
}

KIND_CHOICES = list(DEFAULT_AUTHORITY.keys())


def registry_dir(project: str | Path) -> Path:
    return Path(project) / "registry"


def series_path(project: str | Path) -> Path:
    return registry_dir(project) / "series.json"


def references_path(project: str | Path) -> Path:
    return registry_dir(project) / "references.json"


def default_authority(kind: str) -> float:
    return DEFAULT_AUTHORITY.get(kind, 0.40)


def volume_bonus(entry: dict[str, Any], current_volume: int | None, current_series: str = "") -> float:
    """Return a score multiplier for the current book's volume/series context."""
    if not current_volume:
        return 1.0
    volumes = entry.get("volumes") or []
    if volumes:
        return 1.2 if current_volume in volumes else 0.7
    entry_series = entry.get("series_id", "")
    if current_series and entry_series:
        return 1.0 if entry_series == current_series else 0.8
    return 0.9


def edition_bonus(entry: dict[str, Any], current_edition: str) -> float:
    """Return a score multiplier for edition alignment."""
    if not current_edition:
        return 1.0
    reference = (entry.get("edition") or "").strip().casefold()
    current = current_edition.strip().casefold()
    if not reference:
        return 0.9
    return 1.1 if reference == current else 0.8


def tier(authority: float) -> str:
    if authority >= 0.85:
        return "official"
    if authority >= 0.60:
        return "reference"
    if authority >= 0.40:
        return "community"
    return "low"


def _validate_authority(value: Any) -> float:
    try:
        authority = float(value)
    except (TypeError, ValueError):
        raise ValueError("authority must be a number between 0 and 1")
    if authority < 0 or authority > 1:
        raise ValueError("authority must be between 0 and 1")
    return authority


def parse_volumes(value: str | None) -> list[int]:
    if not value:
        return []
    out: list[int] = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            left, right = part.split("-", 1)
            try:
                start, end = int(left), int(right)
            except ValueError:
                raise ValueError("invalid volume range: " + part)
            if start <= 0 or end < start:
                raise ValueError("invalid volume range: " + part)
            out.extend(range(start, end + 1))
        else:
            try:
                number = int(part)
            except ValueError:
                raise ValueError("invalid volume number: " + part)
            if number <= 0:
                raise ValueError("volume numbers must be positive")
            out.append(number)
    return sorted(set(out))


def load_series(project: str | Path) -> list[dict[str, Any]]:
    data = read_json(series_path(project), {}) or {}
    return list(data.get("series", []))


def save_series(project: str | Path, series: list[dict[str, Any]]) -> None:
    write_json(series_path(project), {"schema": 1, "series": series})


def init_series(project: str | Path, title: str, author: str = "", series_id: str = "") -> dict[str, Any]:
    series = load_series(project)
    sid = series_id.strip() or slugify(title, "series")
    for item in series:
        if item.get("id") == sid:
            return item
    entry = {
        "id": sid,
        "title": title.strip(),
        "author": author.strip(),
        "volumes": [],
        "created_at": now_iso(),
    }
    series.append(entry)
    save_series(project, series)
    return entry


def _ensure_series(project: str | Path, series_id: str) -> str:
    if not series_id:
        return ""
    series = load_series(project)
    for item in series:
        if item.get("id") == series_id:
            return series_id
    entry = {
        "id": slugify(series_id, "series"),
        "title": series_id,
        "author": "",
        "volumes": [],
        "created_at": now_iso(),
    }
    series.append(entry)
    save_series(project, series)
    return entry["id"]


def load_references(project: str | Path) -> list[dict[str, Any]]:
    data = read_json(references_path(project), {}) or {}
    return list(data.get("references", []))


def save_references(project: str | Path, references: list[dict[str, Any]]) -> None:
    write_json(references_path(project), {"schema": 1, "references": references})


def _unique_id(references: list[dict[str, Any]], base: str) -> str:
    existing = {item.get("id") for item in references}
    candidate = base
    index = 2
    while candidate in existing:
        candidate = base + "-" + str(index)
        index += 1
    return candidate


def add_reference(
    project: str | Path,
    path: str | Path,
    kind: str = "reference_book",
    series_id: str = "",
    volumes: str | None = None,
    edition: str = "",
    translator: str = "",
    publisher: str = "",
    authority: float | None = None,
    language: str = "",
    reference_id: str = "",
) -> dict[str, Any]:
    project = Path(project)
    p = Path(path).expanduser().resolve()
    if not p.exists():
        raise ValueError("reference path not found: " + str(p))
    if p.suffix.lower() == ".csv":
        fmt = "csv"
    else:
        try:
            fmt = detect_format(p)
        except ValueError as exc:
            raise ValueError(str(exc))
    if kind not in DEFAULT_AUTHORITY:
        raise ValueError("unknown reference kind: " + kind)
    value = _validate_authority(default_authority(kind) if authority is None else authority)
    refs = ensure_registry(project)
    sid = _ensure_series(project, series_id) if series_id else ""
    entry = {
        "id": reference_id.strip() or _unique_id(refs, "ref-" + slugify(p.stem, "ref")),
        "path": str(p),
        "sha256": sha256_file(p),
        "format": fmt,
        "kind": kind,
        "language": language,
        "series_id": sid,
        "volumes": parse_volumes(volumes),
        "edition": edition,
        "translator": translator,
        "publisher": publisher,
        "authority": value,
        "authority_source": "user" if authority is not None else "default",
        "authority_updated_at": now_iso(),
        "coverage": {"complete": True, "notes": ""},
        "added_at": now_iso(),
    }
    refs.append(entry)
    save_references(project, refs)
    return entry


def set_reference(
    project: str | Path,
    reference_id: str,
    authority: float | None = None,
    kind: str | None = None,
    series_id: str | None = None,
    volumes: str | None = None,
    edition: str | None = None,
    translator: str | None = None,
) -> dict[str, Any]:
    project = Path(project)
    refs = ensure_registry(project)
    for entry in refs:
        if entry.get("id") != reference_id:
            continue
        if authority is not None:
            entry["authority"] = _validate_authority(authority)
            entry["authority_source"] = "user"
            entry["authority_updated_at"] = now_iso()
        if kind is not None:
            if kind not in DEFAULT_AUTHORITY:
                raise ValueError("unknown reference kind: " + kind)
            entry["kind"] = kind
        if series_id is not None:
            entry["series_id"] = _ensure_series(project, series_id) if series_id else ""
        if volumes is not None:
            entry["volumes"] = parse_volumes(volumes)
        if edition is not None:
            entry["edition"] = edition
        if translator is not None:
            entry["translator"] = translator
        save_references(project, refs)
        return entry
    raise ValueError("reference not found: " + reference_id)


def remove_reference(project: str | Path, reference_id: str) -> dict[str, Any]:
    project = Path(project)
    refs = ensure_registry(project)
    remaining = [entry for entry in refs if entry.get("id") != reference_id]
    if len(remaining) == len(refs):
        raise ValueError("reference not found: " + reference_id)
    save_references(project, remaining)
    return {"removed": reference_id}


def list_references(project: str | Path) -> list[dict[str, Any]]:
    project = Path(project)
    refs = ensure_registry(project)
    out = []
    for entry in refs:
        item = dict(entry)
        path = Path(entry.get("path", ""))
        item["exists"] = path.exists()
        if path.exists():
            item["sha256_ok"] = sha256_file(path) == entry.get("sha256")
        else:
            item["sha256_ok"] = False
        item["tier"] = tier(float(entry.get("authority", 0.4)))
        out.append(item)
    return out


def ensure_registry(project: str | Path) -> list[dict[str, Any]]:
    project = Path(project)
    if references_path(project).exists():
        return load_references(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    legacy = manifest.get("references", []) or []
    if not legacy:
        return []
    return migrate_legacy(project, legacy)


def migrate_legacy(project: str | Path, legacy: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    project = Path(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    legacy = legacy if legacy is not None else (manifest.get("references", []) or [])
    refs: list[dict[str, Any]] = []
    for index, item in enumerate(legacy, start=1):
        path = str(item.get("path", ""))
        kind = str(item.get("kind", "reference_book"))
        if kind == "reference":
            kind = "reference_csv"
        if kind not in DEFAULT_AUTHORITY:
            kind = "reference_book"
        entry = {
            "id": item.get("id") or ("ref-%04d" % index),
            "path": path,
            "sha256": item.get("sha256") or "",
            "format": item.get("format") or "",
            "kind": kind,
            "language": item.get("language", ""),
            "series_id": item.get("series_id", ""),
            "volumes": item.get("volumes", []),
            "edition": item.get("edition", ""),
            "translator": item.get("translator", ""),
            "publisher": item.get("publisher", ""),
            "authority": float(item.get("authority", default_authority(kind))),
            "authority_source": item.get("authority_source", "default"),
            "authority_updated_at": item.get("authority_updated_at", ""),
            "coverage": item.get("coverage", {"complete": True, "notes": ""}),
            "added_at": item.get("added_at", now_iso()),
        }
        if path and Path(path).exists():
            entry["sha256"] = sha256_file(path)
        refs.append(entry)
    save_references(project, refs)
    return refs


def resolve_reference(project: str | Path, value: str) -> dict[str, Any] | None:
    refs = ensure_registry(project)
    for entry in refs:
        if entry.get("id") == value:
            return entry
    try:
        resolved = str(Path(value).expanduser().resolve())
    except OSError:
        resolved = value
    for entry in refs:
        if str(Path(entry.get("path", "")).resolve()) == resolved:
            return entry
    return None


def reference_entry(project: str | Path, value: str, default_kind: str) -> dict[str, Any]:
    entry = resolve_reference(project, value)
    if entry is not None:
        path = Path(entry.get("path", ""))
        if not path.exists():
            raise ValueError("registered reference path not found: " + str(path))
        return entry
    p = Path(value).expanduser()
    if not p.exists():
        raise ValueError("reference not found: " + value)
    resolved = str(p.resolve())
    legacy_id = "unregistered:" + p.stem
    return {
        # The source ID is stable when the document changes, while the separate
        # content hash deduplicates identical copies at different locations.
        "id": legacy_id + ":" + sha256_text(resolved).split(":")[1][:16],
        "legacy_id": legacy_id,
        "path": resolved,
        "kind": default_kind,
        "authority": default_authority(default_kind),
        "authority_source": "default",
        "language": "",
        "series_id": "",
        "volumes": [],
        "edition": "",
        "translator": "",
    }
