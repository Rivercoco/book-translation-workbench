# Edition drift and deprecation

Edition support handles the case where the same volume has multiple editions and a later edition changes a name.

## Metadata

~~~bash
bt init book1.epub --project ./book1 --edition 2024
bt book set --project ./book1 --edition 2024
~~~

Register references with their edition:

~~~bash
bt reference add --path ./book1-2020.epub --kind official_volume --edition 2020 --authority 0.9
bt reference add --path ./book1-2024.epub --kind official_volume --edition 2024 --authority 0.9
~~~

## Edition bonus

| condition | multiplier |
|---|---|
| no current edition | 1.0 |
| reference edition equals current edition | 1.1 |
| reference has no edition | 0.9 |
| reference edition differs | 0.8 |

The aggregated score becomes:

~~~text
score = authority * volume_bonus * edition_bonus * log1p(count)
~~~

candidate_details records edition and edition_bonus per candidate.

## Deprecation

When a term is superseded by a later edition, mark it:

~~~bash
bt glossary deprecate --project ./book1 --id t0001 --superseded-by t0002 --reason "renamed in 2024 edition"
~~~

- status becomes deprecated;
- superseded_by stores the replacement term id;
- review skips deprecated terms;
- glossary_lines and subset_for_text skip deprecated terms, so translation does not use them;
- stats counts deprecated terms;
- the term is preserved in the glossary and pack for history.

Deprecation is manual. The tool does not automatically decide that one edition is newer or more authoritative.

## Re-extraction

Deprecated status and superseded_by are preserved across glossary extract when the base row is deprecated. Existing observations are re-aggregated with neutral volume/edition bonuses; the current run applies the current context.

## Limits

- Edition ordering is by exact label match, not semantic version or year comparison. Use consistent labels such as 2020 and 2024.
- No automatic deprecation. The user must confirm which term supersedes which.
- Omnibus internal volume splitting is still not automatic. Register its coverage as a range or split it into files.
- Deprecated terms are not deleted; packs keep them for audit.
