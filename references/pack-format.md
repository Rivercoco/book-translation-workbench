# Pack format

The .btpack extension is a local convention, not a standard. A pack is a ZIP with a manifest and hashed files.

## Layout

~~~text
<pack>.btpack
  manifest.json
  glossary.csv
  entities.json
  alignment/ch01.jsonl      optional, private
  materials/sources.json
  materials/decisions.jsonl
  materials/qa-report.md
  materials/cost.json
  README.md
  LICENSE
~~~

## manifest.json

~~~json
{
  "schema": 1,
  "pack_id": "series-zh-hans-book1",
  "created_at": "2026-11-21T13:00:00+00:00",
  "series": {"id": "series", "title": "Series Name"},
  "volume": {
    "title": "Book One",
    "author": "Author",
    "source_lang": "en",
    "target_lang": "zh-Hans",
    "format": "epub",
    "source_sha256": "sha256:...",
    "chapter_count": 78,
    "paragraph_count": 1240
  },
  "glossary_version": 3,
  "glossary_stats": {
    "total": 312,
    "approved": 200,
    "accepted_default": 60,
    "conflict": 12,
    "candidate": 30,
    "rejected": 10,
    "locked": 200,
    "missing_target": 0,
    "band_high": 180,
    "band_medium": 90,
    "band_low": 30,
    "band_unknown": 12
  },
  "alignment": {"included": true, "paragraphs": 1240},
  "rights": {"glossary": "CC-BY-4.0", "alignment": "private", "source_text": "user-owned"},
  "tool": {"name": "book-translation-workbench", "version": "1.2.2"},
  "files": {"glossary.csv": "sha256:..."}
}
~~~

glossary_stats includes the confidence-band distribution so a downstream user can judge maturity at a glance.

glossary.csv also carries entity_id (set the same value for aliases of one character) and candidate_details (JSON array with every observed target, its sources, count, and score). The pack keeps all observations, not just the chosen target.

## Three versions, do not conflate

- schema: pack format compatibility; drives migration and import refusal.
- glossary_version: content revision; drives merge and rollback.
- tool.version: generator version; drives reproducibility.

## Hashes

Each entry in files is sha256 of the file bytes. manifest.json itself is not self-hashed; use a detached signature in Phase 2 if you need authenticity.

What hashes buy:
- detect truncation or corruption during transfer;
- dedupe identical packs;
- pick the right base for a three-way merge;
- fail closed before merging a damaged glossary.

What they do not buy:
- proof of authorship or non-tampering. A malicious repackager can recompute them. Only a signature or a trusted registry solves that.

## Import behavior

1. verify schema and file hashes;
2. refuse on mismatch unless --force;
3. merge glossary as candidates with decision_source=import, locked=false, status=candidate;
4. record the import in work/imported-packs.json;
5. leave the project stage unchanged.

## Publish behavior

`pack publish` verifies the input glossary hash and creates a separate, importable archive. Its CSV contains `source`, `target`, and a category from a fixed list of term types. Deprecated and rejected terms are omitted. Entity records are derived from the public CSV. The generated manifest identifies the public glossary and hashes the public files. The private pack retains its original evidence, notes, metadata and alignment.

Review the source and target terms before sharing. These two values are copied from the selected glossary entries, so material entered directly into them will be public.
