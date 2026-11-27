# Setup

## Python

Python 3.10+ with lxml. In DSH, call load_workspace_dependencies and use its python path.

~~~bash
python -c "import lxml; print(lxml.__version__)"
~~~

## Provider

The CLI speaks the OpenAI chat completions shape. The guided Skill defaults
to the current agent drafting the translation. Select an API only at the
reader's request. If the reader provides the API, remind them to keep the
service quota sufficient. The guided workflow neither estimates fees nor
asks for rates.

~~~bash
export BT_PROVIDER=openai
export BT_API_KEY=...
export BT_BASE_URL=https://api.deepseek.com/v1
export BT_MODEL=deepseek-flash
~~~

The default DeepSeek endpoint uses `deepseek-flash`. Set `BT_MODEL` explicitly for a custom endpoint. The CLI uses `max_completion_tokens` on the official OpenAI endpoint and `max_tokens` on DeepSeek and other compatible endpoints. See the [DeepSeek API reference](https://api-docs.deepseek.com/api/create-chat-completion/) and the [OpenAI API reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create).

Mock provider: --provider mock. No key, deterministic, for tests and demos only. Use `build --preview` for its output.

## Optional standalone CLI cost commands

Use these commands only when directly requested outside the guided API workflow.
Prices are USD per 1,000,000 tokens. Pass unit prices to `estimate`. Runtime commands also accept the `BT_PRICE_INPUT` and `BT_PRICE_OUTPUT` environment variables.

~~~bash
python scripts/bt.py estimate --project ./book1 --price-input 0.30 --price-output 1.20
python scripts/bt.py translate --project ./book1 --price-input 0.30 --price-output 1.20
~~~

estimate reports token usage per stage (extract, translate, qa) and low / expected / high scenarios. Without unit prices, cost fields are null and only token figures are reported.

## Budget

~~~bash
python scripts/bt.py translate --project ./book1 --provider openai --budget 20 --price-input INPUT_RATE --price-output OUTPUT_RATE
python scripts/bt.py status --project ./book1 --json
~~~

If you explicitly use the standalone CLI monetary cap, set it on the first paid command in that project. The cap persists across `translate`, `glossary extract`, `glossary example` and real LLM alignment, including when a later command omits `--budget`. Passing a new cap replaces the previous cap and retains prior ledger entries. Setting the cap to zero blocks remote requests.

The ledger reserves money before every HTTP attempt using a conservative input estimate and the request's output token limit. Successful requests settle using reported tokens at the configured rates. A timeout, missing usage or interrupted process can leave the reservation held. A rejected request releases it when rejection is known. When the cap cannot cover a new reservation, the command stops with exit 4 and keeps completed translation blocks.

Use the highest applicable input and output rates when the provider offers discounts or variable pricing. The local cap relies on the endpoint honoring its output limit and reporting usage. A reported overage is recorded and stops the run. Rates are per invocation and the ledger does not include charges made outside this project or before the upgrade. Earlier unpriced remote requests remain unknown and prevent a subsequent capped request in that project. Read `api_budget` in `status --json` for the active cap, settled amount, held amount and attempts with missing costs.

## Security

- The book file is untrusted input. Parsing is read-only and runs in the CLI process.
- Do not put API keys in the project directory. Use environment variables.
- Pack import verifies hashes but not authorship; treat downloaded packs as untrusted.
