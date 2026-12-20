# Model cards

Sidecar JSON files carrying per-model defaults transcribed from the
upstream model card (typically the HuggingFace README +
`generation_config.json`).

fizbench reads these through `fizbench.model_cards` to pick the
thinking-control style, default sampler, and the thinking-budget reply
reserve and terminator for the model under test. The token-limit fields
(`max_tokens`, `complex_problem_max_tokens`, `reasoning_effort_tiers`) are
descriptive: the request limit comes from the area default or `--max-tokens`. CLI flags still override anything here. A card that a server
reports in `/props.model_card` takes precedence over the bundled one.
See [docs/client-thinking-budget.md](../../../docs/client-thinking-budget.md)
for the resolution order.

## Lookup

The model id sent on the wire is normalised (`normalize_model_card_stem`
in `fizbench/model_cards.py`): the provider prefix and any `:route`
suffix are dropped, the rest is lowercased, spaces and `_` become `-`, and
other punctuation is removed. fizbench then looks for
`_model_cards/<normalised>.json` in this directory (for example,
`Qwen/Qwen4-35B-A3B` resolves to `qwen4-35b-a3b.json`). A missing file
falls back to the per-family token table in `fizbench/_thinking.py`.

## Adding a new card

1. Find the upstream model card (HuggingFace README +
   `generation_config.json`).
2. Note the recommended `max_tokens` (or equivalent), and any
   separate recommendation for hard reasoning / benchmarking
   workloads.
3. Author a JSON file in this directory. Set `source` to the URL
   you used and `verified_at` to today's ISO date.
4. The file is packaged with the wheel as package data and read when
   fizbench starts. Add a test in `tests/test_model_cards.py` if the
   card needs one.

## Fields

See [docs/client-thinking-budget.md](../../../docs/client-thinking-budget.md)
for how fizbench uses the thinking fields, and [`_schema.json`](_schema.json)
for the exact types.

| Field | Required | Notes |
|---|---|---|
| `name` | yes | Display name; informational. |
| `source` | yes | URL of the upstream card. |
| `verified_at` | yes | ISO date these values were last checked. |
| `max_tokens` | yes | The card's standard recommendation (descriptive; see above). |
| `download_urls` | no | Map of variant tag (e.g. `Q4_K_M`, `bf16`) to GGUF download URL. Used by deployment tooling. |
| `complex_problem_max_tokens` | no | The card's suggested cap for hard reasoning / benchmarking. Descriptive: fizbench does not read it. |
| `sampling` | no | Recommended sampler defaults. |
| `sampling_non_thinking` | no | Sampler defaults used instead of `sampling` when the run's thinking mode is off (`--no-think`, or an area whose default is thinking off). |
| `reasoning_effort_tiers` | no | Per-tier thinking budgets, for reference. Descriptive: fizbench does not read it. |
| `hard_limit_reply_budget` | no | Tokens reserved after the thinking phase for the visible answer. |
| `thinking_marker` | no | Text that ends the thinking phase (for example `</think>`), used to split reasoning from the answer. |
| `thinking_terminator_hint` | no | Text that asks the model to stop thinking and answer, used when a thinking budget is enforced. |
| `thinking_control` | no | How thinking is switched on and off. `style` is one of `openai`, `anthropic`, `qwen`, `off`; `think_prompt_token`, `nothink_prompt_token` and `injection_point` describe in-band tokens for models that use them. A non-empty `thinking_control` block or a non-empty `thinking_terminator_hint` makes a card thinking-capable; an empty `thinking_control` does not. |
| `notes` | no | Free-form notes about provenance, caveats, or non-card-derived choices. |

## Validating a sidecar

The schema for these files lives at [`_schema.json`](_schema.json)
(JSON Schema draft 2020-12). Any author-facing JSON Schema validator
works; a couple of examples:

```bash
# Python (stdlib + jsonschema)
python -m pip install jsonschema
python -c "import json, jsonschema; \
  schema=json.load(open('src/fizbench/_model_cards/_schema.json')); \
  doc=json.load(open('src/fizbench/_model_cards/qwen3.6-27b.json')); \
  jsonschema.Draft202012Validator(schema).validate(doc); print('OK')"

# Node (ajv-cli)
npx --yes ajv-cli@5 validate \
  -s src/fizbench/_model_cards/_schema.json \
  -d src/fizbench/_model_cards/qwen3.6-27b.json \
  --spec=draft2020
```

`additionalProperties: false` is set at the root, so typos in field
names (e.g. `verified_on` instead of `verified_at`) surface as
validation errors instead of being silently ignored.
