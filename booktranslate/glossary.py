from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Iterable

from . import capabilities as capabilities_mod, embedding as embedding_mod, registry as registry_mod
from .budget import BudgetExceeded
from .epub_preflight import require_source_ready
from .util import now_iso, read_csv, read_json, sha256_file, sha256_text, token_estimate, write_csv, write_json

BAND_HIGH = 0.8
BAND_MEDIUM = 0.5

AUTHORITY_USER = 1.0
AUTHORITY_REFERENCE = 0.6
AUTHORITY_REFERENCE_BOOK = 0.5
AUTHORITY_IMPORT = 0.5
AUTHORITY_MODEL = 0.3

AUTHORITY_BY_KIND = {
    "user": AUTHORITY_USER,
    "reference": AUTHORITY_REFERENCE,
    "reference_book": AUTHORITY_REFERENCE_BOOK,
    "import": AUTHORITY_IMPORT,
    "model": AUTHORITY_MODEL,
}

GLOSSARY_FIELDS = [
    "id", "source", "target", "type", "gender", "aliases", "entity_id",
    "confidence", "confidence_band", "confidence_basis",
    "evidence", "evidence_count", "locked", "status", "decision_source",
    "first_chapter", "reviewed_at", "edition", "superseded_by", "notes",
    "candidates", "candidate_origins", "candidate_details",
]

REVIEW_FIELDS = [
    "id", "source", "type", "entity_id", "confidence", "confidence_band",
    "source_context_1", "source_context_2",
    "candidate_1", "candidate_1_origin", "candidate_1_confidence",
    "candidate_2", "candidate_2_origin", "candidate_2_confidence",
    "candidates_json", "evidence", "decision", "note",
]

STATUS_CANDIDATE = "candidate"
STATUS_ACCEPTED_DEFAULT = "accepted_default"
STATUS_APPROVED = "approved"
STATUS_CONFLICT = "conflict"
STATUS_REJECTED = "rejected"
STATUS_DEPRECATED = "deprecated"

SOURCE_MODEL = "model"
SOURCE_USER = "user"
SOURCE_IMPORT = "import"
SOURCE_REFERENCE = "reference"
SOURCE_REFERENCE_BOOK = "reference_book"
SOURCE_DEFAULT = "default"

TYPE_WEIGHT = {
    "person": 3.0,
    "place": 2.5,
    "org": 2.0,
    "work": 2.0,
    "invented": 2.2,
    "title": 1.5,
    "other": 1.0,
}

_SENTENCE_END = ".!?。！？；;"


def _bool(value: Any) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "y", "on")


def _norm_source(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).casefold()


def _split_aliases(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,;|]", value or "") if part.strip()]


def _join_aliases(values: Iterable[str]) -> str:
    seen: list[str] = []
    for value in values:
        for part in _split_aliases(value):
            if part not in seen:
                seen.append(part)
    return ", ".join(seen)


def confidence_band(value: Any) -> str:
    try:
        c = float(value)
    except (TypeError, ValueError):
        return "unknown"
    if c >= BAND_HIGH:
        return "high"
    if c >= BAND_MEDIUM:
        return "medium"
    if c > 0:
        return "low"
    return "unknown"


def _norm_confidence(value: Any) -> float:
    try:
        c = float(value)
    except (TypeError, ValueError):
        return 0.5
    return max(0.0, min(1.0, c))


