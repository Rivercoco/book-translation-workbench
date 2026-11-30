"""Project terminology with separate written forms, evidence and first mentions."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .markup import insert_visible_suffix, visible_text
from .util import read_json, write_json

STYLES = ("off", "short-first", "full-first")
ROLES = ("full", "short", "alias")
LABEL_FIELDS = ("$source_short", "$source_full", "$target_full")
ORIGINS = ("reference", "editorial", "user", "model")


def config(project: Path) -> dict[str, Any]:
    return read_json(project / "work" / "names.json", {"annotation": "off", "entities": []})


def install(project: Path, path: Path) -> dict[str, Any]:
    """Validate a replacement terminology file before publishing project state."""
    data = read_json(path)
    validate_config(project, data)
    write_json(project / "work" / "names.json", data)
    return data


def validate_config(project: Path, data: dict) -> None:
    if not isinstance(data, dict) or data.get("annotation") not in STYLES or not isinstance(data.get("entities"), list):
        raise ValueError("expected a terminology object with annotation and entities")
    ids = set()
    sources = set()
    for entity in data["entities"]:
        if not isinstance(entity, dict) or not isinstance(entity.get("id"), str) or not entity["id"] or entity["id"] in ids:
            raise ValueError("terminology entity needs a unique nonempty ID")
        ids.add(entity["id"])
        if not isinstance(entity.get("locked", False), bool) or not isinstance(entity.get("first_id", ""), str):
            raise ValueError("entity locked and first_id must be boolean and string respectively")
        if not isinstance(entity.get("forms"), list):
            raise ValueError("entity needs a list of forms: " + entity["id"])
        roles = []
        for form in entity["forms"]:
            if not isinstance(form, dict):
                raise ValueError("each name form must be an object")
            for key in ("source", "target", "role"):
                value = form.get(key)
                if not isinstance(value, str) or not value or value.strip() != value or "\n" in value or "\r" in value:
                    raise ValueError("invalid name form " + key)
            if (form["role"] not in ROLES or not isinstance(form.get("case_sensitive", False), bool)
                    or not isinstance(form.get("locked", False), bool)):
                raise ValueError("invalid name form role, case sensitivity or lock")
            source = form["source"].casefold()
            if source in sources:
                raise ValueError("name form is assigned more than once: " + form["source"])
            sources.add(source)
            roles.append(form["role"])
            proof = form.get("provenance")
            if (not isinstance(proof, dict) or proof.get("kind") not in ORIGINS
                    or not isinstance(proof.get("reference"), str) or not proof["reference"].strip()
                    or not isinstance(proof.get("locator", ""), str)):
                raise ValueError("form needs a provenance kind and reference: " + form["source"])
            if proof["kind"] == "reference" and not proof.get("locator", "").strip():
                raise ValueError("reference provenance needs a locator: " + form["source"])
        if roles.count("full") != 1 or roles.count("short") > 1:
            raise ValueError("each entity needs exactly one full form and at most one short form")
        first_mention = entity.get("first_mention", {})
        if not isinstance(first_mention, dict) or set(first_mention) - set(ROLES):
            raise ValueError("first_mention must map full, short or alias to a list of labels")
        for labels in first_mention.values():
            if not isinstance(labels, list) or len(labels) > 4 or any(
                not isinstance(label, str) or not label.strip() or len(label) > 160
                or label != label.strip() or "\n" in label or "\r" in label
                or (label.startswith("$") and label not in LABEL_FIELDS)
                for label in labels
            ):
                raise ValueError("invalid first_mention labels for " + entity["id"])

    manifest = read_json(project / "manifest.json", {}) or {}
    if not manifest.get("chapters"):
        raise ValueError("project has no parsed chapters")
    # Resolve explicit positions against the original text up front. An old
    # paragraph ID must not attach a name to different text after a re-import.
    plan(project, manifest, data)


def legacy_terms(rows: list[dict[str, Any]], data: dict[str, Any]) -> list[dict[str, Any]]:
    """Treat explicit entity records as the authority for forms they cover."""
    from .glossary import _split_aliases

    forms = {form["source"].casefold() for entity in data["entities"] for form in entity["forms"]}
    if not forms:
        return rows
    result = []
    for row in rows:
        keys = [row["source"], *_split_aliases(row.get("aliases", ""))]
        available = [key for key in keys if key.casefold() not in forms]
        if len(available) == len(keys):
            result.append(row)
        elif available:
            # Preserve any unrelated form in an existing compound glossary row.
            result.append(dict(row, source=available[0], aliases=";".join(available[1:])))
    return result


def _first_mention(entity: dict, form: dict, legacy_style: str) -> str:
    """Resolve explicit labels separately from the current form's body translation."""
    full = next(item for item in entity["forms"] if item["role"] == "full")
    short = next((item["source"] for item in entity["forms"] if item["role"] == "short"), "")
    fields = {"$source_short": short, "$source_full": full["source"], "$target_full": full["target"]}
    overrides = entity.get("first_mention", {})
    if form["role"] in overrides:
        # Explicit rules skip missing fields and duplicate labels, including
        # a source abbreviation identical to the target in the body.
        seen = {form["target"].casefold()}
        labels = []
        for value in overrides[form["role"]]:
            label = fields.get(value, value)
            if label and label.casefold() not in seen:
                labels.append(label)
                seen.add(label.casefold())
    elif legacy_style != "off":
        # Keep legacy output byte-for-byte when no override was given.
        labels = [short, full["source"]] if legacy_style == "short-first" else [full["source"], short]
        labels = [label for label in labels if label]
    else:
        labels = []
    return "（" + "，".join(labels) + "）" if labels else ""


