# Troubleshooting

## "glossary is not frozen"

Run glossary apply after review. Translation refuses to start before the glossary is frozen.

## "unsupported format"

Supported: .epub, .txt, .md, .html/.htm/.xhtml. PDF and scanned images are not supported in Phase 1.

## "no paragraphs found" for a TXT/MD

The file decoded to empty or has no blank-line-separated paragraphs. Check the encoding (UTF-8 / GB18030 / Big5 are auto-detected) and that paragraphs are separated by blank lines.

## "no translatable XHTML content found" (EPUB)

The EPUB spine has no XHTML items, or the text is inside images/scripts. Check the EPUB in a reader first.

## "placeholder mismatch"

The model dropped, duplicated or incorrectly nested an inline tag such as &lt;x1&gt;. Translation retries the failed portion and stops if a single paragraph remains invalid. Fix the model output and resume with the existing checkpoints.

## "locked term ... missing"

The translation does not contain the approved target for a term whose source appears in the paragraph. Fix the glossary or re-translate that chapter with --force.

## "budget exceeded"

Run `bt status --json` and read `api_budget`. A request can be blocked because the persisted cap is too small, rates are unavailable, or prior usage is unknown. Supply valid rate ceilings or a revised cap as appropriate. A resumed translation reuses validated blocks.

## "formal export blocked by QA"

Check `qa-report.md`, then repair or retranslate the affected blocks. Run `build --preview` to inspect a labeled sample or mock run.

## "model did not return valid JSON"

The provider returned prose or a code fence. The client retries and extracts the first JSON array. If it persists, lower temperature, use a stronger model, or reduce chunk size.

## Translation looks like English with a few Chinese names

You are probably using --provider mock. Mock output is pseudo-Chinese for testing. Switch to openai/deepseek with a key.

## Review list is too long

Use --mode conflicts (the default) or lower --limit. A queue with hundreds of rows means extraction is too noisy; fix extraction, not the user's patience.

## estimate reports null cost

Pass both `--price-input` and `--price-output` to the estimate command for currency amounts. Without both flags, the estimator reports token figures.

## "reference book ... source_language_only"

The reference book has no Chinese target text (CJK ratio <= 0.1). It cannot provide Chinese terms; use a translated or bilingual edition, or a glossary CSV.

## "inferred_source_not_found_in_current_book"

The Chinese-only reference produced a candidate source term that does not appear verbatim in the current source book. It is recorded in work/quarantine.jsonl and not used. Check the term or provide a glossary CSV.

## Review list shows more than two candidates

review.csv keeps candidate_1 and candidate_2 for quick decisions, and candidates_json for the full list. Fill decision with the exact target text for the third or later candidate.

## Similar names look like the same person

Run bt glossary entities. Same-sentence co-occurrence means they are distinct. If they never co-occur, the report may suggest possible_alias; keep them separate unless you have positive evidence, or set the same entity_id deliberately.

## Two different characters share a Chinese name

Run bt glossary collisions. Change at least one target (different characters, add a surname/title, or keep the source form). Do not rely on a warning alone; readers will confuse them.
