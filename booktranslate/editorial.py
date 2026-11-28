"""Project-local context, change tracking and paragraph review decisions."""
from __future__ import annotations

from pathlib import Path

from . import glossary, names
from .draft import export_draft, records
from .epub_preflight import require_source_ready
from .formats import validate_output
from .markup import visible_text
from .util import canonical_json, read_json, sha256_text, token_estimate, write_json

NOTE_KINDS = ("continuity", "voice", "idiom")
REVIEW_KINDS = (*NOTE_KINDS, "meaning", "style")
CONTEXT_TOKENS = 900
DRAFT_SOURCE_TOKENS = 2200


def _file(project: Path) -> Path:
    return project / "work" / "editorial.json"


def _state(project: Path) -> dict:
    return read_json(_file(project), {}) or {}


def _project(project: Path) -> tuple[dict, list[dict]]:
    manifest = read_json(project / "manifest.json", {}) or {}
    if not manifest.get("chapters"):
        raise ValueError("project has no parsed chapters")
    require_source_ready(project, manifest)
    rows = [row for ch in manifest["chapters"]
            for row in read_json(project / "work" / "text" / (ch["id"] + ".json"), [])]
    return manifest, rows


def _targets(project: Path, manifest: dict, *, cached: bool = False) -> dict:
    """Include matching completed chapters, partial authored drafts and optionally valid API blocks."""
    from . import translate

    profile = manifest.get("translation_profile", {})
    result = {}
    use_cache = cached and profile.get("provider") == "openai"
    if use_cache:
        data = names.config(project)
        legacy = names.legacy_terms(glossary.load(project), data)
        plan = names.plan(project, manifest, data)
    for ch in manifest["chapters"]:
        path = project / "work" / "translations" / (ch["id"] + ".json")
        chapter = read_json(path, {}) or {}
        if chapter.get("provider") != "mock":
            result.update({row["id"]: dict(row, target=row["text"]) for row in chapter.get("paragraphs", [])})
        if use_cache:
            source = read_json(project / "work" / "text" / (ch["id"] + ".json"), [])
            for request in translate.chapter_requests(project, ch["id"], source, legacy, profile, name_plan=plan):
                path = project / "work" / "translation-cache" / ch["id"] / (request["key"] + ".json")
                block = translate._load_cached(path, request["key"], request["chunk"], False)
                if block:
                    hashes = {row["id"]: row["source_hash"] for row in request["chunk"]}
                    result.update({row["id"]: {"source_hash": hashes[row["id"]], "target": row["text"]}
                                   for row in block if row["id"] not in result})
    if profile.get("provider") in {None, "draft", "mock"}:
        result.update(records(project))
    return result


def _hash(value) -> str:
    return sha256_text(canonical_json(value))


def _text(row: dict) -> str:
    return row.get("text") or visible_text(row["marked"])


def _matching_targets(rows: list[dict], targets: dict) -> dict:
    return {row["id"]: targets[row["id"]]["target"] for row in rows
            if targets.get(row["id"], {}).get("source_hash") == row["source_hash"]
            and targets[row["id"]].get("target")}


def _policies(project: Path, manifest: dict, rows: list[dict]) -> dict:
    """Fingerprint the conventions that can actually affect each paragraph."""
    config = names.config(project)
    plan = names.plan(project, manifest, config)
    terms = names.legacy_terms(glossary.load(project), config)
    style = _hash(manifest.get("workflow", {}).get("style", ""))
    result = {}
    for row in rows:
        hits = glossary.subset_for_text(terms, _text(row))
        effective = sorted((term["source"], term["target"], term["locked"], term["aliases"]) for term in hits)
        result[row["id"]] = {"style": style, "terminology": _hash([effective, plan.get(row["id"], {})])}
    return result


