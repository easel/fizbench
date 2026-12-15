---
ddx:
  id: prd
  kind: product
  links:
    - kind: informed_by
      target: product-vision
    - kind: informed_by
      target: research-capability-bench-landscape
    - kind: informed_by
      target: competitive-analysis
    - kind: informed_by
      target: concerns
    - kind: informs
      target: feature-registry
    - kind: informs
      target: roadmap
    - kind: informs
      target: architecture
    - kind: informs
      target: user-stories
---

# Product Requirements Document

## Summary

**`fizbench`** (renamed from `lucebench` / `luce-bench` at `v0.3.0`) is a
stdlib-first capability and telemetry benchmark harness for OpenAI-compatible
chat/responses endpoints, Anthropic-messages endpoints, local inference stacks
(`ds4`, `QEngine`, `omlx`, `llama.cpp`), and pluggable agent-loop harnesses —
supporting direct model endpoints, `fizeau`'s encapsulated native engine
(`cmd/benchscore` / `fiz bench`), and AGP / `herdr` / `orca` / `omnigent`
harnesses without coupling to legacy `fizeau` CLI wrappers.

It aligns the benchmark ecosystem around three owner goals:
1. **Reasonable cost and runtime** (tiered quick/full profiles, token/cost/wall
   budgets, resumable/cached runs).
2. **Agent- and model-agnostic flexibility** (clean provider/transport adapters
   with explicit `--thinking-style` and protocol-/harness-agnostic agent-loop
   drivers).
3. **Discriminating hardness** (`code-exec` real unit tests, `32k–256k`
   needle/fact `longctx`, `forge` over OpenAI & Anthropic, hard reasoning
   `ds4-eval`, and multi-file agent loops feeding empirical Quality + `Power`
   1–10 calibration directly into `fizeau`'s encapsulated model-selection and
   routing catalog: `modelcatalog` / `catalogdist` / `models.yaml`).

## Problem and Goals

### Problem

1. **Weak graders mask real regressions** — Syntax-only code checks (`ast.parse`)
   and short 2k–64k prefix checks let functionally broken or context-blind
   models pass.
2. **Conflicting wire-format assumptions** — Sending `chat_template_kwargs`,
   `thinking`, and `reasoning_effort` simultaneously on every endpoint causes
   400 errors on strict providers (OpenAI/Anthropic) and obscures which control
   actually took effect.
3. **Missing cache and reasoning telemetry** — Operators need first-class
   `cached_read_tokens`, `reasoning_tokens`, and optional streaming TTFT /
   prefill-vs-decode splits persisted across case rows and reports.
4. **Disconnected routing & agent-loop calibration** — Endpoint capability
   scores and multi-file agent-loop outcomes (from `fizeau`'s encapsulated
   native engine `cmd/benchscore` / `fiz bench`, or AGP / `herdr` / `orca` /
   `omnigent` harnesses) lack a shared export schema and direct empirical
   Quality + `Power` 1–10 calibration path into `fizeau`'s encapsulated
   routing catalog (`modelcatalog` / `catalogdist`).
5. **Runtime bloat** — Core endpoint benchmarking should not force heavy SDK
   dependencies when stdlib `urllib` suffices for core suites.

### Goals

1. **Cost & Runtime**: Provide tiered snapshot/profile execution (`level0`–`level3`,
   quick/full tiers), wall/token/cost budgets, and resumable/cached runs.
2. **Transport & Thinking Hygiene**: Ship stdlib-only core (`dependencies = []`),
   explicit `--thinking-style` (`auto|openai|anthropic|qwen|off`), and optional
   `--stream` TTFT + prefill/decode measurement while keeping non-streaming as
   the default.
3. **Telemetry Completeness**: Capture and persist `cached_read_tokens` and
   `reasoning_tokens` from OpenAI (`prompt_tokens_details.cached_tokens`,
   `completion_tokens_details.reasoning_tokens`), Anthropic, and local server
   fields into canonical rows and reports.
4. **Hard & Discriminating Suites**: Upgrade `code` -> `code-exec` (real
   unit-test execution), `longctx` -> `32k/64k/128k/256k` needle/fact
   verification, and `forge` -> OpenAI + Anthropic tool-calling transports.
5. **Ecosystem Integration**: Maintain clean 4-repo boundaries (`freehold`,
   `fizbench`, `fizeau`, `erg`), run Phase 2 agent-loop evaluations
   agnostically across direct endpoints, `fizeau`'s encapsulated native engine
   (`cmd/benchscore` / `fiz bench`), and AGP / `herdr` / `orca` / `omnigent`
   harnesses, export 12-field `result-schema.md` records, and feed empirical
   Quality + `Power` 1–10 directly to `fizeau`'s encapsulated routing catalog
   (`modelcatalog` / `catalogdist`) with zero wrapper coupling.

### Non-Goals

