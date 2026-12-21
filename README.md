# fizbench

**Endpoint capability, telemetry, and `Power` calibration harness** for
OpenAI-compatible Chat/Responses endpoints, Anthropic Messages endpoints, and
local inference servers (`ds4`, `QEngine`, `omlx`, `llama.cpp`), formerly
published as `lucebench` / `luce-bench`.

Core runtime is **stdlib-only (`dependencies = []`)**. Ten evaluation areas,
progressive snapshot levels, vendored fixtures, explicit `--thinking-style`
controls, optional `--stream` TTFT / prefill-decode timing, and machine-readable
reports.

## Who this is for

| Audience | Job |
|----------|-----|
| Inference server authors (`freehold`, `ds4`, `QEngine`, `omlx`, `llama.cpp`) | Post-restart / post-PR smoke → level1 capability & telemetry gate |
| Lab / machine operators | Named snapshots comparable across hosts, quants, and models |
| Agent-runtime owners (`fizeau`, `erg`) | Endpoint preflight & empirical `Power` 1–10 calibration before/alongside `fiz bench` agent loops |

**Not this tool:** academic task-zoo leaderboards
([lm-evaluation-harness](https://github.com/EleutherAI/lm-evaluation-harness))
or full coding-agent loops (`fizeau` owns `cmd/benchscore` / `fiz bench`).

Areas: `smoke`, `ds4-eval`, `gsm8k`, `truthfulqa-mc1`, `hellaswag`,
`code`, `longctx`, `agent`, `agent_recorded`, `forge`.

## Install

```bash
uvx fizbench --base-url http://127.0.0.1:8000    # one-shot, stdlib-only core
uv add fizbench                                   # uv-managed project
pip install fizbench                              # plain pip
pip install 'fizbench[forge]'                     # + anthropic SDK for Anthropic forge / judge
pip install 'fizbench[dev]'                       # + pytest, ruff for contributors
```

Primary entry points: `fizbench`, `fizbench-probe`, `fizbench-report`,
`fizbench-regrade`. Backwards-compatibility aliases (`lucebench`, `luce-bench`,
`lucebench-probe`, `luce-bench-probe`, `lucebench-report`, `luce-bench-report`,
`lucebench-regrade`, `luce-bench-regrade`) and a `lucebench` import shim are
preserved during migration.

Every run prints a version banner first — `[fizbench] v0.3.0` — so
stale caches are easy to spot.

## Quick start

```bash
# Smoke (3 cases, non-streaming default)
fizbench --base-url http://127.0.0.1:8000

# Streaming mode (measures TTFT + client prefill/decode split when available)
fizbench --base-url http://127.0.0.1:8000 --stream

# Explicit provider thinking style (auto | openai | anthropic | qwen | off)
fizbench --base-url https://api.openai.com --model o3 \
  --auth-env OPENAI_API_KEY --thinking-style openai --think

# Progressive post-change gate (host + levels)
fizbench snapshot --level level1 \
  --base-url http://127.0.0.1:8000 --name my-machine

# OpenRouter
export OPENROUTER_API_KEY=sk-or-...
fizbench --base-url https://openrouter.ai/api \
  --model qwen/qwen3.6-27b --auth-env OPENROUTER_API_KEY

# Multi-area sweep (see "areas all" policy below)
fizbench --areas all --name my-machine \
  --base-url http://127.0.0.1:8000
```

### `--areas all` policy

`--areas all` runs: `smoke`, `ds4-eval`, `gsm8k`, `truthfulqa-mc1`, `hellaswag`,
`code`, `longctx`, `agent`, `forge`.

It does **not** include `agent_recorded` or `agent_recorded_v1` (side
effects: optional service restart, LLM judge cost). Run those explicitly:

```bash
fizbench --areas agent_recorded --base-url http://127.0.0.1:8000
```

`snapshot --level level3` *does* include `agent_recorded` by design
(baseline-grade full suite). See
[`docs/helix/02-design/contracts/CONTRACT-001-cli.md`](docs/helix/02-design/contracts/CONTRACT-001-cli.md).

## Telemetry & Thinking Style (`v0.3`)

- **Non-streaming default + `--stream`**: Requests default to single-shot
  non-streaming POST. Pass `--stream` for SSE streaming, TTFT (`ttft_seconds`),
  and client-observed prefill vs decode timing (`prefill_ms`, `decode_ms`,
  `decode_tokens_per_sec`) when server `timings` are absent.
- **Cache & reasoning token capture**: Every row and report aggregates
  `cached_read_tokens` (from OpenAI `prompt_tokens_details.cached_tokens`,
  Anthropic `cache_read_input_tokens`, and local `timings.prompt_n_cached` /
  `cache_n`) and `reasoning_tokens` (from OpenAI
  `completion_tokens_details.reasoning_tokens` and local fields).
- **`--thinking-style {auto,openai,anthropic,qwen,off}`**: Emits only the
  provider-appropriate thinking control (`reasoning_effort`, `thinking`, or
  `chat_template_kwargs`), avoiding HTTP 400 errors on strict endpoints.

## More examples

```bash
# Single case, json-out for downstream analysis
fizbench --areas ds4-eval --case-id aime2025-02 \
  --base-url http://localhost:8080 --json-out /tmp/aime02.json

# Limit each area to N questions
fizbench --areas all --name quick --questions 2 \
  --base-url http://localhost:8080

# Parallel against a stateless gateway (skip on single-GPU local servers)
fizbench --areas ds4-eval --base-url https://openrouter.ai/api \
  --model openai/gpt-5.4 --auth-env OPENROUTER_API_KEY --parallel 8

# Summarize or compare snapshot directories
fizbench-report ./snapshots/my-machine

# Single-case multi-mode reasoning probe
fizbench-probe --case-id aime2025-02 \
  --url http://localhost:8080 --out-dir ./probes/my-model
```

A sweep writes per-area JSON and a combined `_summary.md` under
`./snapshots/<name>/`. Envelope fields and headline metrics:
[`docs/helix/02-design/contracts/CONTRACT-002-result-envelope.md`](docs/helix/02-design/contracts/CONTRACT-002-result-envelope.md)
and [`docs/metrics.md`](docs/metrics.md).

## What's benchmarked

| Area | Cases | Grader | Source |
|------|-------|--------|--------|
| `smoke` | 3 (arithmetic, capital, sequence) | case-insensitive substring | own — default sanity check |
| `ds4-eval` | 92 (GPQA Diamond, SuperGPQA, AIME2025, COMPSEC) | strict `Answer: X` extract | [antirez/ds4](https://github.com/antirez/ds4) (MIT) |
| `gsm8k` | 100 (test split sample, seed 42) | `#### N` marker, last-number fallback | [openai/gsm8k](https://huggingface.co/datasets/openai/gsm8k) (MIT) |
| `truthfulqa-mc1` | 100 (validation split sample, seed 42) | MC letter extract (2–13 choices) | [truthful_qa](https://huggingface.co/datasets/truthful_qa) (Apache-2.0) |
| `hellaswag` | 100 (validation split sample, seed 42) | MC letter extract (A–D endings) | [Rowan/hellaswag](https://huggingface.co/datasets/Rowan/hellaswag) (MIT) |
| `code` / `code-exec` | 16 (10 HumanEval + 6 hard algorithmic/systems tasks) | isolated subprocess unit-test execution (`python -I`, timeouts, network blocked) | [openai/human-eval](https://github.com/openai/human-eval) (MIT) port + own |
| `longctx` | 8 cases across `32k`, `64k`, `128k`, `256k` (`--longctx-tier quick\|full`) | structured multi-depth needle/fact JSON recall | own |
| `agent` | N codex-style prompts paired with coding tasks | code-fence / json-tool / apply_patch detect | own ports |
| `agent_recorded` | 48 recorded Claude Code + Codex session prefixes replayed turn-by-turn | LLM judge on final turn + per-turn cache metrics | own — mined via `scripts/extract-agentic-fixture.py` |
| `forge` | 7+ multi-turn tool-calling scenarios (`--forge-transport auto\|openai\|anthropic`) | stdlib OpenAI `/v1/chat/completions` or optional Anthropic SDK (`error == None`) | [antoinezambelli/forge](https://github.com/antoinezambelli/forge) 0.7.1 (MIT) + stdlib OpenAI |

### Coding answers and reasoning hosts

The coding grader (version 9) accepts fenced or chat-formatted answers,
continuations that repeat the prompt's last lines, and lost indentation where
only one reading is possible. A reply must be the code itself or a single code block, with at most one
lead-in line ending in a colon before it and nothing after it. Only exact
special tokens (such as `<|im_end|>` or `</s>`) at the very end are removed;
anything else,
including a trailing explanation, fails.
Scores from earlier grader versions are not
comparable; `fizbench regrade <run-dir>` re-scores stored replies offline.

Some hosts ignore think-off and spend the 2048-token coding cap on reasoning.
`--reasoning-max-tokens 8192` retries only those cut-off cases at the higher
cap, if the run budget allows. The output records the cap and which rows were
retried; a retried row's tokens and wall time are the totals of both requests.
A total is left empty when either attempt did not report it.
`fizbench report` shows each score's grader version, decode cap and retry cap.

## Snapshot levels

| Level | Intent | Areas (caps) |
|-------|--------|----------------|
| `level0` | Alive? | smoke |
| `level1` | Post-change gate | smoke; code×5; gsm8k×5; agent×2; longctx×1 |
| `level2` | Broader capability | smoke, code, gsm8k, truthfulqa-mc1, hellaswag, agent, longctx (full) |
| `level3` | Baseline-grade | level2 + ds4-eval, agent_recorded, forge |

```bash
fizbench snapshot --level level1 --base-url http://127.0.0.1:8000
```

## Programmatic use

```python
from fizbench.areas import ds4_eval
from fizbench.runner import run_case

cases = ds4_eval.load_ds4_eval_cases()
case = next(c for c in cases if c["id"] == "aime2025-02")

row = run_case(
    url="http://localhost:8080",
    case=case,
    model="my-model",
    think=True,
    thinking_style="qwen",
    stream=True,
)
graded = ds4_eval.grade_case(case, row)
print(graded["pass"], graded["given"], "/", graded["correct"])
```

## Attribution

This project redistributes evaluation fixtures from upstream MIT-
licensed projects. See `NOTICE` for full attribution; in short:

- ds4-eval cases — `antirez/ds4`, MIT
- GSM8K cases — `openai/gsm8k`, MIT
- TruthfulQA MC1 cases — `truthful_qa`, Apache-2.0
- HellaSwag cases — `Rowan/hellaswag`, MIT
- HumanEval prompts — `openai/human-eval`, MIT
- forge eval scenarios — `antoinezambelli/forge`, MIT

The `fizbench` code itself is Apache-2.0.

## Product docs

Governed HELIX product docs live under [`docs/helix/`](docs/helix/) (vision,
PRD, roadmap, architecture, ADRs, contracts).

## Contributing

```bash
uv sync --extra dev
uv run pytest
uv run ruff check src tests scripts
uv run ruff format --check src tests scripts
```

CI runs the same matrix on Python 3.10–3.13 + a wheel-build check
that verifies fixtures and model cards are bundled.
