# Resuming, sample decisions and paragraph review

## Resume from the project

Run `bt resume --project PROJECT --json` at entry and after each imported
batch. A full-book Agent project starts with `bt start ... --guided`. The
saved approval authorizes the same task to translate, review and deliver.
The batch boundary is a checkpoint. Keep working after a progress update.
A new session can read the project to continue without asking the reader
to restate the approved scope.

Follow `next_action`: prepare the glossary/trial, obtain the listed trial
approval, translate the batch, run fresh full QA, address priority findings,
build the saved editions or deliver the verified output paths. A nonempty
`wait_reason` identifies a saved reader decision that is genuinely needed.
If the host loses execution or an input, service or budget blocks progress,
keep the project and report the specific blocker and checkpoint. Continue
within existing permissions and saved choices when it becomes available.

Treat the manifest and the returned paragraph IDs as the handoff. When the translation route is authored,
add `--out BATCH.jsonl` to export only the next contiguous missing rows in
one chapter. Preserve the IDs, source digests and inline placeholders when
filling target. The optional context has a 900-token estimate. The source
batch targets 2,200 estimated tokens, with a single long paragraph allowed
on its own. The selected terms and saved style remain explicit. For a resumed
API route, keep the same user-selected service and model. The project reports
the model without storing credentials. Resume the API via `bt translate`.

Before moving on from a chapter, save facts that can change later translation,
such as a change in who an alias denotes, a recurring form of address or the
interpretation of a line that returns later. Use the source paragraph as
evidence, and write only notes that will help a future batch. When context
is insufficient, read the source at that paragraph instead of inventing facts.

```json
[
  {
    "id": "frontier-command",
    "kind": "continuity",
    "paragraph": "ch01:p0002",
    "keywords": ["Far Frontier", "Frontier"],
    "text": "Later uses of Frontier may refer to the ship. Check the speaker and prior referent."
  }
]
```

Run `bt notes NOTES.json`. Use kinds `continuity`, `voice` or `idiom`.
Keep notes under 400 characters. A batch receives earlier notes only when
a keyword appears in that batch and the note fits the remaining context
allowance. Updating a note uses its existing ID. New relevant notes can
change API cache keys. A re-run preserves API blocks whose inputs match.
Authored paragraphs remain in the project until explicitly revised.

## Confirm style and concrete idioms

Set proposed style with `bt book set --style "Restrained narrator; retain the difference between a friend and a superior"`.
Choose a short sample with dialogue when dialogue affects the book. For a
sample containing an idiom, save the source phrase, the sample rendering and
a short reason for its register using `bt sample idioms EXAMPLES.json`.
The file is a JSON array.

```json
[
  {
    "paragraph": "ch01:p0002",
    "source": "That’s sick!",
    "target": "太绝了！",
    "note": "队友在赞叹。这句用口语，别把这一义项套到表示厌恶的场景。"
  }
]
```

Run `bt sample build` to check examples against the actual excerpt and put
them next to the style and reading sample. Show the HTML and sample glossary to the reader. Use the [trial question
examples](user-interaction.md#trial-and-approval) to explain their choices. After any revisions, rebuild and record explicit confirmation
using `bt sample approve`. With an API trial, regenerate the trial when the
style used to produce it changes. Skip the idiom step if the chosen passage
has no material idiom. In automatic sample mode disclose that the examples
reflect the translator's judgment. Only approved examples join the later
context as examples. They never become glossary locks.

## Work through paragraph reviews

Run `bt qa`, then `bt review list --json`. The list combines QA findings
that still match their source and translation with changes to applicable
terms and style, and manually filed items. Use `--chapter ch03` to focus
on a chapter or `--all` to include resolved items.

Use `bt review add PARAGRAPH --kind idiom --note "Check the force of the retort"`
to record editorial issues. Supported manual kinds are `meaning`, `style`,
`voice`, `idiom` and `continuity`. A manual flag can be filed before the
paragraph has a translation. Use `bt review resolve ITEM --note "Verified against the preceding dialogue"`
only after comparing the relevant original and revised or accepted target.
A decision covers the paragraph revision and policy at the time of review.
Later changes reopen the pending item when the finding still applies.
The formal coverage report carries review statuses. Existing formal
structural and terminology QA rules continue to govern export.

## Check sentence-level meaning before export

Before each draft import, align clauses by meaning. Check the actor,
action and affected party first, then conditions, exceptions, comparisons,
measurements and cause/effect. Allow clauses to be combined or moved, and
accept clear references to information available in the surrounding text.
When the text is complete, run `bt qa` before relying on the review queue.

- Use `bt review list --priority review --json` for actionable findings
  and terminology or style changes. Guided formal export waits for these
  items to be corrected or accepted against the original.
- `signal` marks a low-confidence clue such as a difference in negation
  markers. `sample` marks a suggested comparison. Select samples across
  the book, including unflagged passages, and report the scope you checked.
- For an actual omission or meaning error, run
  `bt review add PARAGRAPH --kind omission --source-excerpt "exact source phrase" --note "Explain what was omitted" --confirmed`.
  The cited excerpt must occur in that paragraph. Confirmed defects block
  formal export. Import the correction, compare it against the source,
  then run `bt review resolve ITEM --note "What the correction restores"`.
  The program requires a changed translation and reopens a resolution if
  the relevant translation changes again.

These records live in the project and describe the current book. They are
separate from the reusable glossary and are omitted from public packs.