def checkpoint(project: Path) -> None:
    """Capture the old conventions before a mutation, even on upgraded projects.

    Existing checkpoints are retained until explicit review. A crash just after
    changing a glossary therefore cannot erase the pending review work.
    """
    manifest = read_json(project / "manifest.json", {}) or {}
    if not manifest.get("chapters"):
        return
    state = _state(project)
    baselines = state.setdefault("baselines", {})
    targets = _targets(project, manifest)
    if not targets.keys() - baselines.keys():
        return
    manifest, rows = _project(project)
    missing = [row for row in rows if row["id"] not in baselines]
    written = _matching_targets(missing, targets)
    if written:
        baselines.update(_policies(project, manifest, [row for row in missing if row["id"] in written]))
        write_json(_file(project), state)


def accept_current(project: Path, ids: set[str]) -> None:
    """Mark the exact approved trial paragraphs reviewed under current conventions."""
    manifest, rows = _project(project)
    selected = [row for row in rows if row["id"] in ids]
    written = _matching_targets(selected, _targets(project, manifest))
    if written:
        state = _state(project)
        state.setdefault("baselines", {}).update(
            _policies(project, manifest, [row for row in selected if row["id"] in written]))
        write_json(_file(project), state)


def add_notes(project: Path, notes: list) -> dict:
    """Save human- or agent-authored notes with verified source anchors."""
    _, rows = _project(project)
    index = {row["id"]: row for row in rows}
    if not isinstance(notes, list) or not notes:
        raise ValueError("provide a nonempty JSON array of context notes")
    state = _state(project)
    stored = state.setdefault("notes", {})
    seen = set()
    for note in notes:
        if not isinstance(note, dict):
            raise ValueError("each note must be a JSON object")
        key, kind, pid = (note.get(field) for field in ("id", "kind", "paragraph"))
        text, keywords = note.get("text"), note.get("keywords")
        if not all(isinstance(x, str) for x in (key, kind, pid, text)):
            raise ValueError("notes require id, kind, paragraph and text strings")
        if not key.strip() or key in seen or len(key) > 80 or kind not in NOTE_KINDS or pid not in index:
            raise ValueError("note ID, kind or paragraph is invalid: " + key)
        if not text.strip() or len(text) > 400 or not isinstance(keywords, list) or not 1 <= len(keywords) <= 12 or any(
            not isinstance(word, str) or not word.strip() or len(word) > 100 for word in keywords
        ):
            raise ValueError("a note needs brief text and one to twelve keywords")
        seen.add(key)
        stored[key] = {"id": key, "kind": kind, "paragraph": pid, "text": text.strip(),
                       "keywords": [word.strip() for word in keywords], "source_hash": index[pid]["source_hash"]}
    write_json(_file(project), state)
    return {"saved": len(seen), "total": len(stored)}


def context_notes(project: Path, batch: list[dict], *, limit: int = CONTEXT_TOKENS) -> list[dict]:
    """Retrieve relevant, already encountered context under a deterministic token estimate."""
    if not batch or limit <= 0:
        return []
    text = "\n".join(_text(row) for row in batch)
    before = batch[0]["id"]
    storage = _state(project)
    trial = read_json(project / "work" / "sample.json", {}) or {}
    manifest = read_json(project / "manifest.json", {})
    style = manifest.get("workflow", {}).get("style", "")
    approved = trial.get("status") == "approved" and trial.get("approved_style") == style
    # Explicit idiom decisions belong to their sample context. A hit presents
    # the reasoning and sample rendering as an example, without enforcing it.
    examples = [{"id": "trial-" + str(i), "kind": "idiom", "paragraph": item["paragraph"],
                 "source_hash": next((row["source_hash"] for row in trial["rows"]
                                      if row["id"] == item["paragraph"]), ""),
                 "keywords": [item["source"]], "text": f'{item["source"]} → {item["target"]}。{item["note"]}'}
                for i, item in enumerate(trial.get("idioms", []))] if approved else []
    chosen = []
    linked = {}
    # Paragraph IDs use numeric chapter and paragraph positions. Parse those
    # positions so ordering also works when a book has 100 or more chapters.
    def order(pid: str) -> tuple:
        parts = pid.split(":")
        return (int(parts[0][2:]), int(parts[1][1:]))
    candidates = [*storage.get("notes", {}).values(), *examples]
    for entry in sorted(candidates, key=lambda note: order(note["paragraph"]), reverse=True):
        pid = entry["paragraph"]
        if order(pid) >= order(before) or not glossary.subset_for_text(
            [{"source": word, "target": "hit"} for word in entry["keywords"]], text,
        ):
            continue
        cid = pid.split(":")[0]
        if cid not in linked:
            linked[cid] = {row["id"]: row["source_hash"] for row in read_json(
                project / "work" / "text" / (cid + ".json"), [])}
        if linked[cid].get(pid) != entry["source_hash"]:
            continue
        short = {key: entry[key] for key in ("id", "kind", "paragraph", "text")}
        cost = token_estimate(canonical_json(short))
        if cost <= limit:
            chosen.append(short)
            limit -= cost
    return chosen


