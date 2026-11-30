# Guided trial review

Use this workflow when the reader is reviewing a trial before the rest of
the book. Reuse any stated preferences. If the reader explicitly requested
automatic continuation or skipping the trial, honor that choice.

## What to ask

Anchor each question in the excerpt. The reader can confirm the current
trial or answer only the rows they want to change.

- **Tone:** Does the narrator sound as close, distant, playful, or restrained
  as the source? Do the speakers sound right given their relationship and
  the scene? Show a concrete contrast, such as “长官，巡逻已经结束” versus
  “长官，我们巡逻完了”. Retain differences among characters and situations.
- **Wording:** Is a line clear and natural? Does it preserve what happened,
  who did it, and how strong the feeling was? Explain when a more literal
  phrase preserves an image or when a familiar phrase keeps the same force.
  Keep exact quotations, rhymes, wordplay, or necessary cultural context in
  view if they change the decision.
- **Terms:** Are names, shortened forms, and recurring concepts recognizable?
  Compare supported alternatives with their sources. Explain whether a
  reader is deciding a one-off expression or a recurring term.

Keep factual corrections, missing text, and markup repairs in the ordinary
QA workflow. Resolve those before presenting preferences. Only make
comparison rows for genuine tradeoffs. In dialogue, keep the speaker and
situation visible. For nonfiction, useful tradeoffs include compressing a
sentence for readability and whether explaining a technical term would help.

## Show two short tables

Link the reading sample and sample glossary. Screen the whole book for
frequent names, ambiguous abbreviations, and conflicts with series references.
Use short excerpts from the trial for sentence rows and any relevant part of
the book for term rows. Record a shortlist with `bt names shortlist FILE.json`
before building a guided trial. If none merit confirmation, pass an empty JSON
array and explain the screening outcome with `--empty-reason`.
If the chat is where the reader will answer, mirror the two tables separately.
Invite the reader to accept all suggestions or correct only chosen rows. Use a numbered
plain-text list for a screen reader or surface where the table is hard to
read.

| 编号、原句和问题 | 候选译法与区别 | 建议与确认范围 |
|---|---|---|
| S1 · *Sir, the patrol is over.* 下属向上级汇报时，你希望保留多正式的口吻？ | A「长官，巡逻已经结束」更正式。B「长官，我们巡逻完了」更口语。 | 建议 A。请选择仅改这句，还是把同一口吻用于本书的同类汇报。 |
| S2 · *The silence swallowed the room.* 你希望保留原文写出寂静的方式吗？ | A「寂静吞没了房间」保留原文的比喻。B「屋里顿时鸦雀无声」更顺口，画面有所变化。 | 建议 A，保留原文的压迫感。你也可以提供自己的译法。 |

| 术语与原文语境 | 候选译法及出处 | 建议与确认范围 |
|---|---|---|
| T1 · ONI · 对话中提到某机构 | 「ONI」保留对白里的简称。「军情局」更容易辨认机构。用实际参考书名、位置或用户约定说明两者依据。 | 正文建议保留 ONI。请另外确认首见是否采用「ONI（Office of Naval Intelligence，海军情报局）」。 |

## Save the choices

Import provisional forms via `bt names import`, and attach evidence using
`bt names evidence`. A shortlist row takes `source`, `reason` and optional
`paragraph`, `suggested`, and `options` (up to four objects with `target`
and `reason`). The sample table distinguishes proposed wording from sourced
evidence and previews the current first-mention rule for each source form.
After the reader chooses, `bt names decide` locks the selected form in a
guided project. Use `--first-mention FIRST.json` to record confirmed labels
by source role. For example, `{"short":["$source_full","$target_full"]}`
stores the full original and translated full name after a short-form body
target. An empty list asks for no additional labels for that role. Make
only reader-approved changes. If the full and short forms both need a
choice for the body, record a decision for each form. Rebuild the trial
before approving it.

For up to four sentence cases, use `bt sample choices FILE.json` with a JSON
array. The source excerpt must occur in the selected paragraph. An
unchanged case keeps its saved decision. An edited case needs a new one.

```json
[
  {
    "id": "S1",
    "kind": "tone",
    "paragraph": "ch01:p0002",
    "source": "Sir, the patrol is over.",
    "question": "你希望这个汇报保留多正式的口吻？",
    "options": [
      {"text": "长官，巡逻已经结束。", "reason": "语气正式，符合下属汇报的场景。"},
      {"text": "长官，我们巡逻完了。", "reason": "口吻更自然，强调说话人是巡逻队的一员。"}
    ],
    "recommended": 1
  }
]
```

Use `kind: "wording"` for word choices. Supply two or three distinct
options with reasons. The optional recommendation number starts at one.
Use the existing [name shortlist](terminology-research.md) for the term
table so each choice retains its evidence. An example with no real choice
can stay in the ordinary trial notes.

When the reader answers, run `bt sample choose S1 '长官，巡逻已经结束。'`.
Use `--scope book` only if the reader wants the preference in similar
passages throughout this book. Apply the selected wording to the draft by
the usual route. For book-wide tone or wording, save a concise principle
with `bt book set --style` or a source-linked `bt notes` entry rather than
replacing later sentences by pattern. Save term choices with `bt names decide`.

If the reader confirms the current draft and its choices in one reply,
record the choices actually displayed. Ask only about anything that
remains ambiguous. Rebuild the trial after a correction, show the changed
lines and ask for confirmation. Use `bt sample approve` on the built
version after the reader approves it. The review mode requires decisions
for the sentence cases and the shortlisted names. A sentence decision must
match the current trial text. Approval and decisions are project-local.
