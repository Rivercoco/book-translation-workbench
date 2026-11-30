"""Local terminology research and explicit, source-linked editorial decisions."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re
from urllib.parse import urlsplit
from zipfile import BadZipFile

from lxml.etree import XMLSyntaxError

from . import names
from .draft import _sources
from .glossary import _term_pattern
from .reference import load_reference
from .util import canonical_json, read_csv, read_json, sha256_file, sha256_text, write_json

MAX_REVIEW = 8


def _file(project: Path) -> Path:
    return project / "work" / "term-evidence.json"


def _state(project: Path) -> dict:
    return read_json(_file(project), {}) or {}


def _manifest(project: Path) -> dict:
    manifest = read_json(project / "manifest.json", {}) or {}
    if not manifest.get("chapters"):
        raise ValueError("project has no parsed chapters")
    return manifest


def _field(row: dict, key: str, *, limit: int = 240, optional: bool = False) -> str:
    value = row.get(key, "")
    if not isinstance(value, str) or len(value.strip()) > limit or (not optional and not value.strip()):
        raise ValueError(f"invalid evidence field: {key}")
    return value.strip()


def _form(config: dict, source: str) -> dict:
    for entity in config["entities"]:
        for form in entity["forms"]:
            if form["source"].casefold() == source.casefold():
                return form
    raise ValueError("register this exact source form with bt names import first: " + source)


def _local_rows(path: Path) -> list:
    # Locators refer to extraction order. CSV locators count data rows, not
    # physical lines, since a quoted cell can span several lines.
    if path.suffix.lower() == ".csv":
        rows = read_csv(path)
        return [(f"row:{i}", " | ".join(str(value) for value in row.values() if value))
                for i, row in enumerate(rows, 1)]
    try:
        paragraphs = load_reference(path)["paragraphs"]
    except (BadZipFile, XMLSyntaxError, KeyError) as exc:
        raise ValueError(f"cannot parse reference: {path.name}") from exc
    return [(f"paragraph:{i}", text) for i, text in enumerate(paragraphs, 1)]


def _references(manifest: dict) -> dict:
    return {Path(ref["path"]).resolve(): ref.get("sha256")
            for ref in manifest.get("workflow", {}).get("references", [])}


def _reference_hash(path: Path, known: dict) -> str:
    digest = sha256_file(path)
    if known.get(path) and known[path] != digest:
        raise ValueError(f"reference changed since registration: {path.name}; verify and register it again")
    return digest


def _excerpt(text: str, start: int, end: int) -> str:
    left, right = max(0, start - 72), min(len(text), end + 88)
    return ("…" if left else "") + text[left:right] + ("…" if right < len(text) else "")


def find(project: Path, source: str, also: list[str], files: list[Path], limit: int) -> dict:
    """Search visible original and reference text. A hit is a lead, not a translation pair."""
    if not 1 <= limit <= 30:
        raise ValueError("term search limit must be from 1 to 30")
    manifest = _manifest(project)
    queries = dict.fromkeys([source, *also])
    # Include the recorded aliases and renderings when the source already
    # belongs to a named entity. The caller can supply other candidate terms.
    for entity in names.config(project)["entities"]:
        if any(form["source"].casefold() == source.casefold() for form in entity["forms"]):
            for form in entity["forms"]:
                queries[form["source"]] = None
                queries[form["target"]] = None
    if any(not query.strip() or len(query) > 160 for query in queries):
        raise ValueError("term queries must contain one to 160 characters")
    patterns = {query: _term_pattern(query) for query in queries}

    def search(rows, *, kind: str, reference: str) -> list[dict]:
        # Give each spelling a chance to show up even when another spelling
        # occurs repeatedly at the beginning of a long reference.
        hits = {query: [] for query in patterns}
        for locator, text in rows:
            matches = [(match.start(), match.end(), query) for query, pattern in patterns.items()
                       if (match := pattern.search(text))]
            occupied = []
            # A longer spelling owns an overlapping hit. This keeps a short
            # query such as MAC from consuming the slot for Mac火炮.
            for start, end, query in sorted(matches, key=lambda item: item[0] - item[1]):
                if any(start < right and end > left for left, right in occupied):
                    continue
                occupied.append((start, end))
                if len(hits[query]) < limit:
                    hits[query].append({"query": query, "kind": kind, "reference": reference, "locator": locator,
                                        "excerpt": _excerpt(text, start, end)})
            if all(len(bucket) == limit for bucket in hits.values()):
                break
        return [bucket[i] for i in range(limit) for bucket in hits.values() if i < len(bucket)][:limit]

    known = _references(manifest)
    original = ((row["id"], row.get("text") or row["marked"]) for group in _sources(project, manifest, []) for row in group)
    result = search(original, kind="source", reference=manifest["book"]["title"])
    failures, seen = [], set()
    for path in dict.fromkeys(path.expanduser().resolve() for path in (files or list(known))):
        try:
            digest = _reference_hash(path, known)
            if digest in seen:
                continue
            result.extend(search(_local_rows(path), kind="reference", reference=str(path)))
            seen.add(digest)
        except (OSError, ValueError, RuntimeError) as exc:
            failures.append({"reference": str(path), "error": str(exc)})
    return {"source": source, "queries": list(queries), "matches": result, "unreadable": failures}


def record(project: Path, rows: list, *, allow_web: bool = False) -> dict:
    """Record verified local observations or externally checked, labeled web observations."""
    known = _references(_manifest(project))
    if not isinstance(rows, list) or not rows:
        raise ValueError("provide a nonempty array of evidence")
    state = _state(project)
    observations = state.setdefault("observations", {})
    local = {}
    accepted = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("each evidence entry must be an object")
        source = _field(row, "source", limit=160)
        target = _field(row, "target", limit=160)
        kind = _field(row, "kind")
        reference = _field(row, "reference", limit=2048)
        locator = _field(row, "locator")
        context = _field(row, "context", optional=True)
        edition = _field(row, "edition", optional=True)
        if kind == "reference":
            path = Path(reference).expanduser().resolve()
            if path not in local:
                local[path] = (_reference_hash(path, known), dict(_local_rows(path)))
            identity, indexed = local[path]
            if locator not in indexed or not _term_pattern(target).search(indexed[locator]):
                raise ValueError(f"reference locator does not contain {target!r}: {path.name} {locator}")
            reference = str(path)
            label = path.name
        elif kind == "web":
            if not allow_web:
                raise ValueError("web evidence recording requires --allow-web")
            parsed = urlsplit(reference)
            if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username is not None:
                raise ValueError("web evidence needs a public http(s) URL without credentials")
            label = _field(row, "title")
            # The CLI stays offline. The supplied short quotation establishes
            # the reported wording; the agent must check the page separately.
            observed = _field(row, "observed", limit=320)
            if not _term_pattern(target).search(observed):
                raise ValueError("web evidence quote must contain the candidate wording")
            identity = reference
        else:
            raise ValueError("evidence kind must be reference or web")
        evidence_id = sha256_text(canonical_json([kind, identity, locator, source.casefold(), target])).split(":")[-1][:20]
        item = {"id": evidence_id, "source": source, "target": target, "kind": kind, "reference": reference,
                "label": label, "locator": locator, "context": context, "edition": edition}
        if kind == "web":
            item["observed"] = observed
        accepted.append(item)
    new = 0
    for item in accepted:
        if observations.setdefault(item["id"], item) is item:
            new += 1
    write_json(_file(project), state)
    return {"new": new, "duplicates": len(accepted) - new, "total": len(observations)}


def shortlist(project: Path, rows: list, *, empty_reason: str | None = None) -> dict:
    """Screen the whole book and retain the terms that need a reader's choice."""
    manifest = _manifest(project)
    if not isinstance(rows, list) or len(rows) > MAX_REVIEW:
        raise ValueError(f"provide at most {MAX_REVIEW} shortlisted names")
    if empty_reason is not None:
        empty_reason = _field({"reason": empty_reason}, "reason")
        if rows:
            raise ValueError("an empty-list reason is only valid with an empty shortlist")
    config = names.config(project)
    seen, saved = set(), []
    paragraphs = {p["id"]: p.get("text") or p["marked"]
                  for group in _sources(project, manifest, []) for p in group} if rows else {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("each reviewed name must be an object")
        source = _form(config, _field(row, "source", limit=160))["source"]
        if source in seen:
            raise ValueError("duplicate shortlisted source: " + source)
        seen.add(source)
        pattern = _term_pattern(source)
        paragraph = _field(row, "paragraph", optional=True)
        if not paragraph:
            paragraph = next((pid for pid, text in paragraphs.items() if pattern.search(text)), "")
        if not (match := pattern.search(paragraphs.get(paragraph, ""))):
            raise ValueError("shortlisted source does not occur at the chosen paragraph: " + source)
        entry = {"source": source, "reason": _field(row, "reason"), "paragraph": paragraph,
                 "excerpt": _excerpt(paragraphs[paragraph], *match.span()),
                 "suggested": _field(row, "suggested", optional=True, limit=160)}
        options = row.get("options", [])
        if not isinstance(options, list) or len(options) > 4 or any(not isinstance(item, dict) for item in options):
            raise ValueError("provide at most four wording options for each term")
        if options:
            entry["options"] = [{"target": _field(item, "target", limit=160), "reason": _field(item, "reason")}
                                for item in options]
            if len({item["target"] for item in entry["options"]}) != len(options):
                raise ValueError("wording options must be distinct")
        saved.append(entry)
    state = _state(project)
    state["shortlist"] = saved
    state["empty_reason"] = empty_reason or ""
    write_json(_file(project), state)
    return {"shortlist": saved}


def screening(project: Path) -> tuple[bool, str]:
    """Distinguish an intentionally empty list from skipping the screening."""
    state = _state(project)
    reason = state.get("empty_reason", "")
    return bool(state.get("shortlist") or reason), reason


def review(project: Path, source: str = "") -> list[dict]:
    """Return compact review data, keeping quotations and local paths private."""
    state = _state(project)
    config = names.config(project)
    guided = _manifest(project).get("workflow", {}).get("guided", False)
    entities = {form["source"]: (entity, form) for entity in config["entities"] for form in entity["forms"]}
    selected = [{"source": source, "reason": "", "suggested": "", "paragraph": "", "excerpt": ""}] if source else state.get("shortlist", [])
    observations = defaultdict(list)
    for item in state.get("observations", {}).values():
        observations[item["source"].casefold()].append(item)
    result = []
    for index, item in enumerate(selected, 1):
        form = _form(config, item["source"])
        choices = defaultdict(list)
        for candidate in observations[form["source"].casefold()]:
            choices[candidate["target"]].append(
                {field: candidate[field] for field in ("id", "kind", "label", "locator", "context", "edition")}
                | ({"url": candidate["reference"]} if candidate["kind"] == "web" else {}))
        row = {**item, "current": form["target"], "decision": form["provenance"].get("decision", ""),
               "candidates": [{"target": target, "evidence": evidence} for target, evidence in choices.items()]}
        if guided:
            entity, _ = entities[form["source"]]
            # Show the rule for each role. The entity's first matched source
            # form determines which one will actually be rendered.
            row.update(row_id=f"T{index}", first_mention=[
                {"source": variant["source"], "text": variant["target"] +
                 names._first_mention(entity, variant, config["annotation"])}
                for variant in entity["forms"] if variant["role"] != "alias" or variant == form
            ])
        result.append(row)
    return result


def decide(project: Path, source: str, target: str, note: str, evidence_id: str = "", *,
           first_mention: dict | None = None) -> dict:
    """Save the reader's selected wording without discarding alternatives."""
    from .editorial import checkpoint

    data = names.config(project)
    form = _form(data, source)
    target = _field({"target": target}, "target", limit=160)
    note = _field({"note": note}, "note")
    if evidence_id:
        evidence = _state(project).get("observations", {}).get(evidence_id)
        if not evidence or evidence["source"].casefold() != source.casefold() or evidence["target"] != target:
            raise ValueError("evidence must support exactly the chosen source and target")
        detail = {"kind": "reference", "reference": evidence["reference"], "locator": evidence["locator"],
                  "source_kind": evidence["kind"], "evidence_id": evidence_id}
    else:
        detail = {"kind": "user", "reference": "reader decision"}
    form.update(target=target, provenance={**detail, "decision": note})
    if _manifest(project).get("workflow", {}).get("guided"):
        form["locked"] = True
    if first_mention is not None:
        if not isinstance(first_mention, dict):
            raise ValueError("first-mention rules must map roles to label lists")
        entity = next(item for item in data["entities"] if form in item["forms"])
        entity["first_mention"] = {**entity.get("first_mention", {}), **first_mention}
    names.validate_config(project, data)
    # Capture the former paragraph rules before publishing the new target.
    checkpoint(project)
    write_json(project / "work" / "names.json", data)
    return {"source": form["source"], "target": form["target"], "decision": note}