def _json_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if not value:
        return []
    try:
        data = json.loads(str(value))
    except (ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _norm_row(row: dict[str, Any]) -> dict[str, Any]:
    out = {key: str(row.get(key, "") or "") for key in GLOSSARY_FIELDS}
    out["source"] = re.sub(r"\s+", " ", out["source"]).strip()
    out["target"] = out["target"].strip()
    out["type"] = (out["type"] or "other").strip().lower()
    out["confidence"] = _norm_confidence(out["confidence"])
    out["confidence_band"] = confidence_band(out["confidence"])
    out["confidence_basis"] = (out["confidence_basis"] or "").strip().lower()
    out["evidence"] = out["evidence"].strip()
    try:
        out["evidence_count"] = max(0, int(float(out["evidence_count"] or 0)))
    except ValueError:
        out["evidence_count"] = 0
    out["locked"] = "true" if _bool(out["locked"]) else "false"
    out["status"] = (out["status"] or STATUS_CANDIDATE).strip().lower()
    out["decision_source"] = (out["decision_source"] or "").strip().lower()
    out["reviewed_at"] = out["reviewed_at"].strip()
    out["entity_id"] = out["entity_id"].strip()
    out["candidates"] = out["candidates"].strip()
    out["candidate_origins"] = out["candidate_origins"].strip()
    details = _json_list(out["candidate_details"])
    out["candidate_details"] = json.dumps(details, ensure_ascii=False) if details else ""
    return out


def _split_candidates(value: str) -> list[str]:
    return [part for part in (value or "").split("|") if part.strip()]


def _split_origins(value: str, n: int) -> list[str]:
    parts = [part.strip() for part in (value or "").split("|") if part.strip()]
    while len(parts) < n:
        parts.append("")
    return parts[:n]


def glossary_path(project: str | Path) -> Path:
    return Path(project) / "glossary.csv"


def load(project: str | Path) -> list[dict[str, Any]]:
    rows = [_norm_row(row) for row in read_csv(glossary_path(project))]
    return [row for row in rows if row["source"]]


def save(project: str | Path, rows: list[dict[str, Any]]) -> None:
    rows = [_norm_row(row) for row in rows]
    used = set()
    next_id = 1
    for row in rows:
        if not row["id"] or row["id"] in used:
            while ("t%04d" % next_id) in used:
                next_id += 1
            row["id"] = "t%04d" % next_id
        used.add(row["id"])
        if not row["entity_id"]:
            row["entity_id"] = "e" + row["id"][1:] if row["id"].startswith("t") else "e" + row["id"]
        if row["id"].startswith("t") and row["id"][1:].isdigit():
            next_id = max(next_id, int(row["id"][1:]) + 1)
    write_csv(glossary_path(project), rows, GLOSSARY_FIELDS)


def _obs(
    source: str,
    target: str,
    source_id: str,
    kind: str,
    count: int = 1,
    method: str = "",
    confidence: float = 0.5,
    evidence: str = "",
    type_: str = "other",
    gender: str = "",
    aliases: str = "",
    authority: float | None = None,
    source_kind: str = "",
    alignment_confidence: float | None = None,
    volume_bonus: float = 1.0,
    edition: str = "",
    edition_bonus: float = 1.0,
    document_hash: str = "",
    locator: str = "",
) -> dict[str, Any]:
    value = AUTHORITY_BY_KIND.get(kind, AUTHORITY_MODEL) if authority is None else float(authority)
    value = max(0.0, min(1.0, value))
    return {
        "source": source,
        "target": target,
        "source_id": source_id,
        "basis": kind,
        "source_kind": source_kind or kind,
        "authority": value,
        "alignment_confidence": float(alignment_confidence) if alignment_confidence is not None else None,
        "volume_bonus": max(0.0, float(volume_bonus)),
        "edition": edition,
        "edition_bonus": max(0.0, float(edition_bonus)),
        "count": max(1, int(count)),
        "method": method,
        "confidence": _norm_confidence(confidence),
        "evidence": evidence,
        "type": type_ or "other",
        "gender": gender,
        "aliases": aliases,
        "document_hash": document_hash,
        "locator": locator,
    }


def _tier(authority: float) -> str:
    if authority >= 0.85:
        return "official"
    if authority >= 0.60:
        return "reference"
    if authority >= 0.40:
        return "community"
    return "low"


def _tier_rank(value: str) -> int:
    return {"official": 4, "reference": 3, "community": 2, "low": 1}.get(value, 0)


def observations_from_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        kind = row.get("decision_source") or row.get("confidence_basis") or SOURCE_MODEL
        if kind not in AUTHORITY_BY_KIND:
            kind = SOURCE_MODEL
        details = _json_list(row.get("candidate_details", ""))
        if not details and row.get("target"):
            out.append(_obs(
                row["source"], row["target"], "existing:" + row["id"], kind,
                count=1,
                method="existing",
                confidence=float(row.get("confidence", 0.5)),
                evidence=row.get("evidence", ""),
                type_=row.get("type", "other"),
                gender=row.get("gender", ""),
                aliases=row.get("aliases", ""),
            ))
        for detail in details:
            saved = detail.get("observations")
            if isinstance(saved, list) and all(isinstance(item, dict) and item.get("source_id") for item in saved):
                out.extend(saved)
                continue
            target = str(detail.get("target", "")).strip()
            if not target:
                continue
            kinds = detail.get("kinds") or [kind]
            source_kinds = detail.get("source_kinds") or kinds
            # A 1.0 aggregate does not identify the individual observations.
            # Keep it as one legacy summary until its source is observed again.
            source_ids = detail.get("sources") or ["existing:" + row["id"]]
            legacy = _obs(
                row["source"], target,
                str(source_ids[0]),
                str(kinds[0]),
                count=1,
                method=str((detail.get("methods") or ["existing"])[0]),
                confidence=float(detail.get("confidence", 0.5) or 0.5),
                evidence=str(detail.get("evidence", "")),
                type_=row.get("type", "other"),
                gender=row.get("gender", ""),
                aliases=row.get("aliases", ""),
                authority=detail.get("authority"),
                source_kind=str(source_kinds[0]),
                alignment_confidence=detail.get("alignment_confidence"),
                volume_bonus=float(detail.get("volume_bonus", 1.0)),
                edition=str(detail.get("edition", "")),
                edition_bonus=float(detail.get("edition_bonus", 1.0)),
            )
            legacy["legacy_sources"] = source_ids
            out.append(legacy)
    return out


def _unique_observations(observations: list[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    """Count the same term pair once per document and evidence location."""
    unique: dict[tuple[str, ...], dict[str, Any]] = {}
    for observation in observations:
        key = (
            observation.get("document_hash") or observation.get("source_id", ""),
            observation.get("locator", ""),
            _norm_source(observation.get("source", "")),
            _norm_source(observation.get("target", "")),
        )
        existing = unique.get(key)
        # A byte-for-byte copy registered under another ID is still one source.
        # Prefer the stronger classification without adding a second vote.
        if existing is None or observation.get("authority", 0) >= existing.get("authority", 0):
            unique[key] = observation
    return unique.values()


def aggregate(rows: list[dict[str, Any]], observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate observations into glossary rows without silently discarding variants."""
    existing = {_norm_source(row["source"]): _norm_row(row) for row in rows}
    groups: dict[str, list[dict[str, Any]]] = {}
    for obs in _unique_observations(observations):
        key = _norm_source(obs.get("source", ""))
        if key:
            groups.setdefault(key, []).append(obs)

    result: list[dict[str, Any]] = []
    for key, items in groups.items():
        base = existing.get(key)
        variants: dict[str, dict[str, Any]] = {}
        for obs in items:
            target = (obs.get("target") or "").strip()
            if not target:
                continue
            vkey = _norm_source(target)
            v = variants.setdefault(vkey, {
                "target": target,
                "count": 0,
                "score": 0.0,
                "sources": [],
                "methods": [],
                "kinds": [],
                "source_kinds": [],
                "authority": 0.0,
                "tier": "low",
                "alignment_confidence": 0.0,
                "volume_bonus": 0.0,
                "edition": "",
                "edition_bonus": 0.0,
                "confidence": 0.0,
                "evidence": "",
                "observations": [],
            })
            v["observations"].append(obs)
            v["count"] += int(obs.get("count", 1))
            bonus = float(obs.get("volume_bonus", 1.0))
            edition_bonus = float(obs.get("edition_bonus", 1.0))
            v["score"] += float(obs.get("authority", 0.3)) * bonus * edition_bonus * math.log1p(int(obs.get("count", 1)))
            v["authority"] = max(v["authority"], float(obs.get("authority", 0.3)))
            v["volume_bonus"] = max(v["volume_bonus"], bonus)
            v["edition_bonus"] = max(v["edition_bonus"], edition_bonus)
            if obs.get("edition"):
                v["edition"] = str(obs.get("edition"))
            v["tier"] = _tier(v["authority"])
            if obs.get("alignment_confidence") is not None:
                v["alignment_confidence"] = max(v["alignment_confidence"], float(obs["alignment_confidence"]))
            for sid in obs.get("legacy_sources", [obs.get("source_id", "")]):
                if sid and sid not in v["sources"]:
                    v["sources"].append(sid)
            method = str(obs.get("method", ""))
            if method and method not in v["methods"]:
                v["methods"].append(method)
            basis = str(obs.get("basis", obs.get("source_kind", "model")))
            if basis and basis not in v["kinds"]:
                v["kinds"].append(basis)
            skind = str(obs.get("source_kind", basis))
            if skind and skind not in v["source_kinds"]:
                v["source_kinds"].append(skind)
            v["confidence"] = max(v["confidence"], float(obs.get("confidence", 0.5)))
            if not v["evidence"] and obs.get("evidence"):
                v["evidence"] = str(obs.get("evidence"))

        row = dict(base) if base else {
            "id": "",
            "source": items[0].get("source", ""),
            "target": "",
            "type": items[0].get("type", "other"),
            "gender": "",
            "aliases": "",
            "entity_id": "",
            "confidence": 0.5,
            "confidence_band": "unknown",
            "confidence_basis": "",
            "evidence": "",
            "evidence_count": 0,
            "locked": "false",
            "status": STATUS_CANDIDATE,
            "decision_source": "",
            "first_chapter": "",
            "reviewed_at": "",
            "edition": "",
            "superseded_by": "",
            "notes": "",
            "candidates": "",
            "candidate_origins": "",
            "candidate_details": "",
        }
        for obs in items:
            row["aliases"] = _join_aliases([row.get("aliases", ""), obs.get("aliases", "")])
            if not row.get("type") or row.get("type") == "other":
                row["type"] = obs.get("type", "other")
            if not row.get("gender") and obs.get("gender"):
                row["gender"] = obs.get("gender")
            if not row.get("evidence") and obs.get("evidence"):
                row["evidence"] = obs["evidence"]

        ordered = sorted(variants.values(), key=lambda v: (-v["score"], -v["count"], v["target"]))
        details = [
            {
                "target": v["target"],
                "count": v["count"],
                "score": round(v["score"], 4),
                "sources": v["sources"],
                "methods": v["methods"],
                "kinds": v["kinds"],
                "source_kinds": v["source_kinds"],
                "authority": round(v["authority"], 4),
                "tier": v["tier"],
                "alignment_confidence": round(v["alignment_confidence"], 4),
                "volume_bonus": round(v["volume_bonus"], 4),
                "edition": v["edition"],
                "edition_bonus": round(v["edition_bonus"], 4),
                "confidence": round(v["confidence"], 4),
                "evidence": v["evidence"],
                "observations": v["observations"],
            }
            for v in ordered
        ]

        if base and base.get("locked") == "true" and base.get("target"):
            target = base["target"]
            top = next((v for v in ordered if _norm_source(v["target"]) == _norm_source(target)), None)
            source_kind = SOURCE_USER
            status = STATUS_APPROVED
        elif ordered:
            top = ordered[0]
            target = top["target"]
            source_kind = top["kinds"][0] if top["kinds"] else SOURCE_MODEL
            status = STATUS_CANDIDATE
            if len(ordered) > 1 and ordered[0]["score"] > 0:
                ratio = ordered[1]["score"] / ordered[0]["score"]
                top_tier = ordered[0].get("tier", "low")
                second_tier = ordered[1].get("tier", "low")
                if ratio >= 0.7 and (
                    _tier_rank(top_tier) == _tier_rank(second_tier)
                    or _tier_rank(second_tier) > _tier_rank(top_tier)
                ):
                    status = STATUS_CONFLICT
            if target and any("user" in v["kinds"] for v in ordered if _norm_source(v["target"]) == _norm_source(target)):
                status = STATUS_APPROVED
        else:
            top = None
            target = ""
            source_kind = SOURCE_MODEL
            status = STATUS_CANDIDATE

        row["target"] = target
        row["edition"] = (top["edition"] if top and top.get("edition") else row.get("edition", ""))
        row["confidence"] = float(top["confidence"]) if top else 0.5
        if top and "user" in top.get("kinds", []):
            row["locked"] = "true"
            row["status"] = STATUS_APPROVED
            row["decision_source"] = SOURCE_USER
            row["confidence_basis"] = SOURCE_USER
            row["confidence"] = max(row["confidence"], 0.8)
        row["confidence_band"] = confidence_band(row["confidence"])
        row["confidence_basis"] = source_kind
        row["decision_source"] = source_kind
        row["evidence"] = (top["evidence"] if top else "") or row.get("evidence", "")
        row["evidence_count"] = sum(v["count"] for v in ordered)
        row["status"] = status
        if base and base.get("locked") == "true":
            row["locked"] = "true"
            row["status"] = STATUS_APPROVED
        elif top and "user" in top.get("kinds", []):
            row["locked"] = "true"
            row["status"] = STATUS_APPROVED
            row["decision_source"] = SOURCE_USER
            row["confidence_basis"] = SOURCE_USER
        else:
            row["locked"] = "false"
        if base and base.get("status") == STATUS_DEPRECATED:
            row["status"] = STATUS_DEPRECATED
            row["superseded_by"] = base.get("superseded_by", "")
        alternatives = [v for v in ordered if _norm_source(v["target"]) != _norm_source(target)]
        row["candidates"] = "|".join(v["target"] for v in alternatives)
        row["candidate_origins"] = "|".join((v["sources"][0] if v["sources"] else "") for v in alternatives)
        row["candidate_details"] = json.dumps(details, ensure_ascii=False) if details else ""
        result.append(_norm_row(row))
    # Refreshing a reference may remove an unreviewed candidate. User decisions
    # and deprecated rows remain valid records even when their old evidence is gone.
    result.extend(row for key, row in existing.items() if key not in groups and (
        row.get("locked") == "true" or row.get("status") == STATUS_DEPRECATED or not row.get("target")
    ))
    result.sort(key=lambda r: r["source"])
    return result


def merged(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
    locked: bool = False,
    override: bool = False,
    basis: str = SOURCE_MODEL,
    document_hash: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Compatibility wrapper: merge rows through the observation/aggregation path."""
    observations = observations_from_rows(existing)
    kind = SOURCE_USER if locked else (SOURCE_REFERENCE if override else basis)
    for item in incoming:
        item = _norm_row(item)
        if not item["source"]:
            continue
        observations.append(_obs(
            item["source"], item["target"], "merge:" + (item.get("id") or "new"), kind,
            count=max(1, int(item.get("evidence_count", 0) or 1)),
            method="merge",
            confidence=float(item.get("confidence", 0.5)),
            evidence=item.get("evidence", ""),
            type_=item.get("type", "other"),
            gender=item.get("gender", ""),
            aliases=item.get("aliases", ""),
            document_hash=document_hash,
            locator="csv-term",
        ))
    rows = aggregate(existing, observations)
    conflicts = [
        {"source": row["source"], "kept": row.get("target", ""), "candidate": row.get("candidates", ""), "reason": "merge"}
        for row in rows if row.get("status") == STATUS_CONFLICT
    ]
    return rows, conflicts


def book_text(project: str | Path) -> str:
    project = Path(project)
    parts: list[str] = []
    manifest = read_json(project / "manifest.json", {}) or {}
    for chapter in manifest.get("chapters", []):
        path = project / "work" / "text" / (chapter["id"] + ".json")
        for para in read_json(path, []) or []:
            if para.get("text"):
                parts.append(para["text"])
    return "\n\n".join(parts)


def chapter_text(project: str | Path, chapter_id: str) -> str:
    path = Path(project) / "work" / "text" / (chapter_id + ".json")
    return "\n\n".join(para.get("text", "") for para in (read_json(path, []) or []) if para.get("text"))


def _chunks(text: str, max_tokens: int = 5000) -> list[str]:
    paragraphs = [part for part in (text or "").split("\n\n") if part.strip()]
    chunks: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for para in paragraphs:
        size = token_estimate(para)
        if current and current_tokens + size > max_tokens:
            chunks.append("\n\n".join(current))
            current = []
            current_tokens = 0
        current.append(para)
        current_tokens += size
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def _frequency(text: str, term: str) -> int:
    if not term:
        return 0
    return len(_term_pattern(term).findall(text))


def _term_pattern(term: str):
    if re.search(r"[A-Za-z]", term):
        return re.compile(r"(?<![A-Za-z])" + re.escape(term) + r"(?![A-Za-z])", re.IGNORECASE)
    return re.compile(re.escape(term))


def _sentence_at(text: str, pos: int, width: int = 200) -> str:
    start = pos
    for i in range(pos - 1, max(0, pos - width), -1):
        if text[i] in _SENTENCE_END:
            start = i + 1
            break
    else:
        start = max(0, pos - width)
    end = pos
    for i in range(pos, min(len(text), pos + width)):
        if text[i] in _SENTENCE_END:
            end = i + 1
            break
    else:
        end = min(len(text), pos + width)
    return re.sub(r"\s+", " ", text[start:end]).strip()


def _occurrences(text: str, term: str, k: int = 2) -> list[str]:
    if not term:
        return []
    pattern = _term_pattern(term)
    out: list[str] = []
    seen: set[str] = set()
    for match in pattern.finditer(text):
        sentence = _sentence_at(text, match.start())
        key = re.sub(r"\s+", " ", sentence).casefold()
        if key and key not in seen:
            seen.add(key)
            out.append(sentence)
        if len(out) >= k:
            break
    return out


def _context(text: str, term: str, width: int = 55) -> str:
    if not term:
        return ""
    match = _term_pattern(term).search(text)
    if not match:
        return ""
    start = max(0, match.start() - width)
    end = min(len(text), match.end() + width)
    return re.sub(r"\s+", " ", text[start:end]).strip()


def extract(
    project: str | Path,
    provider: Any,
    references: list[str] | None = None,
    reference_books: list[str] | None = None,
    reference_pairs: list[list[str] | dict[str, Any]] | None = None,
    user_glossary: str | Path | None = None,
) -> dict[str, Any]:
    from .reference import extract_reference_book, extract_reference_pair

    project = Path(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    if provider.name != "mock":
        require_source_ready(project, manifest)
    book = manifest.get("book", {})
    current_volume = book.get("volume") or 0
    current_series = book.get("series_id", "") or ""
    current_edition = book.get("edition", "") or ""
    backend = capabilities_mod.selected_backend(project)
    embedder = None
    llm_align = False
    if backend == "embedding":
        embedder = embedding_mod.load_embedder()
    elif backend == "llm":
        llm_align = True
    rows = load(project)
    text = book_text(project)
    prior_observations = observations_from_rows(rows)
    observations: list[dict[str, Any]] = []
    refreshed = {"model"}
    refreshed_legacy = set()
    reference_records = {item["id"]: item for item in manifest.get("references", []) if item.get("id")}
    quarantine: list[dict[str, Any]] = []

    for ref_path in references or []:
        entry = registry_mod.reference_entry(project, ref_path, "reference_csv")
        refreshed.add(entry["id"])
        if entry.get("legacy_id"):
            refreshed_legacy.add(entry["legacy_id"])
        document_hash = sha256_file(entry["path"])
        bonus = registry_mod.volume_bonus(entry, current_volume, current_series)
        edition_bonus = registry_mod.edition_bonus(entry, current_edition)
        ref_rows = [_norm_row(row) for row in read_csv(entry["path"])]
        for ref in ref_rows:
            observations.append(_obs(
                ref["source"], ref["target"], entry["id"], SOURCE_REFERENCE,
                count=1, method="reference_csv", confidence=float(ref.get("confidence", 0.5)),
                evidence=ref.get("evidence", ""), type_=ref.get("type", "other"),
                gender=ref.get("gender", ""), aliases=ref.get("aliases", ""),
                authority=entry.get("authority"), source_kind=entry.get("kind", "reference_csv"),
                volume_bonus=bonus, edition=entry.get("edition", ""), edition_bonus=edition_bonus,
                document_hash=document_hash, locator="csv-term",
            ))
        reference_records[entry["id"]] = {
            "id": entry["id"], "path": entry["path"], "kind": entry.get("kind", "reference_csv"),
            "language": entry.get("language", ""), "authority": entry.get("authority"),
            "volume_bonus": bonus, "edition_bonus": edition_bonus,
            "edition": entry.get("edition", ""), "terms": len(ref_rows), "added_at": now_iso(),
        }

    for ref_book in reference_books or []:
        entry = registry_mod.reference_entry(project, ref_book, "reference_book")
        bonus = registry_mod.volume_bonus(entry, current_volume, current_series)
        edition_bonus = registry_mod.edition_bonus(entry, current_edition)
        ref_obs, ref_quarantine, ref_meta = extract_reference_book(
            project, ref_book, provider, text, entry=entry, volume_bonus=bonus,
            edition=entry.get("edition", ""), edition_bonus=edition_bonus)
        observations.extend(ref_obs)
        quarantine.extend(ref_quarantine)
        if not any(item.get("reason", "").endswith("_failed") for item in ref_quarantine):
            refreshed.add(ref_meta["id"])
            if entry.get("legacy_id"):
                refreshed_legacy.add(entry["legacy_id"])
        reference_records[ref_meta["id"]] = ref_meta

    for pair in reference_pairs or []:
        if not isinstance(pair, dict):
            if len(pair) != 2:
                raise ValueError("--reference-pair requires SOURCE and TARGET")
            pair = {"source": pair[0], "target": pair[1]}
        source_entry = registry_mod.reference_entry(project, pair["source"], "reference_book")
        target_entry = registry_mod.reference_entry(project, pair["target"], "reference_book")
        bonus = registry_mod.volume_bonus(target_entry, current_volume, current_series)
        edition_bonus = registry_mod.edition_bonus(target_entry, current_edition)
        ref_obs, ref_quarantine, ref_meta = extract_reference_pair(
            project, source_entry["path"], target_entry["path"], provider,
            source_entry=source_entry, target_entry=target_entry, volume_bonus=bonus,
            edition=target_entry.get("edition", ""), edition_bonus=edition_bonus,
            embedder=embedder, llm_align=llm_align, same_work=pair.get("same_work") is True,
            source_volume=pair.get("source_volume", ""), target_volume=pair.get("target_volume", ""),
            chapter_map=pair.get("chapter_map"),
        )
        observations.extend(ref_obs)
        quarantine.extend(ref_quarantine)
        if not any(item.get("reason", "").endswith("_failed") for item in ref_quarantine):
            refreshed.add("pair:" + ref_meta["id"])
            legacy_pair = source_entry.get("legacy_id", source_entry["id"]) + "+" + target_entry.get("legacy_id", target_entry["id"])
            refreshed_legacy.add("pair:" + legacy_pair)
            reference_records.pop(legacy_pair, None)
        reference_records[ref_meta["id"]] = ref_meta

    if user_glossary:
        refreshed.add("user")
        user_hash = sha256_file(user_glossary)
        user_rows = [_norm_row(row) for row in read_csv(user_glossary)]
        for ref in user_rows:
            observations.append(_obs(
                ref["source"], ref["target"], "user", SOURCE_USER,
                count=1, method="user_glossary", confidence=1.0,
                evidence=ref.get("evidence", ""), type_=ref.get("type", "other"),
                gender=ref.get("gender", ""), aliases=ref.get("aliases", ""),
                document_hash=user_hash, locator="csv-term",
            ))

    known = [row["source"] for row in rows if row.get("target") and row.get("locked") == "true"]
    book_hash = sha256_text(text)
    for index, chunk in enumerate(_chunks(text)):
        try:
            new_rows = provider.extract_terms(chunk, known)
        except BudgetExceeded:
            raise
        except Exception as exc:
            raise RuntimeError("term extraction failed: %s" % exc) from exc
        for item in new_rows:
            source = item.get("source", "")
            if not source or not _term_pattern(source).search(chunk):
                continue
            observations.append(_obs(
                source, item.get("target", ""), "model", SOURCE_MODEL,
                count=1, method="model_extract", confidence=float(item.get("confidence", 0.5)),
                evidence=item.get("evidence", ""), type_=item.get("type", "other"),
                gender=item.get("gender", ""), aliases=item.get("aliases", ""),
                document_hash=book_hash, locator="source-block:%d" % index,
            ))
            if source and source not in known:
                known.append(source)

    retained = []
    refreshed_legacy.update(refreshed)
    for item in prior_observations:
        if "legacy_sources" in item:
            remaining = [source for source in item["legacy_sources"] if source not in refreshed_legacy]
            if remaining:
                retained.append(dict(item, source_id=remaining[0], legacy_sources=remaining))
        elif item.get("source_id") not in refreshed:
            retained.append(item)
    rows = aggregate(rows, retained + observations)
    save(project, rows)

    manifest = read_json(project / "manifest.json", {}) or {}
    manifest["stage"] = "glossary_draft"
    manifest["updated_at"] = now_iso()
    manifest["glossary_stats"] = stats(rows)
    for old_id in refreshed_legacy - refreshed:
        reference_records.pop(old_id, None)
    manifest["references"] = registry_mod.list_references(project) or list(reference_records.values())
    write_json(project / "manifest.json", manifest)
    write_json(project / "work" / "quarantine.jsonl", quarantine)
    return {
        "rows": len(rows),
        "conflicts": sum(1 for row in rows if row.get("status") == STATUS_CONFLICT),
        "stats": stats(rows),
        "quarantine": len(quarantine),
    }


def stats(rows: list[dict[str, Any]]) -> dict[str, int]:
    result = {
        "total": len(rows),
        "approved": 0,
        "accepted_default": 0,
        "conflict": 0,
        "candidate": 0,
        "rejected": 0,
        "deprecated": 0,
        "locked": 0,
        "missing_target": 0,
        "entities": len({row.get("entity_id") for row in rows if row.get("entity_id")}),
        "band_high": 0,
        "band_medium": 0,
        "band_low": 0,
        "band_unknown": 0,
    }
    for row in rows:
        status = row.get("status", STATUS_CANDIDATE)
        if status in result:
            result[status] += 1
        if row.get("locked") == "true":
            result["locked"] += 1
        if not row.get("target"):
            result["missing_target"] += 1
        band = row.get("confidence_band", "unknown")
        key = "band_" + band
        if key in result:
            result[key] += 1
    return result


def review(project: str | Path, limit: int = 50, mode: str = "conflicts") -> list[dict[str, Any]]:
    project = Path(project)
    rows = load(project)
    text = book_text(project)
    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        if row["status"] == STATUS_DEPRECATED or row.get("superseded_by"):
            continue
        if row["locked"] == "true" and row["status"] == STATUS_APPROVED:
            continue
        if mode == "conflicts" and row["status"] == STATUS_ACCEPTED_DEFAULT:
            continue
        freq = _frequency(text, row["source"])
        if freq == 0:
            continue
        if mode == "all":
            scored.append((float(freq), row))
            continue
        weight = TYPE_WEIGHT.get(row["type"], 1.0)
        ambiguous = 1.6 if row.get("candidates") else 1.0
        low_conf = max(0.2, 1.2 - _norm_confidence(row.get("confidence")))
        needs = (
            row["status"] == STATUS_CONFLICT
            or bool(row.get("candidates"))
            or _norm_confidence(row.get("confidence")) < 0.7
            or row["status"] == STATUS_CANDIDATE
        )
        if not needs:
            continue
        score = freq * weight * ambiguous * low_conf
        scored.append((score, row))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["source"]))
    selected = [row for _, row in scored[:limit]]
    out: list[dict[str, Any]] = []
    for row in selected:
        details = _json_list(row.get("candidate_details", ""))
        candidates = [str(d.get("target", "")) for d in details if d.get("target")]
        origins = [",".join(d.get("sources", []) or []) for d in details]
        occ = _occurrences(text, row["source"], 2)
        out.append({
            "id": row["id"],
            "source": row["source"],
            "type": row["type"],
            "entity_id": row["entity_id"],
            "confidence": row["confidence"],
            "confidence_band": row["confidence_band"],
            "source_context_1": occ[0] if occ else "",
            "source_context_2": occ[1] if len(occ) > 1 else "",
            "candidate_1": candidates[0] if candidates else row.get("target", ""),
            "candidate_1_origin": origins[0] if origins else row.get("decision_source", ""),
            "candidate_1_confidence": row["confidence"],
            "candidate_2": candidates[1] if len(candidates) > 1 else "",
            "candidate_2_origin": origins[1] if len(origins) > 1 else "",
            "candidate_2_confidence": "",
            "candidates_json": json.dumps(details, ensure_ascii=False),
            "evidence": row.get("evidence", ""),
            "decision": "",
            "note": "",
        })
    write_csv(project / "review.csv", out, REVIEW_FIELDS)
    write_review_markdown(project, out)
    _record_review_policy(project, mode, len(rows), len(out))
    return out


def _record_review_policy(project: Path, mode: str, total: int, queued: int) -> None:
    manifest = read_json(project / "manifest.json", {}) or {}
    manifest["review_policy"] = {
        "mode": mode,
        "total_terms": total,
        "queued": queued,
        "decided_at": now_iso(),
    }
    write_json(project / "manifest.json", manifest)


def write_review_markdown(project: str | Path, rows: list[dict[str, Any]]) -> None:
    lines = [
        "# 术语审阅",
        "",
        "decision 填 1（采用 candidate_1）、2（采用 candidate_2）或直接填自定义译名；留空表示暂不处理。",
        "candidate_2 之后还有候选时，见每条的候选表；可把想要的译名直接填进 decision。",
        "confidence_band 仅是对数值置信度的粗略分档，不是可信度评级；可信度由 status + decision_source + evidence_count + evidence 共同表达。",
        "",
    ]
    for row in rows:
        details = _json_list(row.get("candidates_json", ""))
        lines.append("## %s  [%s]  (%s)" % (row.get("source", ""), row.get("id", ""), row.get("type", "")))
        lines.append("")
        lines.append("- 置信度: %s（%s）" % (row.get("confidence", ""), row.get("confidence_band", "")))
        lines.append("- 原文上下文 1: %s" % (row.get("source_context_1") or "（无）"))
        if row.get("source_context_2"):
            lines.append("- 原文上下文 2: %s" % row.get("source_context_2"))
        if details:
            lines.append("- 候选:")
            for i, detail in enumerate(details, start=1):
                lines.append("  %d. %s | 次数=%s | 来源=%s | 分数=%s" % (
                    i, detail.get("target", ""), detail.get("count", ""),
                    ", ".join(detail.get("sources", []) or []), detail.get("score", "")))
        else:
            lines.append("- 候选: （无）")
        if row.get("evidence"):
            lines.append("- 证据: %s" % row.get("evidence"))
        lines.append("- decision: ")
        lines.append("")
    (Path(project) / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def apply(project: str | Path, accept_all: bool = False, policy: str = "user") -> dict[str, Any]:
    project = Path(project)
    rows = load(project)
    changed = 0
    if policy == "accept":
        for row in rows:
            if row["status"] == STATUS_DEPRECATED or row.get("superseded_by"):
                continue
            if row["status"] == STATUS_APPROVED and row["locked"] == "true":
                continue
            if not row.get("target"):
                continue
            row["status"] = STATUS_ACCEPTED_DEFAULT
            row["decision_source"] = SOURCE_DEFAULT
            row["locked"] = "false"
            row["reviewed_at"] = now_iso()
            changed += 1
    else:
        index = {row["id"]: row for row in rows}
        decisions = read_csv(project / "review.csv")
        for item in decisions:
            row = index.get(item.get("id", ""))
            if row is None:
                continue
            decision = (item.get("decision") or "").strip()
            if not decision and not accept_all:
                continue
            if decision == "2":
                target = (item.get("candidate_2") or "").strip()
            elif decision in ("1", ""):
                target = (item.get("candidate_1") or row.get("target") or "").strip()
            else:
                target = decision
            if not target:
                continue
            row["target"] = target
            row["status"] = STATUS_APPROVED
            row["locked"] = "true"
            row["decision_source"] = SOURCE_USER
            row["confidence_basis"] = SOURCE_USER
            row["reviewed_at"] = now_iso()
            row["candidates"] = ""
            row["candidate_origins"] = ""
            row["notes"] = (row.get("notes", "") + " | reviewed " + now_iso()).strip(" |")
            changed += 1
    save(project, rows)

    manifest = read_json(project / "manifest.json", {}) or {}
    version = int(manifest.get("glossary_version", 0)) + 1
    manifest["glossary_version"] = version
    manifest["stage"] = "glossary_frozen"
    manifest.pop("handoff", None)
    manifest["updated_at"] = now_iso()
    manifest["glossary_stats"] = stats(rows)
    policy_record = manifest.get("review_policy", {})
    policy_record["applied_policy"] = policy
    policy_record["applied_at"] = now_iso()
    policy_record["changed"] = changed
    manifest["review_policy"] = policy_record
    write_json(project / "manifest.json", manifest)

    history_path = project / "work" / "glossary-history.jsonl"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    with history_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "version": version,
            "at": now_iso(),
            "action": "apply-review",
            "policy": policy,
            "changed": changed,
            "stats": stats(rows),
        }, ensure_ascii=False) + "\n")
    return {"version": version, "changed": changed, "stats": stats(rows)}


def subset_for_text(rows: list[dict[str, Any]], text: str, include_aliases: bool = True) -> list[dict[str, Any]]:
    hits = []
    for row in rows:
        if not row.get("target") or row.get("status") == STATUS_DEPRECATED or row.get("superseded_by"):
            continue
        names = [row["source"]]
        if include_aliases:
            names += _split_aliases(row.get("aliases", ""))
        for name in names:
            if not name:
                continue
            if re.search(r"[A-Za-z]", name):
                pattern = r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])"
                if re.search(pattern, text, flags=re.IGNORECASE):
                    hits.append(row)
                    break
            elif name in text:
                hits.append(row)
                break
    hits.sort(key=lambda row: len(row["source"]), reverse=True)
    return hits


