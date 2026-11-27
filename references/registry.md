# Reference registry

The registry makes every reference source a first-class object with a stable ID, a kind, a coverage range, and an authority weight.

## Files

~~~text
<project>/registry/
  series.json
  references.json
~~~

series.json groups volumes. references.json stores the sources used for glossary evidence.

## Reference kinds and default authority

| kind | default authority | tier |
|---|---|---|
| official_omnibus | 0.90 | official |
| official_volume | 0.85 | official |
| reference_csv | 0.60 | reference |
| reference_book | 0.50 | community |
| fan_translation | 0.50 | community |
| guide | 0.40 | community |
| related | 0.40 | community |
| machine_translation | 0.30 | low |
| other | 0.40 | community |

Tier boundaries: official >= 0.85, reference >= 0.60, community >= 0.40, low < 0.40.

The defaults are starting points. Set a different value with:

~~~bash
bt reference add --path ./book.epub --kind fan_translation --authority 0.55
bt reference set ref-id --authority 0.65
~~~

authority_source records whether the value came from the user or a default; authority_updated_at records when it changed.

## Aggregation

~~~text
score(target) = sum of [ authority * log1p(count) ]
~~~

The highest score becomes the default target. All variants stay in candidate_details with their authority, tier, sources, count, and score.

## Conflict policy

- same tier, top2/top1 >= 0.70 -> conflict;
- different tier, higher tier leads -> no conflict;
- user-locked target -> always wins;
- all candidates are preserved; nothing is silently discarded.

## CLI

~~~bash
bt series init --title "Series" --author "Author" --id series-id
bt series list

bt reference add --path ./book.epub --kind fan_translation --series series-id --volumes 1-3 --edition 2024 --translator "..." --authority 0.5 --id ref-fan
bt reference list
bt reference set ref-fan --authority 0.6
bt reference remove ref-fan
bt reference migrate
~~~

- --reference and --reference-book accept a registered ID or a path.
- A path that is not registered is used with the default authority for its kind and is marked unregistered:<stem>.
- bt reference list reports exists and sha256_ok; a changed file is visible before it affects aggregation.

## Migration

If registry/references.json does not exist, the first registry operation reads manifest.references from v0.3, assigns IDs, fills default authorities, and writes the registry. bt reference migrate forces this explicitly.

## Integrity

sha256 is stored on registration. reference list recomputes it and reports sha256_ok=false if the file changed. A changed file is not silently trusted; re-register it or accept the change explicitly.

## Current limits

- volumes and edition are stored but do not yet affect scoring or scoping; volume bonuses are Phase 3.
- Authority is per source, not per source-per-volume; per-volume authority is Phase 3.
- Registry paths are absolute; portable relative paths in packs are Phase 3.