def _finding(pid: str, kind: str, note: str, source: dict, target: str,
             *, key: str = "", policy: str = "") -> dict:
    identity = _hash([pid, kind, key or note]).split(":")[-1][:20]
    return {"id": identity, "paragraph": pid, "kind": kind, "note": note,
            "source": _text(source), "target": visible_text(target),
            "fingerprint": _hash([source["source_hash"], target, policy])}


def queue(project: Path, *, qa_report: dict | None = None) -> list[dict]:
    """Combine policy changes, explicit editorial flags and current QA findings."""
    manifest, rows = _project(project)
    index = {row["id"]: row for row in rows}
    state = _state(project)
    written = _matching_targets(rows, _targets(project, manifest))
    baseline = state.get("baselines", {})
    watched = [row for row in rows if row["id"] in baseline and row["id"] in written]
    policies = _policies(project, manifest, watched) if watched else {}
    items = {}
    for pid, current in policies.items():
        for key, value in current.items():
            if baseline[pid].get(key) != value:
                note = {"style": "项目文风已更新，请核对既有译文。",
                        "terminology": "本段适用的术语或首见标注已更新，请核对既有译文。"}[key]
                item = _finding(pid, key, note, index[pid], written[pid], policy=value)
                items[item["id"]] = item
    for flag in state.get("flags", []):
        pid, kind = flag["paragraph"], flag["kind"]
        if pid in index and index[pid]["source_hash"] == flag["source_hash"]:
            item = _finding(pid, kind, flag["note"], index[pid], written.get(pid, ""))
            items[item["id"]] = item
    report = qa_report if qa_report is not None else read_json(project / "qa.json", {}) or {}
    for risk in [*report.get("semantic_risks", []), *report.get("semantic_samples", [])]:
        pid = risk["id"]
        if pid in index and pid in written:
            # Old QA files lack these hashes. Verify excerpts when possible;
            # a fresh QA report also covers rendered first-mention annotations.
            matches = (risk.get("source_hash") == index[pid]["source_hash"]
                       and risk.get("target_hash") == sha256_text(written[pid]))
            if not matches and (risk.get("source") != _text(index[pid])
                                or risk.get("target") != visible_text(written[pid])):
                continue
            item = _finding(pid, risk["code"], risk["note"], index[pid], written[pid], policy="qa")
            items[item["id"]] = item
    for item in items.values():
        decision = state.get("decisions", {}).get(item["id"], {})
        item["status"] = "resolved" if decision.get("fingerprint") == item["fingerprint"] else "pending"
        if item["status"] == "resolved":
            item["decision"] = decision["note"]
    order = {pid: i for i, pid in enumerate(index)}
    return sorted(items.values(), key=lambda item: (order[item["paragraph"]], item["kind"], item["id"]))


def flag(project: Path, paragraph: str, kind: str, note: str) -> dict:
    _, rows = _project(project)
    row = next((r for r in rows if r["id"] == paragraph), None)
    if row is None or not note.strip():
        raise ValueError("provide an existing paragraph ID and a nonempty review note")
    state = _state(project)
    flags = state.setdefault("flags", [])
    entry = {"paragraph": paragraph, "kind": kind, "note": note.strip(), "source_hash": row["source_hash"]}
    if entry not in flags:
        flags.append(entry)
        write_json(_file(project), state)
    return {"id": _finding(paragraph, kind, entry["note"], row, "")["id"], "paragraph": paragraph}


