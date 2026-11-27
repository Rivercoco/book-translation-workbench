# Alignment capabilities

The skill chooses an alignment backend based on the execution host and the user's preference. It does not assume every device can run a local model.

## Detection

~~~bash
bt align --capabilities
bt align --capabilities --json
~~~

The report includes device, platform, memory, disk, API key presence, model path, runtime, and per-backend available / implemented / reason.

## Backends

### lexical

- always available;
- no dependency, no network, no API cost;
- chapter/paragraph DP using numbers, length, position, punctuation;
- the only backend used for interleaved reference books.

### embedding

- implemented; requires a local sentence-transformer model and runtime;
- available when: device is not mobile, memory >= 1536MB, disk free >= 500MB, a model directory exists (BT_EMBEDDING_MODEL_PATH or ~/.booktranslate/models), and sentence_transformers is importable;
- no API cost; local CPU/memory cost;
- BT_EMBEDDING_PROVIDER=hash provides a deterministic lexical embedder for tests and offline smoke runs only; do not present it as a semantic model.

Install the optional runtime and point to a model:

~~~bash
pip install sentence-transformers
export BT_EMBEDDING_MODEL_PATH=/path/to/multilingual-e5-small
bt align --backend embedding --save
~~~

### llm

- implemented; runs local alignment first, then asks the provider to adjudicate unresolved windows;
- available when BT_API_KEY is present;
- remote refinement uses the project's persisted cap, requires same-work confirmation and submits only unresolved windows of up to 16 paragraphs per side;
- cost depends on model and number of low-confidence chapters. Use `--budget` with the first paid project command;
- no local model.

~~~bash
export BT_API_KEY=...
bt align --backend llm --save
bt align --backend llm --source source.epub --target target.epub --confirm-same-work --provider openai --budget 3 --price-input INPUT_RATE --price-output OUTPUT_RATE
~~~

## Defaults

| condition | recommendation |
|---|---|
| mobile | lexical; llm only if API key and user asks |
| desktop, no model | lexical; llm only if API key and user asks |
| desktop, model + runtime | lexical or embedding |
| no network | lexical; embedding only if a model is installed |

Show only available options and state why an option is unavailable. Never auto-download a model or auto-call a paid API.

## Selection and persistence

~~~bash
bt align --backend lexical --save
bt align --backend auto --save
~~~

- Project: manifest.alignment.backend, fallback, capabilities_snapshot, decided_at.
- Device: ~/.booktranslate/preferences.json under devices.<host>.alignment_backend.
- BT_PREFERENCES_PATH overrides the preference file path.
- A saved backend must be available and implemented; otherwise the command refuses.

## Fallback

If embedding or LLM refinement fails at runtime:

- fall back to lexical;
- tell the user which backend was used;
- never silently switch to a paid backend;
- failures are recorded in the alignment meta/events where applicable.

## Privacy and cost

- lexical: text stays in the process.
- embedding: text stays local; model download is a separate user action.
- llm: candidate paragraph snippets are sent to the configured API; require explicit selection and budget.