def plan(project: Path, manifest: dict[str, Any], data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Resolve source forms and their first appearances in physical reading order."""
    entities = {entity["id"]: entity for entity in data["entities"]}
    if not entities:
        return {}
    matchers = []
    for eid, entity in entities.items():
        for form in entity["forms"]:
            case = form.get("case_sensitive", form["role"] == "short")
            flags = 0 if case else re.IGNORECASE
            pattern = re.compile(r"(?<![A-Za-z0-9])" + re.escape(form["source"]) + r"(?![A-Za-z0-9])", flags)
            matchers.append((eid, form, pattern))
    seen = set()
    result = {}
    for chapter in manifest["chapters"]:
        for paragraph in read_json(project / "work" / "text" / (chapter["id"] + ".json"), []):
            pid = paragraph["id"]
            source = paragraph.get("text") or visible_text(paragraph["marked"])
            candidates = [
                (match.start(), match.end(), eid, form)
                for eid, form, pattern in matchers for match in pattern.finditer(source)
            ]
            hits = {}
            notes = []
            end_of_match = -1
            # A full form wins over a shorter spelling at the same offset.
            for start, end, eid, form in sorted(candidates, key=lambda x: (x[0], -x[1])):
                if start < end_of_match:
                    continue
                end_of_match = end
                entity = entities[eid]
                pair = (form["source"], form["target"])
                if form.get("locked", entity.get("locked", False)):
                    longer = sorted({other["target"] for other in entity["forms"]
                                     if other["target"] != form["target"] and form["target"] in other["target"]})
                    hits[pair] = (form["target"], longer)
                else:
                    hits.setdefault(pair, None)
                explicit = entity.get("first_id")
                if eid in seen or (explicit and explicit != pid):
                    continue
                seen.add(eid)
                if suffix := _first_mention(entity, form, data["annotation"]):
                    notes.append((form["target"], suffix))
            if hits or notes:
                result[pid] = {"terms": list(hits), "locked": [item for item in hits.values() if item], "notes": notes}
    missing = [eid for eid, entity in entities.items() if entity.get("first_id") and eid not in seen]
    if missing:
        raise ValueError("configured first paragraph does not contain the named form: " + ", ".join(missing))
    return result


def annotate(text: str, entry: dict[str, Any]) -> str:
    """Place each configured label beside the matching visible Chinese form."""
    for target, suffix in entry.get("notes", []):
        if target + suffix not in visible_text(text):
            text = insert_visible_suffix(text, target, suffix)
    return text


def missing_target(text: str, target: str, containing_names: list[str]) -> bool:
    """A full target containing its short form cannot satisfy a short-form lock."""
    for longer in sorted(containing_names, key=len, reverse=True):
        text = text.replace(longer, "\uFFFC")
    return target not in text
