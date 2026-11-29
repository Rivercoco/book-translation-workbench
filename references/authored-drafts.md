# Authored drafts and named entities

Use this route when the current agent or a human writes the translations.
The draft commands run locally and use the same source validation, paragraph
IDs, translation cache, QA and export as the provider-based workflow.

```bash
bt start book.epub --project ./book --target zh-Hans --output-edition both
bt glossary apply --project ./book
bt sample prepare --project ./book --chapter ch01
# Fill target in ./book/out/sample-draft.jsonl with your trial translation.
bt draft import ./book/out/sample-draft.jsonl --project ./book
bt sample build --project ./book
# Present the trial HTML together with the sample glossary CSV, then record approval.
bt sample approve --project ./book
bt resume --project ./book --out ./batch.jsonl --json
# Read the returned context and fill target in the exported batch.
bt draft import ./batch.jsonl --project ./book
# Repeat until the draft is complete, then inspect the paragraph queue.
bt qa --project ./book
bt review list --project ./book --json
# Resolve relevant findings after checking the source.
bt build --project ./book
```

Set `--output-edition` to `target-only`, `bilingual` or `both` according to
the reader's choice. Both editions come from the same translated paragraphs.
Use `--sample-policy auto` to author a trial and continue without approval or
`--sample-policy skip` to omit the trial, as requested by the reader.

A successful formal export adds a complete CSV and JSON glossary to the
output directory. Import the JSON into a same-target-language project with
`bt glossary reuse FILE`. Review its entries against the new source.
Project-specific first-occurrence IDs are omitted from the reusable glossary.

The JSON Lines file carries `id`, `source_hash`, `source` with inline
placeholders and an editable `target`. Fill `target` and preserve the ID,
hash and placeholder tree. A sparse file can contain only the edited rows.
An empty target skips that row. Invalid IDs, duplicate rows, stale source
hashes and invalid placeholders abort the batch before it is saved.

Imports merge by paragraph ID. Incomplete chapters retain their authored
rows and complete chapters enter the standard translation cache. Reimporting
one changed paragraph updates its block, while other blocks can be reused.
`bt draft apply` refreshes the stored drafts after a terminology change.
For projects that already contain translations from another provider, bring
forward the prior reviewed text by matching its source IDs and hashes.

For English TXT or Markdown, set `bt book set --source-lang en` to enable the
English-to-Chinese risk checks. The QA report gives paragraph IDs for
structural and terminology failures. `qa.json` also includes local source and
target passages for number, unit, date and polarity risks, along with
suggested speaker and action samples. Inspect these against the original.
For example, the same number can legitimately be absent after unit conversion.

## Name forms and sources

Prepare a JSON file and install it with `bt names import names.json`.
Use `bt names show --source "Frontier"` to trace an individual form.

```json
{
  "annotation": "short-first",
  "entities": [
    {
      "id": "frontier",
      "locked": true,
      "forms": [
        {
          "role": "full",
          "source": "Far Frontier",
          "target": "远疆号",
          "provenance": {
            "kind": "editorial",
            "reference": "本次试译",
            "locator": "ch01:p0002"
          }
        },
        {
          "role": "short",
          "source": "Frontier",
          "target": "疆号",
          "provenance": {
            "kind": "reference",
            "reference": "用户提供的参考译本",
            "locator": "第一章"
          }
        }
      ]
    }
  ]
}
```

Each entity has one full form, optionally one short form and any additional
alias forms. Each form carries its own target and evidence. Use
`reference`, `editorial`, `user` or `model` for the provenance kind and
include the locator for referenced evidence. When context permits several
renderings, leave the entity unlocked and review the passages manually.
Explicit forms take precedence over overlapping entries in older glossary
rows. The short form uses case-sensitive matching by default. Override
`case_sensitive` on a form when the source requires it.

Choose `short-first`, `full-first` or `off` as the inherited setting.
To override it for a particular name and first source form, use the
[`first_mention` rules](terminology-research.md#body-rendering-and-first-mention-labels).
When enabled, a label is
added to the first occurrence in source reading order. Set `first_id` to
override that occurrence when an exact spelling is ambiguous earlier in
the book. The importer verifies that the chosen paragraph contains a form.
The first target must contain the chosen translated term so its label can be
placed outside closed formatting tags. The QA check enforces that required
label and locked spellings. Change naming settings, then run `bt draft apply`
before rebuilding.

The private pack stores name-form provenance as a separate attachment.
Reuse it by reviewing project-specific locations and explicitly importing
the revised name file. Public glossary publication keeps the legacy
whitelisted glossary fields.