def resolve(project: Path, item_id: str, note: str) -> dict:
    item = next((r for r in queue(project) if r["id"] == item_id), None)
    if item is None or not note.strip():
        raise ValueError("provide a current review ID and a nonempty decision")
    state = _state(project)
    state.setdefault("decisions", {})[item_id] = {"fingerprint": item["fingerprint"], "note": note.strip()}
    write_json(_file(project), state)
    return {"id": item_id, "status": "resolved"}


def resume(project: Path, count: int, output: Path | None) -> dict:
    """Find the next contiguous batch without relying on conversation history."""
    from . import sample, translate

    if not 1 <= count <= 40:
        raise ValueError("resume batch must contain one to forty paragraphs")
    manifest, rows = _project(project)
    written = _matching_targets(rows, _targets(project, manifest, cached=True))
    pending_review = [item for item in queue(project) if item["status"] == "pending"]
    trial = read_json(project / "work" / "sample.json", {}) or {}
    profile = manifest.get("translation_profile") or trial.get("api", {}).get("profile", {})
    # A trial-only project may not have a full translation profile yet.
    route = profile.get("provider", "draft")
    result = {"book": manifest["book"]["title"], "target": manifest["book"]["target_lang"],
              "style": manifest.get("workflow", {}).get("style", ""),
              "sample": trial.get("status"), "policy": manifest.get("workflow", {}).get("sample_policy"),
              "route": "api" if route == "openai" else "draft",
              "written": len(written), "total": len(rows), "pending_reviews": len(pending_review), "batch": None}
    if route == "openai":
        result["api_model"] = profile["model"]
    if not translate.glossary_frozen(manifest):
        result["phase"] = "glossary"
        return result
    if sample.pending(project):
        result.update(phase="sample", sample="needs_review" if trial.get("status") == "approved" else trial.get("status"))
        result["sample_ids"] = [row["id"] for row in trial.get("rows", [])]
        if trial.get("status") == "ready":
            result["sample_files"] = [str(path) for name in ("sample.html", "sample-glossary.csv")
                                      if (path := project / "out" / name).is_file()]
        return result
    offset = next((i for i, row in enumerate(rows) if row["id"] not in written), None)
    if offset is None:
        result["phase"] = "review" if pending_review else "qa"
        return result
    chapter = rows[offset]["id"].split(":")[0]
    selected = []
    source_tokens = 0
    for row in rows[offset:offset + count]:
        if not row["id"].startswith(chapter + ":") or row["id"] in written:
            break
        size = token_estimate(row["marked"])
        if selected and source_tokens + size > DRAFT_SOURCE_TOKENS:
            break
        selected.append(row)
        source_tokens += size

    # Carry nearby approved text and source as reference, but leave translation
    # exchange separate so an agent cannot accidentally resubmit those paragraphs.
    neighbors = rows[max(0, offset - 2):offset] + rows[offset + len(selected):offset + len(selected) + 1]
    context = []
    remaining = CONTEXT_TOKENS
    for row in neighbors:
        pid = row["id"]
        item = {"id": pid, "source": _text(row), "target": visible_text(written.get(pid, ""))}
        if token_estimate(canonical_json(item)) <= remaining:
            remaining -= token_estimate(canonical_json(item))
            context.append(item)
    config = names.config(project)
    plan = names.plan(project, manifest, config)
    legacy = names.legacy_terms(glossary.load(project), config)
    hits = glossary.subset_for_text(legacy, "\n".join(_text(row) for row in selected))
    terms = glossary.glossary_lines(hits)
    terms.extend(f"{source} => {target}" for row in selected
                 for source, target in plan.get(row["id"], {}).get("terms", []))
    result.update(phase="translate", batch={
        "chapter": chapter, "ids": [row["id"] for row in selected], "neighbors": context,
        "terms": list(dict.fromkeys(terms)), "notes": context_notes(project, selected, limit=remaining),
        "source_tokens_estimated": source_tokens, "optional_context_tokens_limit": CONTEXT_TOKENS,
    })
    if output is not None:
        validate_output(project, output)
        export_draft(project, output, [chapter], ids=set(result["batch"]["ids"]))
        result["batch"]["draft"] = str(output)
    return result
