---
ddx:
  id: product-vision
  links:
    - kind: informs
      target: concerns
    - kind: informs
      target: prd
    - kind: informs
      target: roadmap
    - kind: informs
      target: architecture
    - kind: informed_by
      target: research-capability-bench-landscape
    - kind: informed_by
      target: competitive-analysis
---

# Product Vision

## Mission Statement

`fizbench` (formerly `lucebench` / `luce-bench`) is the capability and
performance benchmark harness for LLM inference endpoints and pluggable agent
loops. It gives model/server builders and agent runtime owners a single
stdlib-first CLI to measure hard coding, long-context, reasoning, and tool-use
capabilities — and to calibrate empirical model `Power` (1–10) scores across
local and hosted providers.

## Core Goals (Owner Decisions, Item 152)

1. **Reasonable cost and runtime** — Tiered quick/full execution profiles,
   token/cost/wall budgets, and resumable/cached runs so engineers get fast
   signal during iteration without burning full-suite budget on every change.
2. **Agent- and model-agnostic and flexible** — Clean provider and transport
   adapters across OpenAI Chat/Responses, Anthropic Messages, local servers
   (`ds4`, `QEngine`, `omlx`, `llama.cpp`), and pluggable agent-loop harnesses
   — supporting direct model endpoints, `fizeau`'s encapsulated native engine
   (`cmd/benchscore` / `fiz bench`), and AGP / `herdr` / `orca` / `omnigent`
   harnesses without coupling to legacy `fizeau` CLI wrappers.
3. **Sufficiently "hard" to be discriminating** — Real test-executed coding
   tasks (`code-exec` replacing syntax-only `ast.parse`), `32k/64k/128k/256k`
   needle/fact long-context verification, multi-turn tool-calling (`forge` over
   OpenAI & Anthropic), hard reasoning (`ds4-eval`), and harness-agnostic
   multi-file agent-loop tasks feeding empirical Quality + `Power` 1–10
   calibration directly into `fizeau`'s encapsulated model-selection/routing
   catalog (`modelcatalog` / `catalogdist` / `models.yaml`).

## Positioning

For engineers shipping local or hosted LLM inference servers (`freehold` stacks,
`ds4`, `QEngine`, `omlx`, `llama.cpp`), routing catalogs (`fizeau`), and agent
harnesses (`herdr`, `orca`, `omnigent`, AGP-compatible runners, `erg`), `fizbench`
is a stdlib-only core evaluation harness that runs multi-area sweeps against any
chat/messages endpoint and orchestrates pluggable agent-loop runs. Unlike generic
eval platforms that require heavy framework installs and hide wire-level telemetry,
`fizbench` ships vendored fixtures, explicit per-provider `--thinking-style`
control, streaming TTFT/prefill/decode and cache-token telemetry, and
machine-readable envelopes exported directly to `fizeau`'s encapsulated
model-selection and routing catalog (`modelcatalog` / `catalogdist`).

## Vision

When `fizbench` succeeds, every model, quantization, and inference-stack change
is evaluated through one reproducible ladder — from sub-minute smoke gates to
discriminating execution, long-context, and agent-loop benchmarks — yielding
comparable capability, latency, token-cache, and empirical `Power` 1–10 evidence.

**North Star**: A single `fizbench` run yields trustworthy capability, latency,
cache, and empirical `Power` calibration signal across local and frontier
endpoints without rebuilding a private eval stack.

## Target Market

| Attribute | Description |
|-----------|-------------|
| Who | Inference server authors (`freehold`/`ds4`/`QEngine`/`omlx`), agent-runtime owners (`fizeau`, `erg`), and lab operators |
| Pain | Syntax-only code checks and weak prompts fail to discriminate models; naive harnesses send conflicting thinking parameters across providers and miss cache/reasoning token telemetry |
| Current Solution | `lm-eval-harness`, `HELM`, ad hoc scripts, and uncalibrated manual model tiers |
| Why They Switch | Stdlib-only install (`dependencies = []`), discriminating execution/long-context/tool tasks, clean provider thinking-style adapters, and direct `fizeau` `Power` 1–10 calibration |

## Key Value Propositions

| Value Proposition | Customer Benefit |
|-------------------|------------------|
| Tiered cost & runtime control | Quick/full profiles, budgets, and resumable/cached runs keep iteration cheap |
| Provider-agnostic transports | Clean Chat/Responses, Anthropic, local server, and `fizeau` `fiz bench` adapters |
| Discriminating hard tasks | Real `code-exec` tests, 32k–256k `longctx`, `ds4-eval`, OpenAI/Anthropic `forge`, and `fizeau` agent loops |
| Accurate wire telemetry | Optional `--stream` TTFT/prefill/decode, `cached_read_tokens`, `reasoning_tokens`, and `--thinking-style` |
| Empirical `Power` 1–10 | Multi-axis Quality + `Power` exported via 12-field `result-schema.md` to `fizeau` `modelcatalog` / `catalogdist` |

## Success Definition

| Metric | Target |
|--------|--------|
| Core runtime footprint | `dependencies = []` (stdlib-only core CLI; optional `[forge]`/`[judge]` extras) |
| Smoke latency | Default smoke completes in ≤30s against a healthy local server |
| Discriminating signal | `code-exec` executes real unit tests; `longctx` verifies 32k–256k recall; `forge` covers OpenAI & Anthropic |
| Calibration bridge | `fizbench` exports 12-field `result-schema.md` records and multi-axis `Power` 1–10 scores for `fizeau` |
