# EPUB and HTML preflight

Run these commands in a new project before paid work.

~~~bash
bt init novel.epub --project ./book
bt preflight --project ./book --json
~~~

The source file stays in `source/`. The preflight report in `work/source-preflight.json` inventories every EPUB reading-order entry, including entries that could not be opened or extracted. It checks the archive's CRC before paid work and normalizes the EPUB media-type marker on output. It records input diagnostics, paragraph counts, visible text outside extracted blocks, and the hashes of relevant working files. The check can be repeated after edits with `bt preflight`.

- The importer converts known HTML entities and bare ampersands and verifies the result with strict XML parsing. It keeps unresolved named entities and malformed XHTML in a reported preview-only recovery path.
- A missing required chapter, ambiguous destination, extraction coverage gap or unclassified image-only page blocks paid glossary extraction, paid translation and formal export. When you confirm a listed image-only page is an illustration or otherwise should be preserved, initialize with `--keep-image-page` and its exact ZIP member. Repeat the option for other confirmed pages.
- A source that needs recovery can be tested with the mock provider and `build --preview`. A preview includes detected source coverage errors. Fix the source on a separate copy and initialize a clean project for the formal workflow.
- Bilingual export preserves original anchors and allocates unique IDs for their translated copies. The built-in output check records local link and anchor issues in `work/output-preflight.json` and rejects issues introduced by formal rendering. Existing broken source links remain listed for review.

## Optional publication conformance check

~~~bash
bt build --project ./book --out ./book/translated.epub --epubcheck /path/to/epubcheck
~~~

The CLI runs the local executable on the staged EPUB before publication and stores its output in `work/epubcheck.log`. A failing check leaves any previous output intact. The user supplies EPUBCheck and its Java runtime. Reader-level interaction and source coverage remain separate checks.

## Upgrade a project initialized before 1.2

Back up the previous project and any edited translation. Initialize the original book in a new project so the source and its working files receive the new inventory and hashes. Reuse the previous glossary or import the previous pack, then review and freeze the terms. Verify that chapter and paragraph locations are still valid before carrying over manually edited passages. Older EPUB/HTML translation workspaces require this reinitialization before paid work or formal export; they can still be opened as previews.