def glossary_lines(rows: list[dict[str, Any]]) -> list[str]:
    lines = []
    for row in rows:
        if not row.get("target") or row.get("status") == STATUS_DEPRECATED or row.get("superseded_by"):
            continue
        lines.append("%s => %s" % (row["source"], row["target"]))
        for alias in _split_aliases(row.get("aliases", "")):
            if alias and alias != row["source"]:
                lines.append("%s => %s" % (alias, row["target"]))
    return lines


def character_card(rows: list[dict[str, Any]]) -> str:
    lines = []
    for row in rows:
        if row.get("type") != "person" or not row.get("target"):
            continue
        bits = ["%s => %s" % (row["source"], row["target"])]
        if row.get("gender"):
            bits.append("性别: " + row["gender"])
        if row.get("aliases"):
            bits.append("别名: " + row["aliases"])
        lines.append("；".join(bits))
    return "\n".join(lines[:40])


def deprecate(project: str | Path, term_id: str, superseded_by: str = "", reason: str = "") -> dict[str, Any]:
    project = Path(project)
    rows = load(project)
    index = {row["id"]: row for row in rows}
    row = index.get(term_id)
    if row is None:
        raise ValueError("term id not found: " + term_id)
    if superseded_by and superseded_by not in index:
        raise ValueError("superseded_by term id not found: " + superseded_by)
    row["status"] = STATUS_DEPRECATED
    row["superseded_by"] = superseded_by
    row["locked"] = "false"
    row["reviewed_at"] = now_iso()
    row["notes"] = (row.get("notes", "") + " | deprecated " + now_iso() + ((": " + reason) if reason else "")).strip(" |")
    save(project, rows)
    manifest = read_json(project / "manifest.json", {}) or {}
    manifest["glossary_stats"] = stats(rows)
    manifest["updated_at"] = now_iso()
    write_json(project / "manifest.json", manifest)
    return {"id": term_id, "superseded_by": superseded_by, "status": STATUS_DEPRECATED}


def example(project: str | Path, provider: Any, term_id: str, candidate_index: int = 1) -> str:
    project = Path(project)
    rows = load(project)
    row = next((r for r in rows if r["id"] == term_id), None)
    if row is None:
        raise ValueError("term id not found: " + term_id)
    details = _json_list(row.get("candidate_details", ""))
    if candidate_index > 1 and len(details) >= candidate_index:
        candidate = str(details[candidate_index - 1].get("target", ""))
    else:
        candidate = row.get("target", "")
    if not candidate:
        raise ValueError("candidate %d is empty for term %s" % (candidate_index, term_id))
    text = book_text(project)
    source_context = _context(text, row["source"])
    return provider.example(row["source"], candidate, source_context)
