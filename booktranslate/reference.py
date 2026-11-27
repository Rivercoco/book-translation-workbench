from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from lxml import etree

from . import align as align_mod
from . import chaptering, plain
from .budget import BudgetExceeded
from .epub import _chapter_title, _collect_blocks, _norm, _parser, localname
from .formats import detect_format
from .util import now_iso, sha256_file, sha256_text

_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def _cjk_ratio(text: str) -> float:
    visible = re.sub(r"\s+", "", text or "")
    if not visible:
        return 0.0
    return len(_CJK_RE.findall(visible)) / len(visible)


def _paragraphs_from_epub(path: Path) -> list[str]:
    return [text for chapter in chaptering.load_epub(path).chapters for text in chapter.paragraphs]


def _paragraphs_from_html(path: Path) -> list[str]:
    root = etree.fromstring(path.read_bytes(), parser=_parser())
    body = root
    if localname(root.tag) != "body":
        bodies = [el for el in root.iter() if localname(el.tag) == "body"]
        if not bodies:
            raise ValueError("HTML has no body: " + str(path))
        body = bodies[0]
    blocks: list[etree._Element] = []
    _collect_blocks(body, blocks)
    return [_norm("".join(el.itertext())) for el in blocks if _norm("".join(el.itertext()))]


def load_reference(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    fmt = detect_format(p)
    if fmt == "epub":
        paragraphs = _paragraphs_from_epub(p)
    elif fmt in ("txt", "md"):
        text = plain.decode(p.read_bytes())
        raw_lines = [line.strip() for line in text.splitlines() if line.strip()]
        langs = [
            "zh" if _cjk_ratio(line) >= 0.5 else ("en" if _LATIN_RE.search(line) else "other")
            for line in raw_lines
        ]
        alternating = sum(
            1 for i in range(len(langs) - 1)
            if langs[i] != langs[i + 1] and "other" not in (langs[i], langs[i + 1])
        )
        if len(raw_lines) >= 4 and alternating >= max(2, len(raw_lines) // 4):
            # Bilingual line-per-paragraph layout: keep line boundaries.
            paragraphs = raw_lines
        else:
            paragraphs = []
            for _, body in plain.split_chapters(text):
                paragraphs.extend(body)
    elif fmt == "html":
        paragraphs = _paragraphs_from_html(p)
    else:
        raise ValueError("unsupported reference format: " + fmt)

    ratio = _cjk_ratio("".join(paragraphs))
    if ratio >= 0.7:
        language = "zh"
    elif ratio <= 0.1:
        language = "en"
    else:
        language = "mixed"

    pairs: list[dict[str, Any]] = []
    if language == "mixed":
        # Only accept source-first pairs: Latin paragraph followed by a CJK paragraph.
        # This keeps the pair direction stable when the reference is target-first.
        for i in range(len(paragraphs) - 1):
            a, b = paragraphs[i], paragraphs[i + 1]
            if _cjk_ratio(a) <= 0.2 and _cjk_ratio(b) >= 0.5 and _LATIN_RE.search(a):
                pairs.append({"source": a, "target": b, "locator": "paragraphs:%d:%d" % (i + 1, i + 2)})

    return {
        "path": str(p),
        "format": fmt,
        "paragraphs": paragraphs,
        "language": language,
        "cjk_ratio": round(ratio, 3),
        "pairs": pairs,
        "bilingual": len(pairs) >= 3,
    }


def _extract_pair_evidence(
    provider: Any, pairs: list[dict[str, Any]], source_id: str, document_hash: str,
    authority: float, source_kind: str, volume_bonus: float, edition: str, edition_bonus: float,
    quarantine: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    from .glossary import SOURCE_REFERENCE_BOOK, _obs, _term_pattern

    observations: list[dict[str, Any]] = []
    for start in range(0, len(pairs), 30):
        batch = pairs[start:start + 30]
        try:
            extracted = provider.extract_pairs([(pair["source"], pair["target"]) for pair in batch])
        except BudgetExceeded:
            raise
        except Exception as exc:
            quarantine.append({"kind": source_kind, "reason": "pair_extraction_failed", "detail": str(exc)})
            continue
        for item in extracted:
            source = str(item.get("source", "")).strip()
            target = str(item.get("target", "")).strip()
            index = item.get("pair_index")
            pair = batch[index] if type(index) is int and 0 <= index < len(batch) else None
            source_match = _term_pattern(source).search(pair["source"]) if pair and source else None
            target_match = _term_pattern(target).search(pair["target"]) if pair and target else None
            if not source_match or not target_match:
                quarantine.append({
                    "kind": source_kind, "source_id": source_id, "pair_index": index,
                    "source": source, "target": target, "reason": "unverified_pair_evidence",
                })
                continue
            # Store short excerpts derived from the verified source spans.
            snippets = [
                pair[side][max(0, match.start() - 45):match.end() + 45]
                for side, match in (("source", source_match), ("target", target_match))
            ]
            observations.append(_obs(
                source, target, source_id, SOURCE_REFERENCE_BOOK, count=1,
                method=pair.get("method", "bilingual_pair"),
                confidence=float(item.get("confidence", 0.6) or 0.6),
                evidence=" / ".join(snippets),
                type_=str(item.get("type", "other") or "other"),
                authority=min(authority, 0.60) if "score" in pair and pair.get("confidence") != "high" else authority,
                source_kind=source_kind, volume_bonus=volume_bonus,
                edition=edition, edition_bonus=edition_bonus,
                alignment_confidence=pair.get("score"), document_hash=document_hash, locator=pair["locator"],
            ))
    return observations


def extract_reference_book(
    project: str | Path,
    path: str | Path,
    provider: Any,
    source_text: str,
    entry: dict[str, Any] | None = None,
    volume_bonus: float = 1.0,
    edition: str = "",
    edition_bonus: float = 1.0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Extract observations from a reference book.

    Returns (observations, quarantine, metadata). Unlinkable material goes to
    quarantine, and budget exceptions stop the entire command.
    """
    from .glossary import _obs, _term_pattern, AUTHORITY_REFERENCE_BOOK, SOURCE_REFERENCE_BOOK

    entry = entry or {}
    source_id = str(entry.get("id") or ("book:" + Path(path).stem))
    authority = float(entry.get("authority", AUTHORITY_REFERENCE_BOOK))
    source_kind = str(entry.get("kind", "reference_book"))
    ref = load_reference(path)
    document_hash = sha256_file(path)
    observations: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    meta = {
        "id": source_id,
        "path": str(path),
        "kind": source_kind,
        "role": "related",
        "language": ref["language"],
        "authority": authority,
        "volume_bonus": float(volume_bonus),
        "edition": edition,
        "edition_bonus": float(edition_bonus),
        "series_id": entry.get("series_id", ""),
        "volumes": entry.get("volumes", []),
        "bilingual": ref["bilingual"],
        "paragraphs": len(ref["paragraphs"]),
        "terms": 0,
        "added_at": now_iso(),
    }

    if ref["bilingual"] and ref["pairs"]:
        observations = _extract_pair_evidence(
            provider, ref["pairs"][:300], source_id, document_hash, authority,
            source_kind, volume_bonus, edition, edition_bonus, quarantine,
        )
        meta["terms"] = len(observations)
        return observations, quarantine, meta

    if ref["language"] == "zh":
        text = "\n\n".join(ref["paragraphs"])
        try:
            targets = provider.extract_target_terms(text)
        except BudgetExceeded:
            raise
        except Exception as exc:
            quarantine.append({"kind": "reference_book", "path": str(path), "reason": "target_term_extraction_failed", "detail": str(exc)})
            return observations, quarantine, meta
        try:
            inferred = provider.infer_sources(targets, source_text)
        except BudgetExceeded:
            raise
        except Exception as exc:
            quarantine.append({"kind": "reference_book", "path": str(path), "reason": "source_inference_failed", "detail": str(exc)})
            return observations, quarantine, meta
        extracted_targets = {str(item.get("target", "")).strip() for item in targets}
        for item in inferred:
            source = str(item.get("source", "")).strip()
            target = str(item.get("target", "")).strip()
            if not source or not target:
                continue
            if not _term_pattern(source).search(source_text or ""):
                quarantine.append({
                    "kind": "reference_book", "path": str(path),
                    "source": source, "target": target,
                    "reason": "inferred_source_not_found_in_current_book",
                })
                continue
            if target not in extracted_targets or target not in text:
                quarantine.append({
                    "kind": "reference_book", "source_id": source_id, "target": target,
                    "reason": "inferred_target_not_found_in_reference",
                })
                continue
            observations.append(_obs(
                source, target, source_id, SOURCE_REFERENCE_BOOK,
                count=1,
                method="inferred_from_target_only",
                confidence=float(item.get("confidence", 0.4) or 0.4),
                evidence=str(item.get("evidence", "")),
                type_=str(item.get("type", "other") or "other"),
                authority=authority,
                source_kind=source_kind,
                volume_bonus=volume_bonus,
                edition=edition,
                edition_bonus=edition_bonus,
                document_hash=document_hash, locator="target-only-inference",
            ))
        meta["terms"] = len(observations)
        return observations, quarantine, meta

    if ref["language"] == "mixed":
        quarantine.append({
            "kind": "reference_book", "path": str(path),
            "reason": "bilingual_layout_not_recognized",
            "detail": "mixed-language reference but no source-first paragraph pairs were found; provide a glossary CSV or a source-first bilingual layout",
        })
    else:
        quarantine.append({
            "kind": "reference_book", "path": str(path),
            "reason": "source_language_only",
            "detail": "reference book is source-language only; it has no target terms",
        })
    return observations, quarantine, meta


def load_document(path: str | Path) -> list[align_mod.Chapter]:
    """Load a reference book as an ordered list of chapters."""
    p = Path(path)
    fmt = detect_format(p)
    if fmt == "epub":
        return chaptering.load_epub(p).chapters
    if fmt in ("txt", "md"):
        text = plain.decode(p.read_bytes())
        return [
            align_mod.Chapter(title, body)
            for title, body in plain.split_chapters(text)
            if body
        ]
    if fmt == "html":
        root = etree.fromstring(p.read_bytes(), parser=_parser())
        body = root
        if localname(root.tag) != "body":
            bodies = [el for el in root.iter() if localname(el.tag) == "body"]
            if not bodies:
                raise ValueError("HTML has no body: " + str(p))
            body = bodies[0]
        blocks: list[etree._Element] = []
        _collect_blocks(body, blocks)
        paragraphs = [_norm("".join(el.itertext())) for el in blocks]
        paragraphs = [text for text in paragraphs if text]
        return [align_mod.Chapter(_chapter_title(root, p.stem), paragraphs)]
    raise ValueError("unsupported reference format: " + fmt)


def load_scoped_document(path: str | Path, scope: str = "") -> chaptering.Document:
    fmt = detect_format(path)
    if fmt == "epub":
        return chaptering.load_epub(path, scope)
    if scope:
        raise ValueError("TOC volume selection requires an EPUB input")
    return chaptering.Document(load_document(path), Path(path).stem)


def align_pair(
    source: chaptering.Document, target: chaptering.Document, *, same_work: bool = False,
    chapter_map: list[dict[str, list[int]]] | None = None, embedder: Any = None, provider: Any = None,
) -> dict[str, Any]:
    """Keep structural previews available while requiring identity confirmation for evidence."""
    if not source.chapters or not target.chapters:
        raise ValueError("both sides must contain readable chapters")
    ready = same_work and not source.diagnostics and not target.diagnostics
    result = align_mod.align_documents(source.chapters, target.chapters, embedder=embedder,
                                       grouped=True, chapter_map=chapter_map)
    if provider is not None and ready:
        result = _refine_with_llm(result, source.chapters, target.chapters, provider)
    result["identity"] = {"same_work_confirmed": same_work, "eligible_for_evidence": ready,
                          "source_title": source.title, "target_title": target.title,
                          "source_volume": source.scope, "target_volume": target.scope}
    result["input_diagnostics"] = {"source": source.diagnostics, "target": target.diagnostics}
    result["excluded_frontmatter"] = {"source": source.excluded_pages, "target": target.excluded_pages}
    result["chapter_index"] = {
        side: [{"index": i + 1, "title": ch.title, "locator": ch.locator, "paragraphs": len(ch.paragraphs)}
               for i, ch in enumerate(document.chapters)]
        for side, document in (("source", source), ("target", target))
    }
    return result


def _refine_with_llm(aligned: dict[str, Any], source_doc: list[align_mod.Chapter],
                     target_doc: list[align_mod.Chapter], provider: Any) -> dict[str, Any]:
    from .alignment_refinement import refine
    return refine(aligned, source_doc, target_doc, provider)


def _evidence_location(pair: dict[str, Any]) -> str:
    """Record every paragraph in a grouped match so evidence remains auditable."""
    parts = []
    for side in ("source", "target"):
        refs = pair.get(side + "_refs", [])
        if refs:
            locations = []
            for row in refs:
                location = re.fullmatch(r"(.*)#p(\d+)-\d+", row.get("locator", ""))
                locations.append("%s#p%d" % (location[1], int(location[2]) + row["paragraph"])
                                 if location else "%d:%d" % (row["chapter"] + 1, row["paragraph"] + 1))
            parts.append(",".join(locations))
        else:
            parts.append("%d:%d" % (pair["chapter_" + side] + 1, pair[side + "_index"] + 1))
    return "aligned-spans:" + "/".join(parts)


def extract_reference_pair(
    project: str | Path,
    source_path: str | Path,
    target_path: str | Path,
    provider: Any,
    source_entry: dict[str, Any] | None = None,
    target_entry: dict[str, Any] | None = None,
    volume_bonus: float = 1.0,
    edition: str = "",
    edition_bonus: float = 1.0,
    embedder: Any = None,
    llm_align: bool = False,
    same_work: bool = False,
    source_volume: str = "",
    target_volume: str = "",
    chapter_map: list[dict[str, list[int]]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Align a source/target pair and extract term pairs from aligned paragraphs."""
    from .glossary import AUTHORITY_REFERENCE_BOOK

    source_entry = source_entry or {}
    target_entry = target_entry or {}
    source_id = str(source_entry.get("id") or ("pair-src:" + Path(source_path).stem))
    target_id = str(target_entry.get("id") or ("pair-tgt:" + Path(target_path).stem))
    pair_id = source_id + "+" + target_id
    if source_volume or target_volume:
        pair_id += "@" + sha256_text(source_volume + "\n" + target_volume).split(":")[1][:12]
    authority = float(target_entry.get("authority", source_entry.get("authority", AUTHORITY_REFERENCE_BOOK)))
    source_kind = str(target_entry.get("kind", source_entry.get("kind", "reference_book")))
    try:
        source_document = load_scoped_document(source_path, source_volume)
        target_document = load_scoped_document(target_path, target_volume)
        source_doc, target_doc = source_document.chapters, target_document.chapters
        document_hash = sha256_text(sha256_file(source_path) + ":" + sha256_file(target_path))
    except Exception as exc:
        return [], [{"kind": "reference_pair", "source": str(source_path), "target": str(target_path), "reason": "document_load_failed", "detail": str(exc)}], {
            "id": pair_id,
            "kind": "reference_pair",
            "source_path": str(source_path),
            "target_path": str(target_path),
            "authority": authority,
            "terms": 0,
            "added_at": now_iso(),
        }

    aligned = align_pair(source_document, target_document, same_work=same_work,
                         chapter_map=chapter_map, embedder=embedder, provider=provider if llm_align else None)
    pairs = aligned["paragraph_pairs"]
    eligible = aligned["identity"]["eligible_for_evidence"]
    keep = [pair for pair in pairs if eligible and pair["confidence"] in ("high", "medium")]
    quarantine: list[dict[str, Any]] = []
    if not eligible:
        quarantine.append({
            "kind": "reference_pair", "source_id": source_id, "target_id": target_id,
            "reason": "same_work_confirmation_required" if not same_work else "reference_input_preflight_failed",
            "input_diagnostics": aligned["input_diagnostics"],
        })
    for pair in pairs:
        if pair["confidence"] == "low":
            quarantine.append({
                "kind": "reference_pair",
                "source": pair["source"],
                "target": pair["target"],
                "reason": "low_alignment_confidence",
                "score": pair["score"],
            })
    for index in aligned["unmatched_source_chapters"]:
        quarantine.append({
            "kind": "reference_pair",
            "source_chapter": index,
            "reason": "unmatched_source_chapter",
        })

    for region in aligned.get("unmatched_paragraph_ranges", []):
        quarantine.append({"kind": "reference_pair", **region,
                           "reason": "alignment_" + region["reason"]})
    located = [
        dict(pair, method=pair.get("method", "bilingual_pair_embedding" if embedder else "bilingual_pair_dp"),
             locator=_evidence_location(pair))
        for pair in keep
    ]
    observations = _extract_pair_evidence(
        provider, located, "pair:" + pair_id, document_hash,
        authority, source_kind, volume_bonus, edition, edition_bonus, quarantine,
    )

    meta = {
        "id": pair_id,
        "kind": "reference_pair",
        "source_id": source_id,
        "target_id": target_id,
        "source_path": str(source_path),
        "target_path": str(target_path),
        "authority": authority,
        "volume_bonus": float(volume_bonus),
        "edition": edition,
        "edition_bonus": float(edition_bonus),
        "source_kind": source_kind,
        "bilingual": True,
        "chapters": len(source_doc),
        "chapter_pairs": len(aligned["chapter_pairs"]),
        "paragraph_pairs": len(pairs),
        "high": sum(1 for pair in pairs if pair["confidence"] == "high"),
        "medium": sum(1 for pair in pairs if pair["confidence"] == "medium"),
        "low": sum(1 for pair in pairs if pair["confidence"] == "low"),
        "terms": len(observations),
        "identity": aligned["identity"],
        "unmatched_paragraph_ranges": aligned.get("unmatched_paragraph_ranges", []),
        "review_windows": aligned.get("review_windows", []),
        "llm_chapters": len(aligned.get("llm_chapters", [])),
        "added_at": now_iso(),
    }
    return observations, quarantine, meta
