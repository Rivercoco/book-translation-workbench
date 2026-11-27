# Prompting notes

The prompts live in booktranslate/llm.py, inside OpenAIProvider.

## Term extraction

Goal: high recall, then clustering and the user's review fix precision.

The model is asked for a JSON array with:
- source, target, type, gender, aliases, confidence, evidence.

Rules that matter:
- Skip ordinary words and sentence-initial words that are not names.
- Require a verbatim evidence quote; this is what makes the glossary auditable.
- If the model does not know a rendering, ask for a plausible transliteration with lower confidence.
- Send known terms as "do not contradict" context, capped at 200.

Tuning:
- Too many common words: add them to assets/stopwords-en.txt and to the STOPWORDS set in llm.py.
- Too few minor characters: lower the frequency threshold in MockProvider, or split extraction chunks smaller.
- Inconsistent transliterations: raise the model quality before adding prompt text.

## Translation

Goal: meaning-first literary translation, with hard constraints.

The system prompt requires:
1. keep every &lt;xN&gt;...&lt;/xN&gt; or &lt;xN/&gt; placeholder exactly once;
2. use the glossary exactly;
3. keep paragraph ids;
4. do not merge or split paragraphs;
5. return only a JSON array of {id, text}.

The user prompt receives:
- only the glossary terms present in the chunk, plus their aliases;
- a character card derived from person entries;
- an optional chapter summary;
- the previous one or two paragraphs as context;
- the current paragraphs as JSON.

Why only a subset: a 300-term glossary in every chunk costs tokens, distracts the model, and increases the chance it forces a term that is not present. Filtering by occurrence is both cheaper and more accurate.

## Chunking

- 2,200 token target, 12 paragraph cap.
- Paragraphs are atomic. A single very long paragraph is sent alone.
- Invalid block JSON triggers smaller requests. For missing or invalid individual paragraphs, the translator retries those paragraphs. An invalid single-paragraph response stops the run and leaves validated checkpoints available on resume.

## Changing prompts

Edit the strings in OpenAIProvider.extract_terms and OpenAIProvider.translate. Keep the JSON shape stable. Increment `PROMPT_VERSION` in `translate.py` when changing the translation prompt or response contract. Run the tests and one sample chapter before a full book.
