# Alignment evaluation

Fixture: tests/fixtures/alignment/cases.json.

Run:

~~~bash
python -m unittest tests.test_alignment_eval -v
~~~

## Cases

| case | supported | what it checks |
|---|---|---|
| missing_chapter | yes | chapter DP skips a missing chapter |
| digit_anchor | yes | paragraph DP uses digit anchors |
| hard_no_anchor | yes | same-length paragraphs without anchors |
| merged_paragraph | no | two source paragraphs merged into one target |
| split_paragraph | no | one source paragraph split into two targets |

## Results (v0.6.0, synthetic fixtures)

| metric | value |
|---|---|
| chapter precision / recall | 1.00 / 1.00 |
| paragraph micro precision | 0.857 |
| paragraph micro recall | 0.857 |
| high/medium paragraph precision | 0.857 |
| hard_no_anchor paragraph precision | 0.50 |
| merged/split | not supported; reported separately |

## Interpretation

- Chapter alignment is reliable on these fixtures because chapter numbers and titles are strong anchors.
- Paragraph alignment is reliable when there are numbers, punctuation, or clear length differences.
- Same-length paragraphs with no anchors are ambiguous; the lexical aligner can mis-pair them. The current fixture shows 1 of 2 pairs correct.
- Merged and split paragraphs need many-to-one / one-to-many alignment, which the current DP does not model. They are marked unsupported, not counted in the supported micro average.

## What this means

The 0.857 figure is a synthetic-fixture result, not a real-book estimate. It is high enough to keep the lexical path as a default for structured reference pairs, but not high enough to claim production accuracy.

Before enabling an embedding backend or LLM adjudication, measure on a real bilingual book with a hand-checked alignment sample. The decision options are:

1. keep lexical-only, stricter quarantine;
2. add an optional embedding backend for paragraph similarity;
3. call an LLM only for low/medium-confidence blocks.

Do not silently raise the confidence threshold to make numbers look better; that hides errors instead of reducing them.
