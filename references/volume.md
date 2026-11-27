# Volume scoping

Volume scoping makes a reference from the same volume outrank a reference from another volume, even when both have the same authority.

## Metadata

Set the current book's volume and series at init:

~~~bash
bt init book3.epub --project ./book3 --volume 3 --series stormlight
~~~

Or update an existing project:

~~~bash
bt book set --project ./book3 --volume 3 --series stormlight
~~~

Register references with their coverage:

~~~bash
bt reference add --path ./omnibus.epub --kind official_omnibus --series stormlight --volumes 1-4 --authority 0.9
bt reference add --path ./book1-en-zh.epub --kind official_volume --series stormlight --volumes 1 --authority 0.85
~~~

## Bonus rules

| condition | multiplier |
|---|---|
| no current volume | 1.0 |
| current volume is in the reference's volumes | 1.2 |
| reference has volumes, current volume is not in them | 0.7 |
| reference has no volumes, same series | 1.0 |
| reference has no volumes, different series | 0.8 |
| reference has no volumes, no series metadata | 0.9 |

The aggregated score becomes:

~~~text
score(target) = sum of [ authority * volume_bonus * log1p(count) ]
~~~

candidate_details records volume_bonus per candidate.

## Re-extraction

Existing observations are re-aggregated with a neutral volume bonus (1.0); the current run applies the current volume context. After changing the volume, re-run glossary extract to re-rank.

~~~bash
bt book set --project ./book3 --volume 2
bt glossary extract --project ./book3 --provider openai
~~~

## Limits

- Edition drift (same volume, different editions changing names) is not yet modeled. The edition field is stored but does not affect scoring.
- Omnibus internal volume splitting is not automatic; if a Chinese omnibus contains four volumes, register its coverage as 1-4 or split it into separate files.
- Volume scoping is a ranking signal, not a hard filter. A higher-authority source from another volume can still win if its score is much higher; the candidate details show why.
