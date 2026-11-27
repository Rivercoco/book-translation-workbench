# Scope and align bilingual references

Start by checking that the selected ranges are versions of the same work. A structural preview can be run without this confirmation. Parallel term extraction and remote alignment require an explicit confirmation.

~~~bash
bt align --inspect-contents combined-zh.epub --json
bt align --project ./book --source volume-en.epub --target combined-zh.epub --target-volume 'Work A' --json
~~~

The contents command gives stable per-file TOC IDs, titles and fragments. The volume selector accepts an unambiguous label, TOC ID or member and fragment. A hierarchical entry selects its subtree. A flat TOC requires `START..STOP`, with STOP excluded. For example, `--target-volume 'n8..n42'` selects the portion beginning at n8 and ending immediately before n42. The source can use a separate scope via `--source-volume`. A boundary can fall inside an XHTML member, and a standalone chapter heading can split a single XHTML member into logical chapters. Identified contents, copyright and cover pages are listed separately so their chapter labels do not seed alignment anchors.

## Confirm or correct chapters

Use the 1-based indices in `chapter_index` after scoping. Save optional user-confirmed groups in a JSON array and pass it via `--chapter-map`.

~~~json
[
  {"source": [10, 11], "target": [9]},
  {"source": [12], "target": [10, 11]}
]
~~~

Each group must be consecutive, in order and non-overlapping on both sides. Chapters between anchors use automatic structural alignment. Reorderings are reported for review and can be verified in separately scoped windows.

## Use the same decisions for evidence extraction

For two standalone files that you have verified as the same work:

~~~bash
bt glossary extract --project ./book --provider openai --reference-pair volume-en.epub volume-zh.epub --confirm-same-work
~~~

For a scoped reference, put the selections and confirmation in a JSON file. The paths can be relative to the spec file. Use one object or an array of objects.

~~~json
{
  "source": "volume-en.epub",
  "target": "combined-zh.epub",
  "target_volume": "n8..n42",
  "same_work": true,
  "chapter_map": [{"source": [10, 11], "target": [9]}]
}
~~~

~~~bash
bt glossary extract --project ./book --provider openai --reference-pair-spec pair.json
~~~

The separate `--reference-book` route supports related works and glossary discovery where a paired reference is unavailable.

## Read an alignment result

`work/alignment-preview.json` contains the selected chapter index, identity decision, source diagnostics, chapter groups and individual paragraph spans. Spans have explicit zero-based source and target locations, plus EPUB physical locators when available. Unmatched ranges use zero-based half-open intervals and cover each side separately. `work/quarantine.jsonl` records untrusted inputs, missed ranges and low-confidence evidence on extraction.

`bt align` also writes `work/alignment-review.md` and `work/alignment-review.json`.
Review the reordered and unmatched ranges first, followed by low and medium
confidence proposals. The review uses inclusive, one-based paragraph spans
and identifies the physical EPUB member whenever possible. A related chapter
is search context for an unmatched range. The Markdown shows excerpts for the
first 50 items by default. Set `--review-limit N` to change that count. The JSON
retains every item's positions. The evidence workflow still requires the
existing same-work and confidence checks.

The default structural backend uses chapter and paragraph anchors and a banded dynamic program with gaps. It supports contiguous one-to-one, one-to-many, many-to-one, and many-to-many groups of up to three paragraphs per side. Lexical-only results without distinctive shared evidence cannot be rated high. Structural medium and model-adjudicated suggestions use a lower evidence authority ceiling and should be reviewed before glossary lock. Alignment scores are heuristics. The CLI verifies that proposed terms appear in the claimed spans.

A local multilingual embedding model is optional. The `hash` test backend only supports offline software tests. The LLM backend needs explicit same-work confirmation and a persisted project budget, and only receives unresolved windows of at most 16 paragraphs per side. A partial, overlapping, crossed or out-of-range result cannot overwrite fixed pairs. Reordered anchors and very large unanchored regions get review notices. See [runtime capability options](capabilities.md).

## Verify offline

~~~bash
python -m unittest tests.test_alignment_120 -v
~~~

The historical synthetic benchmark in [alignment-eval.md](alignment-eval.md) describes the older one-to-one implementation. For current evaluation, include split and merged spans, omitted and reordered material, and cross-work negative controls. Measure exact-range precision and recall separately from unmatched coverage and false evidence admission.
