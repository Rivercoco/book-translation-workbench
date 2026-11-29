# Terminology research and trial review

## Body rendering and first-mention labels

For each entity, each registered source form keeps its own body `target`.
Preserve an abbreviation if the target readers recognize it. Add a category
word when it makes a familiar abbreviation clearer. Use an established
Chinese short form when it identifies the entity. Use the full translated
name when a clipped source name could point to the wrong thing.

An optional `first_mention` object maps the source role at first occurrence
(`full`, `short`, or `alias`) to a list of up to four labels. The tokens
`$source_short`, `$source_full`, and `$target_full` expand to registered forms.
Literal labels are also accepted for verified wording. Missing values and
duplicate labels are skipped, including the body rendering itself. A missing
role inherits the project setting. An empty list omits the note for that role.
An explicit role overrides even a project that inherits `off`. Old files
without this field retain their previous formatting.

```json
{
  "id": "oni",
  "locked": true,
  "first_mention": {
    "short": ["$source_full", "$target_full"],
    "full": ["$source_short", "$source_full"]
  },
  "forms": [
    {
      "role": "full",
      "source": "Office of Naval Intelligence",
      "target": "海军情报局",
      "provenance": {"kind": "user", "reference": "项目术语约定"}
    },
    {
      "role": "short",
      "source": "ONI",
      "target": "ONI",
      "provenance": {"kind": "user", "reference": "项目术语约定"}
    }
  ]
}
```

This entity can produce either `ONI（Office of Naval Intelligence，海军情报局）`
or `海军情报局（ONI，Office of Naval Intelligence）` at first mention.
For a clipped name such as `Edge`, set the short form's body rendering to
`末日之锋号` if that is the chosen wording, and set its first-mention labels
to `["$source_short", "$source_full"]`. For an abbreviation without a verified
spellout, a literal label can supply the accepted Chinese full name alone.
Check ambiguous occurrences against nearby text. The CLI expects each
registered source spelling to identify one entity in the project.

## Look up wording in supplied material

```bash
bt names find MAC --also 'Mac火炮' --also '磁力加速炮' --json
```

The lookup includes original paragraphs and references attached with
`bt start --reference`. Pass repeatable `--reference FILE` to select other
local references explicitly. The CLI scans EPUB, HTML, TXT, Markdown and
CSV, and reports source paragraph IDs or reference locators. `--limit`
caps the returned matches per document. Registered aliases and targets
are included as search terms. A hit shows actual wording for inspection.
Check the referent, edition, and context before assigning a translation
pair. Use the existing [alignment workflow](alignment.md) for parallel
editions when a candidate is still unknown or a match is ambiguous.

Use `bt names evidence EVIDENCE.json` to record local observations. Each
item has `source`, `target`, `kind` (`reference`), `reference` (path), and
`locator` from the lookup. Include optional `context` and `edition` if known.
The CLI checks the target appears at that locator. It keeps distinct
candidate renderings, deduplicates copies of the same document, and reports
changes to registered files. This verifies that the wording occurs.
The translator verifies that the wording refers to the intended entity.

When the reader requests online verification, the agent can look up the
term with a browser or search tool. Prefer relevant publisher, licensor,
or series material and preserve differing community usage with its actual
provenance. Use `bt names evidence EVIDENCE.json --allow-web` to record the
results. A web entry uses `kind: "web"` and includes the public URL as
`reference`, the page `title`, a `locator`, and a short `observed` quote.
The agent verifies the page and relevance. This command validates and
stores the record locally. The legacy `glossary extract --web` flag performs
no search.

## Decide a small number of important cases in the trial

Register the relevant entity through `bt names import`. Use
`bt names shortlist FILE.json` with an array of up to eight objects with
`source`, `reason`, optional `suggested`, and optional original paragraph
ID in `paragraph`. When the paragraph is omitted, the first matching source
paragraph supplies the example. `bt names review --source TERM --json`
shows candidate evidence IDs, while `bt sample build` displays the shortlist
with the trial and its sample glossary.

Follow [reader questions](user-interaction.md#terminology-and-style) when
presenting alternatives. After the reader decides, run `bt names decide TERM TARGET --note REASON`.
If a particular observation supplies the chosen rendering, add
`--evidence-id ID`. The command preserves other observations and records
the decision in the project's named terms. It also records the old spelling
for existing [paragraph review](editorial.md) when a rendering changes.
Refresh the affected sample text, rebuild the trial, and approve it after
confirmation. In review mode, all explicitly shortlisted terms must have
a decision before approval. Projects without a shortlist keep the existing
review flow. Raw research records are project-local.
