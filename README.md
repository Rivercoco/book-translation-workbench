# Book Translation Workbench · 书译工坊

[简体中文](README.zh-CN.md) · [Skill instructions](SKILL.md)

Book Translation Workbench is an agent skill and Python CLI for translating books. Give the agent an original book and, optionally, a reference edition or glossary. The agent translates in the current session by default. The CLI tracks source paragraphs, applies reviewed terminology, checks completeness and formatting, and rebuilds the book.

You can review a short trial before starting the full translation. The same draft can produce a translation-only edition, a bilingual edition, or both. The final export includes a glossary you can reuse for the next volume.

**Version 1.2** adds local terminology lookup, evidence-linked review of selected
names in the trial, and per-name first-mention labels. It retains project-based
resumption and paragraph-level editorial review. Version 1.2.1 explains
the consequences of each reader choice before asking for an answer. Current-agent
translation is the default when independent and parallel drafting are offered.
See [reader questions and examples](references/user-interaction.md).

**Version 1.2.2** adds guided trial questions about tone, wording and terms.
Separate tables show the sentences and terms that benefit from comparison.
Readers can choose a listed wording or supply their own.
See [guided trial review](references/sample-review.md).

**Version 1.2.3** keeps full-book Agent tasks moving from trial approval
through delivery. A separate table compares important terms from anywhere
in the book. Formal export checks confirmed omissions and unresolved priority
findings. The English-to-Chinese checks recognize more legitimate paraphrases.

## Install

You need Python 3.10 or later and `lxml` 5 or later. From the repository root or the extracted release folder, run the following commands to prepare a Python environment and check the CLI version.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install "lxml>=5.0"
python scripts/bt.py --version
```

The activation command above is for macOS and Linux. Use the same Python environment when the agent runs the CLI. You can also expose the `bt` command in that environment with `python -m pip install .`.

For **Codex**, place the whole skill folder where the host can discover it. Use `~/.agents/skills/book-translation-workbench/` for your account or `.agents/skills/book-translation-workbench/` at the root of the repository where you plan to use it. Verify that the skill appears in the picker or that you can invoke it with `$book-translation-workbench`. [Codex skill discovery](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)

For **DeepSeek Harness (DSH)**, place the whole skill folder at `<project>/.dsh/skills/book-translation-workbench/`. On another host, use its documented skill directory and make sure its agent can read the book and run Python. Keep `SKILL.md`, `scripts/`, `booktranslate/`, and `references/` together inside the folder.

## Translate a book

Start a conversation where the agent can read your files. For example, you can use this prompt in Codex.

```text
Use $book-translation-workbench to translate ./novel.epub into Simplified Chinese.
Use ./previous-volume.epub as a terminology reference.
I want both a translation-only and a bilingual edition.
```

The reference and edition choice are optional. If you omit the target language, the skill can use the language of your request when the intended target is clear. It asks you to choose if the request or relevant references mix languages or leave the target ambiguous. The skill also asks which edition you want if you have yet to choose one.

1. **Check the source.** The workbench checks the reading order and reports missing content, image-only pages, and markup that needs repair.
2. **Review a short trial.** The skill provides an HTML preview and a glossary for the excerpt, which normally covers four consecutive paragraphs. The preview can include the agreed style and examples of how idioms are rendered in context. Confirm the current preview before the agent continues. You can ask the agent to skip the trial or to continue automatically after preparing it.
3. **Resume from the saved project.** Give the agent the same project directory in a new conversation. The CLI finds the next untranslated batch and brings back the saved style, nearby text, applicable terms, and relevant notes that the translator has recorded.
4. **Review and export.** The paragraph queue lets you revisit translation risks and passages affected by a terminology or style change. The CLI checks for missing paragraphs, broken markup placeholders, and violations of locked terminology before formal export. The coverage report includes review statuses. The guided workflow places finished books, CSV and JSON glossaries, and a coverage report in the project's `out/` directory by default.

## Terminology and EPUB handling

- The skill can consult existing translations, bilingual editions, series references, and glossaries. It can keep written forms and abbreviations distinct and record the evidence behind a rendering. When first-mention notes are enabled for a Chinese translation, the inherited format places the source short form before the full name. Individual forms can specify a different note, as in `联合国太空司令部（UNSC，United Nations Space Command）`.
- Separate editions of the same work can be aligned by chapter and by groups of paragraphs. The workbench reports uncertain or unmatched passages for review. [Reference alignment](references/alignment.md)
- The EPUB preflight handles common entity problems such as `&nbsp;` and reports unresolved markup and coverage gaps. Formal EPUB exports check for new broken local links and anchors. [EPUB preflight and EPUBCheck](references/epub-preflight.md)
- You can import a delivered glossary JSON into another project with the same target language using `bt glossary reuse FILE`. Review its entries against the new book before locking terms. [Glossary and draft workflow](references/authored-drafts.md)

- The CLI can find spellings and candidate translations in supplied references. For disputed terms, the trial can show the alternatives, their sources, and the proposed rendering. [Terminology research and review](references/terminology-research.md)

## Run the CLI directly

From the repository root, you can start a project and inspect its status.

```sh
python scripts/bt.py start ./novel.epub --project ./novel-translation --target zh-Hans --output-edition both
python scripts/bt.py preflight --project ./novel-translation
python scripts/bt.py status --project ./novel-translation --json
python scripts/bt.py resume --project ./novel-translation --json
python scripts/bt.py review list --project ./novel-translation --json
```

See [resuming and editorial review](references/editorial.md) for context notes, sample approval, and the review queue. You can follow the [authored draft workflow](references/authored-drafts.md) to import a human or agent's translation. If you choose an OpenAI-compatible Chat Completions endpoint, follow the [provider setup](references/setup.md). That route sends the excerpts required by the selected operation to the endpoint. The guided flow reminds you to keep the service quota sufficient and asks for no price information. The default agent route requires no separate translation API key.

## Supported formats and limits

The workbench reads DRM-free EPUB, TXT, Markdown, and single-file HTML/XHTML and exports the corresponding format. It supports one target language per project, including separate Simplified and Traditional Chinese settings. PDF, OCR for scanned pages, and DRM removal are outside the supported workflow.

Completeness and markup checks apply across languages. Language-specific meaning checks focus on English-to-Chinese translation. Review the trial against the source to assess translation quality.

## Tests and license

Run the offline regression suite from the repository root using `python -m unittest discover -s tests -v`. The mock provider generates test output for checking the workflow.

The project is distributed under the [MIT License](LICENSE).
