# Glossary schema

File: glossary.csv (UTF-8 with BOM, comma separated).

## Columns

| Column | Meaning | Example |
|---|---|---|
| id | stable term id | t0001 |
| source | source-language term | Kaladin Stormblessed |
| target | Chinese rendering | 卡拉丁·风暴庇佑 |
| type | person, place, org, work, invented, title, other | person |
| gender | optional, for pronouns | male |
| aliases | comma/semicolon/pipe separated | Kaladin, Stormblessed |
| entity_id | entity identity; set the same value for aliases of one character | e0002 |
| confidence | numeric 0..1 | 0.9 |
| confidence_band | high / medium / low / unknown | high |
| confidence_basis | model / reference / reference_book / user / import / derived | user |
| evidence | short quote or chapter:paragraph | ch01:p0002 |
| evidence_count | number of independent supporting observations | 2 |
| locked | true means imports cannot overwrite | true |
| status | candidate / accepted_default / approved / conflict / rejected | approved |
| decision_source | model / reference / reference_book / user / import / default | user |
| first_chapter | optional | ch01 |
| reviewed_at | last human confirmation time (ISO) | 2026-11-21T... |
| notes | free text | reviewed ... |
| candidates | pipe-separated alternative targets | 卡拉丁|卡兰丁 |
| candidate_origins | pipe-separated origin labels, parallel to candidates | model|reference |
| candidate_details | JSON array with target, count, score, sources, methods, confidence and located observations | see below |

candidate_details example:

Since 1.1.0, each candidate retains its individual observations. The CLI identifies an observation by document SHA-256, evidence location and normalized term pair. Duplicate rows, repeated extraction and byte-identical file copies give the same observation one vote. A bilingual candidate must provide a paragraph-pair index and both terms must occur in that pair. Earlier aggregate-only records are retained as one legacy observation until their references are processed again.

~~~json
[
  {
    "target": "卡拉丁",
    "count": 120,
    "score": 4.31,
    "sources": ["book:omnibus-zh", "model"],
    "methods": ["bilingual_pair", "model_extract"],
    "kinds": ["reference_book", "model"],
    "confidence": 0.9,
    "evidence": "..."
  }
]
~~~

## Confidence is not trust

- confidence_band is only a coarse grouping of the numeric value: high >= 0.8, medium >= 0.5, low > 0, else unknown.
- Trust is expressed by status + decision_source + evidence_count + evidence together.
- A model-reported 0.95 with no evidence is not more trustworthy than a user-confirmed 0.7 with two references.

## Multi-source aggregation

References are collected as observations, then aggregated:

- score(target) = sum(authority x log(1 + count)) over observations;
- authority: user 1.0, reference CSV 0.6, reference book 0.5, import 0.5, model 0.3;
- the highest score becomes the default target;
- if the second score is at least 70% of the first, status becomes conflict;
- all variants stay in candidate_details; nothing is silently discarded;
- user-locked targets win and set locked=true.

This replaces the earlier "last reference wins" behavior.

## Status and decision source

| status | decision_source | locked | meaning |
|---|---|---|---|
| candidate | model/reference/reference_book/import | false | proposed, not yet decided |
| accepted_default | default | false | user chose to accept without per-item review |
| approved | user | true | user confirmed per item |
| conflict | model/reference/reference_book/import | varies | source disagrees with current target |
| rejected | user | false | user dismissed the term |

## Review queue

review.csv columns:

~~~text
id, source, type, entity_id, confidence, confidence_band,
source_context_1, source_context_2,
candidate_1, candidate_1_origin, candidate_1_confidence,
candidate_2, candidate_2_origin, candidate_2_confidence,
candidates_json, evidence, decision, note
~~~

- source_context_1 / source_context_2 are two distinct sentences from the current book containing the term.
- candidates_json contains all candidates with count/source/score; use it when there are more than two.
- decision: 1 = candidate_1, 2 = candidate_2, any other text = that text, blank = skip.

Review policy (chosen by the user, recorded in manifest.json review_policy):

| mode | queued | note |
|---|---|---|
| conflicts | conflict + low-confidence + new candidates | recommended |
| all | every term not already user-approved and locked | paginate, do not dump a 300-row table |
| accept | none | terms become accepted_default, not locked |

## Entity and collision reports

~~~bash
bt glossary entities --project ./book1
bt glossary collisions --project ./book1
~~~

- entity-report.md lists similar-name pairs with spelling similarity, same-sentence co-occurrence, current targets, and a recommendation.
- same-sentence co-occurrence is strong evidence that two names are distinct;
- default is keep separate; merging requires positive evidence or user confirmation;
- collision-report lists every target shared by different sources/entities; at least one must be differentiated.