- Not a model host or speculative-decode server (`freehold` owns serving).
- Not an agent-loop implementation or routing engine itself (`fizeau` owns
  its encapsulated routing/selection engine — `modelcatalog`, `modeleligibility`,
  `routing`, `quota`, `routehealth`, `routingquality`, `catalogdist` — and its
  encapsulated native execution engine `cmd/benchscore` / `fiz bench`; AGP,
  `herdr`, `orca`, and `omnigent` own external agent harnesses).
- Not coupled to legacy `fizeau` CLI agent wrappers (which are deprecated/outside
  the interface boundary).
- Not an orchestration/workspace runtime (`erg` owns workflow/workspace automation).
- Not a bloated research task-zoo replacement for `lm-eval-harness`.

## Functional Requirements

### Subsystem: Package Identity & Runtime Footprint
- **FR-1**: Package, module (`src/fizbench`), and primary CLIs (`fizbench`,
  `fizbench-probe`, `fizbench-report`, `fizbench-regrade`) use `fizbench`
  (`v0.3.0`), while preserving backwards-compatibility CLI aliases (`lucebench`,
  `luce-bench`, `lucebench-probe`, `luce-bench-probe`, `lucebench-report`,
  `luce-bench-report`, `lucebench-regrade`, `luce-bench-regrade`) and a thin
  `lucebench` import shim.
- **FR-2**: Core runtime MUST remain stdlib-only (`dependencies = []` in
  `pyproject.toml`), with `anthropic` and heavy extras isolated to optional
  extras (`[forge]`, `[judge]`).

### Subsystem: Endpoint Targeting, Transports, and Thinking Style
- **FR-3**: Operator can target any OpenAI-compatible, Anthropic-compatible, or
  local server (`ds4`, `QEngine`, `omlx`, `llama.cpp`) base URL with `--auth-env`,
  auto-model resolution, and `/props` preflight.
- **FR-4**: Operator can select `--thinking-style` (`auto|openai|anthropic|qwen|off`)
  so requests emit only the provider-appropriate thinking parameter rather than
  sending `chat_template_kwargs`, `thinking`, and `reasoning_effort` simultaneously.
- **FR-5**: Operator can enable optional streaming (`--stream`) to capture TTFT
  and prefill vs decode timing when available, while preserving non-streaming
  as the default behavior.

### Subsystem: Telemetry, Result Envelope, and Reports
- **FR-6**: Runner captures and persists `cached_read_tokens` and
  `reasoning_tokens` from OpenAI `prompt_tokens_details.cached_tokens` /
  `completion_tokens_details.reasoning_tokens`, Anthropic fields, and common
  local server fields (`timings.prompt_n_cached`, `timings.cache_n`, etc.) in
  case outputs and summary reports.
- **FR-7**: Canonical schema (`schema.py`), normalizer (`normalize.py`), and
  report/regrade CLIs maintain unit consistency (fraction vs percent), separate
  headline scores from diagnostics, and support historical `lucebench_version`
  alongside `fizbench_version`.

### Subsystem: Hard Evaluation Areas (Phases 1B–2)
- **FR-8** *(Slice 1B)*: `code-exec` area grades coding tasks by executing real
  unit tests in an isolated subprocess rather than syntax-only `ast.parse`.
- **FR-9** *(Slice 1B)*: `longctx` area verifies needle/fact recall across
  `32k`, `64k`, `128k`, and `256k` context depths.
- **FR-10** *(Slice 1B)*: `forge` area supports OpenAI tool-calling transport
  alongside Anthropic Messages transport.
- **FR-11** *(Phase 2)*: `fizbench`'s agent-loop benchmark interface stays
  agent-, harness-, and protocol-agnostic — supporting direct model endpoints,
  `fizeau`'s encapsulated native engine (`cmd/benchscore` / `fiz bench`), and
  AGP / `herdr` / `orca` / `omnigent` harnesses, with zero dependency on legacy
  `fizeau` CLI agent wrappers.

### Subsystem: Cost Control, Export, and `Power` Calibration (Phases 2–4)
- **FR-12** *(Phase 3)*: Tiered quick/full profiles, token/cost/wall budgets,
  and resumable/cached runs bound evaluation spend.
- **FR-13** *(Phase 2–3)*: `fizbench` exports standardized 12-field
  `result-schema.md` records and feeds empirical Quality + `Power` (1–10)
  calibrations directly to `fizeau`'s encapsulated model-selection/routing
  catalog (`modelcatalog` / `catalogdist` / `models.yaml`).

## Constraints & Dependencies
- **Python**: `>=3.10` (tested 3.10–3.13).
- **Zero hard runtime deps**: Core `fizbench` runs on Python stdlib only.
- **Cross-repo boundaries**: `freehold` (serving), `fizbench` (endpoint &
  calibration bench), `fizeau` (agent loop `fiz bench` + `models.yaml`),
  `erg` (workspace/workflow orchestration).
