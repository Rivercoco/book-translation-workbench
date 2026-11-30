from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from . import TOOL_NAME, __version__, capabilities as capabilities_mod, entities as entities_mod, estimate as estimate_mod, glossary as glossary_mod, pack as pack_mod, qa as qa_mod, registry as registry_mod, translate as translate_mod
from . import names as names_mod
from . import deliver, editorial, sample as sample_mod, term_evidence, workflow
from .budget import BudgetLedger
from .draft import apply_drafts, export_draft, import_draft
from .epub_preflight import source_errors
from .formats import parse_document
from .llm import BudgetExceeded, ProviderError, make_provider
from .reference import align_pair, load_scoped_document
from .util import project_write_lock, read_json, slugify, write_json


def _find_project(value: str | None) -> Path:
    if value:
        return Path(value).expanduser().resolve()
    current = Path.cwd().resolve()
    for candidate in [current] + list(current.parents):
        if (candidate / "manifest.json").exists():
            return candidate
    return current


def _provider(args: argparse.Namespace, project: Path, require_budget: bool = False):
    if (
        require_budget and args.provider != "mock"
        and args.budget is None and BudgetLedger(project, None).limit is None
    ):
        raise BudgetExceeded("remote LLM alignment requires --budget or an existing project cap")
    provider = make_provider(
        kind=args.provider,
        model=args.model,
        api_key=args.api_key,
        base_url=args.base_url,
        price_in=args.price_input,
        price_out=args.price_output,
    )
    manifest = read_json(project / "manifest.json", {}) or {}
    provider.target_lang = manifest.get("book", {}).get("target_lang", "zh-Hans")
    provider.configure_budget(project, args.budget)
    return provider


def _add_budget(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--budget", type=float, default=None, metavar="USD",
                        help="cumulative project cap for remote requests, including prior attempts")


def _emit(args: argparse.Namespace, data: Any, text: str) -> None:
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    elif not args.quiet:
        print(text)


def _common() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--project", "-p", help="project directory (default: nearest manifest.json)")
    parser.add_argument("--provider", default=os.environ.get("BT_PROVIDER", "mock"), choices=["mock", "openai", "deepseek"])
    parser.add_argument("--model", default=os.environ.get("BT_MODEL", ""))
    parser.add_argument("--base-url", default=os.environ.get("BT_BASE_URL", ""))
    parser.add_argument("--api-key", default=os.environ.get("BT_API_KEY", ""))
    parser.add_argument("--price-input", type=float, default=None, help="USD per 1M input tokens")
    parser.add_argument("--price-output", type=float, default=None, help="USD per 1M output tokens")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    return parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bt", description="Glossary-first book translation workflow (EPUB/TXT/MD/HTML)")
    parser.add_argument("--version", action="version", version=f"{TOOL_NAME} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    common = _common()

    p_init = sub.add_parser("init", parents=[common], help="create a project from a book file")
    p_init.add_argument("file", help="path to .epub/.txt/.md/.html")
    p_init.add_argument("--target", default="zh-Hans")
    p_init.add_argument("--keep-image-page", action="append", default=[], metavar="ZIP_MEMBER",
                        help="confirm an image-only EPUB page should be preserved unchanged")
    p_init.add_argument("--volume", type=int, default=0, help="current volume number for volume-aware scoring")
    p_init.add_argument("--series", default="", help="series id for volume-aware scoring")
    p_init.add_argument("--edition", default="", help="current edition label for edition-aware scoring")
    p_init.set_defaults(func=cmd_init)

    p_start = sub.add_parser("start", parents=[common], help="start or resume a book with explicit input roles")
    p_start.add_argument("file", type=Path, metavar="BOOK")
    p_start.add_argument("--reference", type=Path, action="append", default=[], metavar="FILE")
    p_start.add_argument("--target", required=True, help="selected target language tag, e.g. zh-Hant")
    p_start.add_argument("--output-edition", choices=workflow.EDITIONS)
    p_start.add_argument("--sample-policy", choices=workflow.SAMPLE_POLICIES)
    p_start.add_argument("--guided", action="store_true", help="persist a full-book Agent workflow")
    p_start.set_defaults(func=cmd_start)

    p_book = sub.add_parser("book", help="book metadata")
    bsub = p_book.add_subparsers(dest="book_command", required=True)
    p_bset = bsub.add_parser("set", parents=[common], help="set volume/series metadata")
    p_bset.add_argument("--volume", type=int, default=None)
    p_bset.add_argument("--series", default=None)
    p_bset.add_argument("--edition", default=None)
    p_bset.add_argument("--source-lang", help="source language tag, useful for TXT or Markdown")
    p_bset.add_argument("--target-title", help="translated EPUB title in reader libraries")
    p_bset.add_argument("--toc-labels", type=Path, help="JSON mapping of source to translated EPUB labels")
    p_bset.add_argument("--output-edition", choices=workflow.EDITIONS,
                        help="save the reader's default export choice for this project")
    p_bset.add_argument("--sample-policy", choices=workflow.SAMPLE_POLICIES)
    p_bset.add_argument("--style", help="save the reader's approved translation style")
    p_bset.set_defaults(func=cmd_book_set)

    p_preflight = sub.add_parser("preflight", parents=[common], help="show source coverage and import diagnostics")
    p_preflight.set_defaults(func=cmd_preflight)

    p_status = sub.add_parser("status", parents=[common], help="show project status")
    p_status.set_defaults(func=cmd_status)

    p_resume = sub.add_parser("resume", parents=[common], help="recover the next draft batch and its context")
    p_resume.add_argument("--paragraphs", type=int, default=8)
    p_resume.add_argument("--out", type=Path, help="write only the selected draft rows as JSONL")
    p_resume.set_defaults(func=cmd_resume)

    p_notes = sub.add_parser("notes", parents=[common], help="save paragraph-anchored context notes")
    p_notes.add_argument("file", type=Path)
    p_notes.set_defaults(func=cmd_notes)

    p_review = sub.add_parser("review", help="read or record paragraph-level editorial reviews")
    reviews = p_review.add_subparsers(dest="review_command", required=True)
    listing = reviews.add_parser("list", parents=[common])
    listing.add_argument("--chapter")
    listing.add_argument("--all", action="store_true", help="include resolved findings")
    listing.add_argument("--priority", choices=editorial.REVIEW_PRIORITIES, help="filter editorial findings by priority")
    listing.set_defaults(func=cmd_review_list)
    flagged = reviews.add_parser("add", parents=[common])
    flagged.add_argument("paragraph")
    flagged.add_argument("--kind", choices=editorial.REVIEW_KINDS, required=True)
    flagged.add_argument("--note", required=True)
    flagged.add_argument("--source-excerpt", help="exact original excerpt for a confirmed semantic finding")
    flagged.add_argument("--confirmed", action="store_true", help="block formal export until this defect is resolved")
    flagged.set_defaults(func=cmd_review_add)
    resolved = reviews.add_parser("resolve", parents=[common])
    resolved.add_argument("id")
    resolved.add_argument("--note", required=True)
    resolved.set_defaults(func=cmd_review_resolve)

    p_align = sub.add_parser("align", parents=[common], help="detect capabilities, select backend, or preview alignment")
    p_align.add_argument("--source")
    p_align.add_argument("--target")
    p_align.add_argument("--inspect-contents", metavar="EPUB", help="show available TOC selectors without aligning")
    p_align.add_argument("--source-volume", default="", help="TOC section or START..STOP (exclusive)")
    p_align.add_argument("--target-volume", default="", help="TOC section or START..STOP (exclusive)")
    p_align.add_argument("--chapter-map", type=Path, help="JSON file with confirmed source/target chapter groups")
    p_align.add_argument("--confirm-same-work", action="store_true", help="confirm both selected volumes are versions of one work")
    p_align.add_argument("--limit", type=int, default=20)
    p_align.add_argument("--review-limit", type=int, default=50, help="number of review items with excerpts in Markdown")
    p_align.add_argument("--capabilities", action="store_true", help="show available alignment backends")
    p_align.add_argument("--backend", choices=["auto", "lexical", "embedding", "llm"], default="auto")
    p_align.add_argument("--save", action="store_true", help="save the selected backend to the project and device preferences")
    p_align.add_argument("--allow-model-download", action="store_true")
    _add_budget(p_align)
    p_align.set_defaults(func=cmd_align)

    p_est = sub.add_parser("estimate", parents=[common], help="estimate token usage and cost")
    p_est.add_argument("--output-ratio", type=float, default=1.3)
    p_est.add_argument("--retry-factor", type=float, default=1.15)
    p_est.add_argument("--currency", default="USD")
    p_est.set_defaults(func=cmd_estimate)

    p_series = sub.add_parser("series", help="series registry")
    ssub = p_series.add_subparsers(dest="series_command", required=True)
    p_sinit = ssub.add_parser("init", parents=[common], help="create a series")
    p_sinit.add_argument("--title", required=True)
    p_sinit.add_argument("--author", default="")
    p_sinit.add_argument("--id", default="")
    p_sinit.set_defaults(func=cmd_series_init)
    p_slist = ssub.add_parser("list", parents=[common], help="list series")
    p_slist.set_defaults(func=cmd_series_list)

    p_ref = sub.add_parser("reference", help="reference registry")
    rsub = p_ref.add_subparsers(dest="reference_command", required=True)
    p_radd = rsub.add_parser("add", parents=[common], help="register a reference source")
    p_radd.add_argument("--path", required=True)
    p_radd.add_argument("--kind", choices=registry_mod.KIND_CHOICES, default="reference_book")
    p_radd.add_argument("--series", default="")
    p_radd.add_argument("--volumes", default="")
    p_radd.add_argument("--edition", default="")
    p_radd.add_argument("--translator", default="")
    p_radd.add_argument("--publisher", default="")
    p_radd.add_argument("--authority", type=float, default=None)
    p_radd.add_argument("--language", default="")
    p_radd.add_argument("--id", default="")
    p_radd.set_defaults(func=cmd_reference_add)
    p_rlist = rsub.add_parser("list", parents=[common], help="list references with authority and integrity")
    p_rlist.set_defaults(func=cmd_reference_list)
    p_rset = rsub.add_parser("set", parents=[common], help="update a reference")
    p_rset.add_argument("id")
    p_rset.add_argument("--authority", type=float, default=None)
    p_rset.add_argument("--kind", choices=registry_mod.KIND_CHOICES, default=None)
    p_rset.add_argument("--series", default=None)
    p_rset.add_argument("--volumes", default=None)
    p_rset.add_argument("--edition", default=None)
    p_rset.add_argument("--translator", default=None)
    p_rset.set_defaults(func=cmd_reference_set)
    p_rrem = rsub.add_parser("remove", parents=[common], help="remove a reference")
    p_rrem.add_argument("id")
    p_rrem.set_defaults(func=cmd_reference_remove)
    p_rmig = rsub.add_parser("migrate", parents=[common], help="migrate v0.3 manifest.references")
    p_rmig.set_defaults(func=cmd_reference_migrate)

    p_gloss = sub.add_parser("glossary", help="glossary commands")
    gsub = p_gloss.add_subparsers(dest="glossary_command", required=True)

    p_extract = gsub.add_parser("extract", parents=[common], help="extract candidate terms")
    p_extract.add_argument("--reference", action="append", default=[], help="reference glossary CSV (repeatable)")
    p_extract.add_argument("--reference-book", action="append", default=[], help="reference book file (EPUB/TXT/MD/HTML), repeatable")
    p_extract.add_argument("--reference-pair", nargs=2, action="append", default=[], metavar=("SOURCE", "TARGET"), help="aligned source/target book pair, repeatable")
    p_extract.add_argument("--confirm-same-work", action="store_true",
                           help="confirm that each --reference-pair contains versions of one work")
    p_extract.add_argument("--reference-pair-spec", type=Path, action="append", default=[],
                           help="JSON pair definition with per-work identity, volume and chapter map")
    p_extract.add_argument("--glossary", help="user-provided glossary CSV (locked)")
    p_extract.add_argument("--web", action="store_true", help="legacy flag; record verified findings with bt names evidence --allow-web")
    _add_budget(p_extract)
    p_extract.set_defaults(func=cmd_glossary_extract)

    p_review = gsub.add_parser("review", parents=[common], help="create a review queue")
    p_review.add_argument("--limit", type=int, default=50)
    p_review.add_argument("--mode", choices=["conflicts", "all"], default="conflicts")
    p_review.set_defaults(func=cmd_glossary_review)

    p_apply = gsub.add_parser("apply", parents=[common], help="apply decisions and freeze")
    p_apply.add_argument("--yes", action="store_true", help="accept candidate_1 for every queued row (user)")
    p_apply.add_argument("--policy", choices=["user", "accept"], default="user")
    p_apply.set_defaults(func=cmd_glossary_apply)

    p_greuse = gsub.add_parser("reuse", parents=[common], help="import a previously delivered glossary JSON")
    p_greuse.add_argument("file", type=Path)
    p_greuse.set_defaults(func=cmd_glossary_reuse)

    p_example = gsub.add_parser("example", parents=[common], help="generate a synthetic example sentence for a candidate")
    p_example.add_argument("--id", required=True)
    p_example.add_argument("--candidate", type=int, choices=[1, 2], default=1)
    _add_budget(p_example)
    p_example.set_defaults(func=cmd_glossary_example)

    p_deprecate = gsub.add_parser("deprecate", parents=[common], help="mark a term as deprecated/superseded")
    p_deprecate.add_argument("--id", required=True)
    p_deprecate.add_argument("--superseded-by", default="")
    p_deprecate.add_argument("--reason", default="")
    p_deprecate.set_defaults(func=cmd_glossary_deprecate)

    p_entities = gsub.add_parser("entities", parents=[common], help="report similar names and entity candidates")
    p_entities.add_argument("--threshold", type=float, default=0.82)
    p_entities.add_argument("--limit", type=int, default=50)
    p_entities.set_defaults(func=cmd_glossary_entities)

    p_collisions = gsub.add_parser("collisions", parents=[common], help="report target-name collisions")
    p_collisions.set_defaults(func=cmd_glossary_collisions)

    p_names = sub.add_parser("names", help="manage name forms, provenance and first mention labels")
    nsub = p_names.add_subparsers(dest="names_command", required=True)
    p_nimport = nsub.add_parser("import", parents=[common], help="validate and replace the project name configuration")
    p_nimport.add_argument("file", type=Path)
    p_nimport.set_defaults(func=cmd_names_import)
    p_nshow = nsub.add_parser("show", parents=[common], help="list full and short forms with their provenance")
    p_nshow.add_argument("--source", default="", help="filter by an exact original form")
    p_nshow.set_defaults(func=cmd_names_show)

    p_nfind = nsub.add_parser("find", parents=[common], help="search the source and local references for terms")
    p_nfind.add_argument("source")
    p_nfind.add_argument("--also", action="append", default=[], help="search an additional spellout or rendering")
    p_nfind.add_argument("--reference", type=Path, action="append", default=[], help="search these local files")
    p_nfind.add_argument("--limit", type=int, default=8, help="maximum results per document")
    p_nfind.set_defaults(func=cmd_names_find)
    p_nevidence = nsub.add_parser("evidence", parents=[common], help="record terminology evidence")
    p_nevidence.add_argument("file", type=Path)
    p_nevidence.add_argument("--allow-web", action="store_true", help="accept agent-verified web sources in this file")
    p_nevidence.set_defaults(func=cmd_names_evidence)
    p_nshortlist = nsub.add_parser("shortlist", parents=[common], help="select high-impact terms for the trial")
    p_nshortlist.add_argument("file", type=Path)
    p_nshortlist.add_argument("--empty-reason", help="explain why screening found no terms to confirm")
    p_nshortlist.set_defaults(func=cmd_names_shortlist)
    p_nreview = nsub.add_parser("review", parents=[common], help="inspect the trial shortlist or one term")
    p_nreview.add_argument("--source", default="")
    p_nreview.set_defaults(func=cmd_names_review)
    p_ndecide = nsub.add_parser("decide", parents=[common], help="record a reader-approved form and its provenance")
    p_ndecide.add_argument("source")
    p_ndecide.add_argument("target")
    p_ndecide.add_argument("--note", required=True)
    p_ndecide.add_argument("--evidence-id", default="")
    p_ndecide.add_argument("--first-mention", type=Path, help="JSON mapping of source roles to first-mention labels")
    p_ndecide.set_defaults(func=cmd_names_decide)

    p_translate = sub.add_parser("translate", parents=[common], help="translate the book")
    p_translate.add_argument("--sample", type=int, default=0, help="only the first N chapters")
    p_translate.add_argument("--force", action="store_true")
    _add_budget(p_translate)
    p_translate.set_defaults(func=cmd_translate)

    p_draft = sub.add_parser("draft", help="exchange locally authored paragraphs without a provider")
    dsub = p_draft.add_subparsers(dest="draft_command", required=True)
    p_dexport = dsub.add_parser("export", parents=[common], help="export source paragraph IDs as editable JSONL")
    p_dexport.add_argument("--out", type=Path, required=True)
    p_dexport.add_argument("--chapter", action="append", default=[], metavar="ID")
    p_dexport.set_defaults(func=cmd_draft_export)
    p_dimport = dsub.add_parser("import", parents=[common], help="merge edited draft rows and update complete chapters")
    p_dimport.add_argument("file", type=Path)
    p_dimport.set_defaults(func=cmd_draft_import)
    p_dapply = dsub.add_parser("apply", parents=[common], help="update translations from stored authored paragraphs")
    p_dapply.set_defaults(func=cmd_draft_apply)

    p_excerpt = sub.add_parser("sample", help="prepare, render, or approve a short excerpt")
    esub = p_excerpt.add_subparsers(dest="sample_command", required=True)
    p_prepare = esub.add_parser("prepare", parents=[common], help="export a contiguous sample draft")
    p_prepare.add_argument("--chapter")
    p_prepare.add_argument("--start", type=int, help="one-based starting paragraph")
    p_prepare.add_argument("--paragraphs", type=int, default=4)
    p_prepare.set_defaults(func=cmd_sample_prepare)
    p_sgenerate = esub.add_parser("translate", parents=[common], help="translate the sample with the selected API")
    _add_budget(p_sgenerate)
    p_sgenerate.set_defaults(func=cmd_sample_generate)
    p_idioms = esub.add_parser("idioms", parents=[common], help="attach contextual idiom examples to the trial")
    p_idioms.add_argument("file", type=Path)
    p_idioms.set_defaults(func=cmd_sample_idioms)
    p_schoices = esub.add_parser("choices", parents=[common], help="attach sample sentence alternatives")
    p_schoices.add_argument("file", type=Path)
    p_schoices.set_defaults(func=cmd_sample_choices)
    p_schoose = esub.add_parser("choose", parents=[common], help="save the reader's chosen sentence wording")
    p_schoose.add_argument("id")
    p_schoose.add_argument("text")
    p_schoose.add_argument("--scope", choices=("passage", "book"), default="passage")
    p_schoose.set_defaults(func=cmd_sample_choose)
    esub.add_parser("build", parents=[common], help="build trial reading and its glossary").set_defaults(func=cmd_sample_build)
    esub.add_parser("approve", parents=[common], help="record the reader's approval").set_defaults(func=cmd_sample_approve)

    p_qa = sub.add_parser("qa", parents=[common], help="run consistency checks")
    p_qa.add_argument("--allow-untranslated", action="store_true")
    p_qa.add_argument("--allow-missing", action="store_true", help="skip chapters that have not been translated (sample runs)")
    p_qa.set_defaults(func=cmd_qa)

    p_build = sub.add_parser("build", parents=[common], help="build the translated book")
    edition = p_build.add_mutually_exclusive_group()
    edition.add_argument("--bilingual", dest="bilingual", action="store_true",
                         help="export the original and translation together")
    edition.add_argument("--target-only", dest="bilingual", action="store_false",
                         help="export the translation only, overriding the project choice")
    edition.add_argument("--both", dest="bilingual", action="store_const", const="both",
                         help="export both editions from the same translations")
    p_build.set_defaults(bilingual=None)
    p_build.add_argument("--preview", action="store_true", help="label an incomplete or mock output as a preview")
    p_build.add_argument("--epubcheck", metavar="EXECUTABLE", help="run a local EPUBCheck executable before formal publication")
    p_build.add_argument("--out")
    p_build.add_argument("--out-dir", type=Path, help="destination directory for editions and glossary")
    p_build.set_defaults(func=cmd_build)

    p_pack = sub.add_parser("pack", help="portable project packs")
    psub = p_pack.add_subparsers(dest="pack_command", required=True)

    p_ps = psub.add_parser("summary", parents=[common], help="summarize the project")
    p_ps.set_defaults(func=cmd_pack_summary)

    p_save = psub.add_parser("save", parents=[common], help="save a .btpack")
    p_save.add_argument("--series", default="")
    p_save.add_argument("--out", default="")
    p_save.add_argument("--no-alignment", action="store_true")
    p_save.set_defaults(func=cmd_pack_save)

    p_export = psub.add_parser("export", parents=[common], help="copy a pack to a path")
    p_export.add_argument("pack")
    p_export.add_argument("--out", required=True)
    p_export.set_defaults(func=cmd_pack_export)

    p_import = psub.add_parser("import", parents=[common], help="import a pack's glossary as candidates")
    p_import.add_argument("pack")
    p_import.add_argument("--force", action="store_true")
    p_import.set_defaults(func=cmd_pack_import)

    p_diff = psub.add_parser("diff", parents=[common], help="diff a pack against the project")
    p_diff.add_argument("pack")
    p_diff.set_defaults(func=cmd_pack_diff)

    p_decline = psub.add_parser("decline", parents=[common], help="record that the user declined to save")
    p_decline.add_argument("--reason", default="")
    p_decline.set_defaults(func=cmd_pack_decline)

    p_pub = psub.add_parser("publish", parents=[common], help="publish glossary-only pack")
    p_pub.add_argument("pack")
    p_pub.add_argument("--out", required=True)
    p_pub.add_argument("--license", default="CC-BY-4.0")
    p_pub.set_defaults(func=cmd_pack_publish)

    return parser


def _default_output(project: Path, preview: bool = False, bilingual: bool = False) -> Path:
    manifest = read_json(project / "manifest.json", {}) or {}
    fmt = manifest.get("book", {}).get("format", "epub")
    ext = {"epub": ".epub", "txt": ".txt", "md": ".md", "html": ".html"}.get(fmt, ".epub")
    # Keep both editions available when the user exports them from one project.
    language = manifest.get("book", {}).get("target_lang", "zh-Hans")
    suffix = ("." + ("zh" if language == "zh-Hans" else language)
              + (".bilingual" if bilingual else "") + (".preview" if preview else ""))
    return project / "out" / (slugify(manifest.get("book", {}).get("title", "book")) + suffix + ext)


def cmd_series_init(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    entry = registry_mod.init_series(project, args.title, author=args.author, series_id=args.id)
    _emit(args, entry, "series: %s (%s)" % (entry["title"], entry["id"]))
    return 0


def cmd_series_list(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = registry_mod.load_series(project)
    _emit(args, data, json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def cmd_reference_add(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    entry = registry_mod.add_reference(
        project, args.path, kind=args.kind, series_id=args.series,
        volumes=args.volumes or None, edition=args.edition, translator=args.translator,
        publisher=args.publisher, authority=args.authority, language=args.language,
        reference_id=args.id,
    )
    _emit(args, entry, "registered %s: %s (authority=%.2f, tier=%s)" % (
        entry["id"], entry["path"], entry["authority"], registry_mod.tier(entry["authority"])))
    return 0


def cmd_reference_list(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = registry_mod.list_references(project)
    if args.json:
        _emit(args, data, "")
        return 0
    lines = []
    for item in data:
        lines.append("%s | %s | authority=%.2f (%s) | exists=%s | sha256_ok=%s | %s" % (
            item.get("id"), item.get("kind"), float(item.get("authority", 0)),
            item.get("tier"), item.get("exists"), item.get("sha256_ok"), item.get("path")))
    _emit(args, data, "\n".join(lines) if lines else "(no references)")
    return 0


def cmd_reference_set(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    entry = registry_mod.set_reference(
        project, args.id, authority=args.authority, kind=args.kind,
        series_id=args.series, volumes=args.volumes, edition=args.edition,
        translator=args.translator,
    )
    _emit(args, entry, "updated %s (authority=%.2f)" % (entry["id"], entry["authority"]))
    return 0


def cmd_reference_remove(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = registry_mod.remove_reference(project, args.id)
    _emit(args, data, "removed " + args.id)
    return 0


def cmd_reference_migrate(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = registry_mod.migrate_legacy(project)
    _emit(args, data, "migrated %d references" % len(data))
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    file = Path(args.file).expanduser()
    if not file.exists():
        raise ValueError("book file not found: " + str(file))
    project = Path(args.project).expanduser() if args.project else Path(slugify(file.stem))
    manifest = parse_document(file, project, target_lang=workflow.language_tag(args.target),
                              keep_image_pages=tuple(args.keep_image_page))
    if args.volume:
        manifest["book"]["volume"] = args.volume
    if args.series:
        manifest["book"]["series_id"] = args.series
    if args.edition:
        manifest["book"]["edition"] = args.edition
    write_json(project / "manifest.json", manifest)
    preflight = manifest.get("source_preflight")
    if preflight and not preflight["ready"]:
        print("source preflight blocked; preview only until errors are resolved (bt preflight)", file=sys.stderr)
    _emit(args, manifest, "initialized %s: %d chapters, %d paragraphs, volume=%s, series=%s -> %s" % (
        manifest["book"]["title"], manifest["book"]["chapter_count"], manifest["book"]["paragraph_count"],
        manifest["book"].get("volume", ""), manifest["book"].get("series_id", ""), project))
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    source = args.file.expanduser()
    project = Path(args.project).expanduser().resolve() if args.project else Path(slugify(source.stem)).resolve()
    data = workflow.start(project, source, args.target, [path.expanduser() for path in args.reference],
                          edition=args.output_edition, sample_policy=args.sample_policy, guided=args.guided)
    _emit(args, dict(data, project=str(project)), ("resumed " if data["resumed"] else "started ") + str(project))
    return 0


def cmd_book_set(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    manifest = read_json(project / "manifest.json", {}) or {}
    book = manifest.setdefault("book", {})
    if args.volume is not None:
        book["volume"] = args.volume if args.volume > 0 else None
    if args.series is not None:
        book["series_id"] = args.series
    if args.edition is not None:
        book["edition"] = args.edition
    if args.source_lang is not None:
        if not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", args.source_lang):
            raise ValueError("invalid source language tag")
        book["source_lang"] = args.source_lang
    if args.target_title is not None:
        book["target_title"] = args.target_title.strip()
    if args.output_edition is not None:
        book["output_edition"] = args.output_edition
    if args.sample_policy is not None:
        manifest.setdefault("workflow", {})["sample_policy"] = args.sample_policy
    if args.style is not None:
        editorial.checkpoint(project)
        manifest.setdefault("workflow", {})["style"] = args.style.strip()
    if args.toc_labels is not None:
        labels = read_json(args.toc_labels.expanduser())
        if not isinstance(labels, dict) or not all(
            isinstance(key, str) and key.strip() and isinstance(value, str) and value.strip()
            for key, value in labels.items()
        ):
            raise ValueError("TOC labels must be a JSON object of nonempty source and target strings")
        book["toc_labels"] = labels
    write_json(project / "manifest.json", manifest)
    _emit(args, {key: book.get(key) for key in
                 ("volume", "series_id", "edition", "source_lang", "target_title", "toc_labels", "output_edition")},
          "book metadata: volume=%s series=%s edition=%s output=%s" % (
              book.get("volume", ""), book.get("series_id", ""), book.get("edition", ""), book.get("output_edition", "")))
    return 0


def cmd_preflight(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    manifest = read_json(project / "manifest.json", {}) or {}
    report = manifest.get("source_preflight") or read_json(project / "work" / "source-preflight.json")
    if report is None:
        if manifest.get("book", {}).get("format") not in {"txt", "md"}:
            raise ValueError("no source preflight; initialize the book with the current version")
        report = {"format": manifest["book"]["format"], "issues": [],
                  "chapters": len(manifest.get("chapters", [])),
                  "paragraphs": sum(chapter["paragraphs"] for chapter in manifest.get("chapters", []))}
    errors = source_errors(project, manifest)
    if not manifest:
        errors = [row["member"] + ": " + row["detail"] for row in report["issues"] if row["severity"] == "error"]
    data = {**report, "ready": not errors and bool(manifest), "current_errors": errors}
    _emit(args, data, json.dumps(data, ensure_ascii=False, indent=2))
    return 0 if data["ready"] else 3


def cmd_status(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = pack_mod.summary(project)
    data["api_budget"] = BudgetLedger(project, None).summary()
    data["progress"] = workflow.progress(project)
    _emit(args, data, json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    out = args.out.expanduser().resolve() if args.out else None
    result = editorial.resume(_find_project(args.project), args.paragraphs, out)
    _emit(args, result, json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_notes(args: argparse.Namespace) -> int:
    data = editorial.add_notes(_find_project(args.project), read_json(args.file.expanduser()))
    _emit(args, data, f"saved {data['saved']} context notes")
    return 0


def cmd_review_list(args: argparse.Namespace) -> int:
    findings = editorial.queue(_find_project(args.project))
    rows = [item for item in findings if (args.all or item["status"] == "pending")
            and (not args.priority or item["priority"] == args.priority)
            and (not args.chapter or item["paragraph"].startswith(args.chapter + ":"))]
    _emit(args, rows, "\n".join(
        f"{item['id']} {item['paragraph']} {item['kind']} {item['status']} — {item['note']}" for item in rows))
    return 0


def cmd_review_add(args: argparse.Namespace) -> int:
    data = editorial.flag(_find_project(args.project), args.paragraph, args.kind, args.note,
                          source_excerpt=args.source_excerpt, confirmed=args.confirmed)
    _emit(args, data, "flagged paragraph " + data["paragraph"] + " for review")
    return 0


def cmd_review_resolve(args: argparse.Namespace) -> int:
    data = editorial.resolve(_find_project(args.project), args.id, args.note)
    _emit(args, data, "resolved " + data["id"])
    return 0


def cmd_align(args: argparse.Namespace) -> int:
    if args.inspect_contents:
        from .chaptering import contents
        data = contents(args.inspect_contents)
        _emit(args, data, json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    project = _find_project(args.project)
    report = capabilities_mod.detect(api_key=args.api_key)
    if args.capabilities:
        _emit(args, report, json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    backend = args.backend
    if backend == "auto":
        saved = capabilities_mod.selected_backend(project)
        backend = saved if saved in capabilities_mod.available_backends(report) else capabilities_mod.preferred_backend(report)
    item = report["backends"].get(backend, {})
    if not item.get("available"):
        raise ValueError("alignment backend %s is unavailable: %s" % (backend, item.get("reason", "unknown")))
    if not item.get("implemented"):
        raise ValueError(
            "alignment backend %s is not implemented in this build; available and implemented: %s" % (
                backend, ", ".join(capabilities_mod.available_backends(report)) or "none"))
    if not args.source and not args.target:
        capabilities_mod.save_selection(project, backend)
        _emit(args, {"backend": backend, "report": report}, "alignment backend: %s" % backend)
        return 0
    if not args.source or not args.target:
        raise ValueError("--source and --target must be provided together")
    if args.review_limit < 0:
        raise ValueError("--review-limit must be non-negative")
    provider = _provider(args, project, require_budget=True) if backend == "llm" and args.confirm_same_work else None

    source = load_scoped_document(args.source, args.source_volume)
    target = load_scoped_document(args.target, args.target_volume)
    chapter_map = read_json(args.chapter_map) if args.chapter_map else None
    if args.chapter_map and chapter_map is None:
        raise ValueError("chapter-map file is missing or contains null")
    embedder = None
    if backend == "embedding":
        from . import embedding as embedding_mod
        embedder = embedding_mod.load_embedder()
    result = align_pair(source, target, same_work=args.confirm_same_work, chapter_map=chapter_map,
                        embedder=embedder, provider=provider)
    if args.save:
        capabilities_mod.save_selection(project, backend)
    summary = {
        "chapters_source": len(source.chapters),
        "chapters_target": len(target.chapters),
        "chapter_pairs": len(result["chapter_pairs"]),
        "paragraph_pairs": len(result["paragraph_pairs"]),
        "high": sum(1 for pair in result["paragraph_pairs"] if pair["confidence"] == "high"),
        "medium": sum(1 for pair in result["paragraph_pairs"] if pair["confidence"] == "medium"),
        "low": sum(1 for pair in result["paragraph_pairs"] if pair["confidence"] == "low"),
        "unmatched_source_chapters": result["unmatched_source_chapters"],
        "unmatched_target_chapters": result.get("unmatched_target_chapters", []),
        "unmatched_paragraph_ranges": len(result.get("unmatched_paragraph_ranges", [])),
        "identity": result["identity"],
        "input_diagnostics": result["input_diagnostics"],
    }
    write_json(project / "work" / "alignment-preview.json", result)
    from .alignment_review import write_review
    summary["review"] = write_review(project, source, target, result, args.review_limit)
    preview = result["paragraph_pairs"][: max(1, args.limit)]
    if args.json:
        _emit(args, {"summary": summary, "preview": preview}, "")
    else:
        lines = [
            "chapters: %d -> %d, chapter pairs=%d" % (summary["chapters_source"], summary["chapters_target"], summary["chapter_pairs"]),
            "paragraph pairs: %d (high=%d, medium=%d, low=%d)" % (
                summary["paragraph_pairs"], summary["high"], summary["medium"], summary["low"]),
            "unmatched chapters (source and target): %s / %s" % (
                summary["unmatched_source_chapters"], summary["unmatched_target_chapters"]),
            "unmatched paragraph ranges: %d" % summary["unmatched_paragraph_ranges"],
            "review: %d items -> work/alignment-review.md" % summary["review"]["count"],
            "parallel evidence eligible: %s" % summary["identity"]["eligible_for_evidence"],
            "",
        ]
        for pair in preview:
            lines.append("[%s] %.3f | %s => %s" % (
                pair["confidence"], pair["score"], pair["source"][:80], pair["target"][:60]))
        _emit(args, summary, "\n".join(lines))
    return 0


def cmd_estimate(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = estimate_mod.estimate(
        project,
        price_in=args.price_input,
        price_out=args.price_output,
        output_ratio=args.output_ratio,
        retry_factor=args.retry_factor,
        currency=args.currency,
    )
    estimate_mod.save_estimate(project, data)
    _emit(args, data, json.dumps(data, ensure_ascii=False, indent=2, default=str))
    return 0


def _pair_specs(args: argparse.Namespace) -> list[dict[str, Any]]:
    specs = [{"source": source, "target": target, "same_work": args.confirm_same_work}
             for source, target in args.reference_pair]
    allowed = {"source", "target", "same_work", "source_volume", "target_volume", "chapter_map"}
    for path in args.reference_pair_spec:
        data = read_json(path)
        entries = data if isinstance(data, list) else [data]
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) - allowed:
                raise ValueError("reference-pair spec must contain supported pair fields")
            entry = dict(entry)
            for side in ("source", "target", "source_volume", "target_volume"):
                value = entry.get(side, "")
                if not isinstance(value, str) or (side in {"source", "target"} and not value):
                    raise ValueError("invalid reference-pair spec field " + side)
                if side in {"source", "target"} and (candidate := path.parent / value).is_file():
                    entry[side] = str(candidate.resolve())
            if type(entry.get("same_work", False)) is not bool:
                raise ValueError("reference-pair spec same_work must be true or false")
            specs.append(entry)
    return specs


def cmd_glossary_extract(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    if args.web:
        print("note: no search is performed; use bt names evidence --allow-web to record agent-verified web findings", file=sys.stderr)
    pairs = _pair_specs(args)
    require_budget = any(pair.get("same_work") for pair in pairs) and capabilities_mod.selected_backend(project) == "llm"
    provider = _provider(args, project, require_budget=require_budget)
    data = glossary_mod.extract(
        project, provider,
        references=args.reference,
        reference_books=args.reference_book,
        reference_pairs=pairs,
        user_glossary=args.glossary,
    )
    _emit(args, data, "glossary: %d terms, %d conflicts -> %s" % (data["rows"], data["conflicts"], project / "glossary.csv"))
    return 0


def cmd_glossary_review(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    rows = glossary_mod.review(project, limit=args.limit, mode=args.mode)
    _emit(args, rows, "review: %d items (mode=%s) -> %s" % (len(rows), args.mode, project / "review.csv"))
    return 0


def cmd_glossary_apply(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = glossary_mod.apply(project, accept_all=args.yes, policy=args.policy)
    _emit(args, data, "glossary frozen at v%d (policy=%s, %d rows changed)" % (
        data["version"], args.policy, data["changed"]))
    return 0


def cmd_glossary_reuse(args: argparse.Namespace) -> int:
    data = deliver.reuse(_find_project(args.project), args.file.expanduser())
    _emit(args, data, f"reused {data['terms']} terms and {data['entities']} named entities")
    return 0


def cmd_glossary_deprecate(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = glossary_mod.deprecate(project, args.id, superseded_by=args.superseded_by, reason=args.reason)
    _emit(args, data, "deprecated %s (superseded_by=%s)" % (args.id, args.superseded_by or "-"))
    return 0


def cmd_glossary_entities(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    pairs = entities_mod.find_pairs(project, threshold=args.threshold, limit=args.limit)
    collisions = entities_mod.collisions(project)
    paths = entities_mod.write_reports(project, pairs, collisions)
    _emit(args, {"pairs": pairs, "collisions": collisions, "paths": paths}, "entity report: %d pairs, %d collisions -> %s" % (
        len(pairs), len(collisions), paths["entity_md"]))
    return 0


def cmd_glossary_collisions(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    collisions = entities_mod.collisions(project)
    paths = entities_mod.write_reports(project, [], collisions)
    _emit(args, {"collisions": collisions, "paths": paths}, "collisions: %d -> %s" % (
        len(collisions), paths["entity_md"]))
    return 0


def cmd_glossary_example(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    provider = _provider(args, project)
    text = glossary_mod.example(project, provider, args.id, candidate_index=args.candidate)
    _emit(args, {"id": args.id, "candidate": args.candidate, "example": text}, text)
    return 0


def cmd_names_import(args: argparse.Namespace) -> int:
    data = names_mod.install(_find_project(args.project), args.file.expanduser())
    _emit(args, data, f"imported {len(data['entities'])} name entities")
    return 0


def cmd_names_show(args: argparse.Namespace) -> int:
    data = names_mod.config(_find_project(args.project))
    if args.source:
        data = dict(data, entities=[entity for entity in data["entities"]
                    if any(form["source"].casefold() == args.source.casefold() for form in entity["forms"])])
    _emit(args, data, json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def cmd_names_find(args: argparse.Namespace) -> int:
    result = term_evidence.find(_find_project(args.project), args.source, args.also, args.reference, args.limit)
    _emit(args, result, json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_names_evidence(args: argparse.Namespace) -> int:
    result = term_evidence.record(_find_project(args.project), read_json(args.file.expanduser()), allow_web=args.allow_web)
    _emit(args, result, f"recorded {result['new']} observations ({result['duplicates']} duplicates)")
    return 0


def cmd_names_shortlist(args: argparse.Namespace) -> int:
    result = term_evidence.shortlist(_find_project(args.project), read_json(args.file.expanduser()),
                                     empty_reason=args.empty_reason)
    _emit(args, result, f"shortlisted {len(result['shortlist'])} terms for review")
    return 0


def cmd_names_review(args: argparse.Namespace) -> int:
    result = term_evidence.review(_find_project(args.project), args.source)
    _emit(args, result, json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_names_decide(args: argparse.Namespace) -> int:
    first_mention = read_json(args.first_mention.expanduser()) if args.first_mention is not None else None
    if args.first_mention is not None and not isinstance(first_mention, dict):
        raise ValueError("first-mention rules must be a JSON object of roles and label lists")
    result = term_evidence.decide(_find_project(args.project), args.source, args.target, args.note, args.evidence_id,
                                  first_mention=first_mention)
    _emit(args, result, f"confirmed {result['source']} → {result['target']}")
    return 0


def cmd_translate(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    if sample_mod.pending(project):
        raise ValueError("approve the current sample before starting book translation; use bt sample translate for a trial")
    provider = _provider(args, project)
    data = translate_mod.translate_book(project, provider, sample=args.sample, force=args.force)
    _emit(args, data, "translated %d chapters (%d warnings), usage=%s" % (
        data["chapters"], data["warnings"], json.dumps(data["usage"], ensure_ascii=False)))
    return 0


def cmd_qa(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = qa_mod.run_qa(project, allow_untranslated=args.allow_untranslated, allow_missing=args.allow_missing)
    _emit(args, data, "QA %s: %d hard, %d warnings, %d semantic risks, %d review samples -> %s" % (
        "passed" if data["ok"] else "failed", len(data["hard"]), len(data["warnings"]),
        len(data["semantic_risks"]), len(data["semantic_samples"]), project / "qa-report.md"))
    return 0 if data["ok"] else 3


def cmd_draft_export(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    result = export_draft(project, args.out.expanduser(), args.chapter)
    _emit(args, result, "exported %d draft rows" % result["paragraphs"])
    return 0


def cmd_draft_import(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    result = import_draft(project, args.file.expanduser(), allowed=sample_mod.allowed_drafts(project))
    _emit(args, result, "imported {received} rows ({changed} changed), {remaining} remaining; "
          "{chapters} complete chapters, {reused_blocks} reused blocks".format(**result))
    return 0


def cmd_draft_apply(args: argparse.Namespace) -> int:
    result = apply_drafts(_find_project(args.project))
    _emit(args, result, "{chapters} complete chapters, {reused_blocks} reused blocks, {remaining} paragraphs remaining".format(**result))
    return 0


def cmd_sample_prepare(args: argparse.Namespace) -> int:
    result = sample_mod.prepare(_find_project(args.project), args.chapter, args.start, args.paragraphs)
    _emit(args, result, f"prepared {len(result['rows'])} sample paragraphs -> {result['draft']}")
    return 0


def cmd_sample_generate(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    result = sample_mod.generate(project, _provider(args, project))
    _emit(args, result, f"translated {result['paragraphs']} sample paragraphs")
    return 0


def cmd_sample_idioms(args: argparse.Namespace) -> int:
    data = sample_mod.annotate_idioms(_find_project(args.project), read_json(args.file.expanduser()))
    _emit(args, data, f"recorded {data['idioms']} trial idiom examples")
    return 0


def cmd_sample_choices(args: argparse.Namespace) -> int:
    result = sample_mod.set_choices(_find_project(args.project), read_json(args.file.expanduser()))
    _emit(args, result, f"recorded {len(result['sentences'])} sentence review cases")
    return 0


def cmd_sample_choose(args: argparse.Namespace) -> int:
    result = sample_mod.choose(_find_project(args.project), args.id, args.text, args.scope)
    _emit(args, result, "recorded sentence choice for " + args.id)
    return 0


def cmd_sample_build(args: argparse.Namespace) -> int:
    result = sample_mod.build(_find_project(args.project))
    _emit(args, result, "built sample and sample glossary -> " + result["path"])
    return 0


def cmd_sample_approve(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    result = sample_mod.approve(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    if manifest.get("workflow", {}).get("guided"):
        next_step = editorial.resume(project, 8, None)
        result.update(next_action=next_step["next_action"], wait_reason=next_step["wait_reason"])
    _emit(args, result, "sample approved" + (f' · next: {result["next_action"]}' if "next_action" in result else ""))
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    if not args.preview and sample_mod.pending(project):
        raise qa_mod.QualityError("approve the current sample before formal export")
    bilingual = args.bilingual
    if bilingual is None:
        manifest = read_json(project / "manifest.json", {}) or {}
        choice = manifest.get("book", {}).get("output_edition")
        bilingual = "both" if choice == "both" else choice == "bilingual"
    if args.out and (args.out_dir or bilingual == "both"):
        raise ValueError("use --out-dir for both editions and choose only one output option")
    requested = []
    for dual in ([False, True] if bilingual == "both" else [bilingual]):
        default = _default_output(project, preview=args.preview, bilingual=dual)
        path = Path(args.out).expanduser() if args.out else (
            args.out_dir.expanduser() / default.name if args.out_dir else default
        )
        requested.append((path, dual))
    result = deliver.books(project, requested, preview=args.preview, epubcheck=args.epubcheck)
    if len(requested) == 1:
        result.update(result["editions"][0])
    _emit(args, result, ("built preview " if args.preview else "built ") +
          ", ".join(edition["path"] for edition in result["editions"]))
    return 0


def cmd_pack_summary(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = pack_mod.summary(project)
    _emit(args, data, json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def cmd_pack_save(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    out = Path(args.out).expanduser() if args.out else None
    path = pack_mod.save_pack(project, series=args.series, out=out, include_alignment=not args.no_alignment)
    _emit(args, {"path": str(path)}, "saved " + str(path))
    return 0


def cmd_pack_export(args: argparse.Namespace) -> int:
    path = pack_mod.export_pack(args.pack, args.out)
    _emit(args, {"path": str(path)}, "exported " + str(path))
    return 0


def cmd_pack_import(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = pack_mod.import_pack(project, args.pack, force=args.force)
    _emit(args, data, "imported %s: %d terms, %d conflicts (verified=%s)" % (
        data["pack_id"], data["terms"], data["conflicts"], data["verified"]))
    return 0


def cmd_pack_diff(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = pack_mod.diff_pack(project, args.pack)
    _emit(args, data, json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def cmd_pack_decline(args: argparse.Namespace) -> int:
    project = _find_project(args.project)
    data = pack_mod.decline_handoff(project, reason=args.reason)
    _emit(args, data, "recorded handoff: declined")
    return 0


def cmd_pack_publish(args: argparse.Namespace) -> int:
    path = pack_mod.publish_pack(args.pack, args.out, license_name=args.license)
    _emit(args, {"path": str(path)}, "published " + str(path))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        project_writers = {
            cmd_book_set, cmd_align, cmd_estimate, cmd_glossary_extract, cmd_glossary_review,
            cmd_glossary_apply, cmd_glossary_reuse, cmd_glossary_deprecate, cmd_glossary_entities, cmd_glossary_collisions,
            cmd_reference_add, cmd_reference_set, cmd_reference_remove, cmd_reference_migrate,
            cmd_series_init, cmd_translate, cmd_names_import, cmd_draft_export, cmd_draft_import, cmd_draft_apply, cmd_qa, cmd_build,
            cmd_sample_prepare, cmd_sample_generate, cmd_sample_build, cmd_sample_approve, cmd_sample_idioms,
            cmd_sample_choices, cmd_sample_choose,
            cmd_resume, cmd_notes, cmd_review_list, cmd_review_add, cmd_review_resolve,
            cmd_names_evidence, cmd_names_shortlist, cmd_names_decide,
            cmd_pack_save, cmd_pack_import, cmd_pack_decline,
        }
        if args.func == cmd_init:
            # Use the same conventional default as cmd_init, even before a
            # manifest exists. Check the input first to avoid empty projects.
            file = Path(args.file).expanduser()
            if file.is_file():
                project = Path(args.project).expanduser() if args.project else Path(slugify(file.stem))
                with project_write_lock(project):
                    return int(args.func(args))
        elif args.func == cmd_start:
            project = Path(args.project).expanduser().resolve() if args.project else Path(slugify(args.file.stem)).resolve()
            with project_write_lock(project):
                return int(args.func(args))
        elif args.func in project_writers and not (getattr(args, "capabilities", False) or getattr(args, "inspect_contents", False)):
            project = _find_project(args.project)
            with project_write_lock(project):
                # Snapshot applicable conventions before a mutation. Later
                # review can reconstruct changed paragraphs from this baseline.
                if args.func in {cmd_glossary_extract, cmd_glossary_apply, cmd_glossary_reuse,
                                  cmd_glossary_deprecate, cmd_names_import, cmd_pack_import}:
                    editorial.checkpoint(project)
                return int(args.func(args))
        return int(args.func(args))
    except BudgetExceeded as exc:
        print("budget exceeded: " + str(exc), file=sys.stderr)
        return 4
    except qa_mod.QualityError as exc:
        print("QA failed: " + str(exc), file=sys.stderr)
        return 3
    except ProviderError as exc:
        print("provider error: " + str(exc), file=sys.stderr)
        return 2
    except (ValueError, RuntimeError, OSError) as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
