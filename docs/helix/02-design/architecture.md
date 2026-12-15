---
ddx:
  id: architecture
  authoring:
    home: repo
  links:
    - kind: informed_by
      target: product-vision
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: roadmap
    - kind: informs
      target: CONTRACT-001-cli
    - kind: informs
      target: CONTRACT-002-result-envelope
    - kind: informs
      target: CONTRACT-003-fizeau-benchscore-export
---

# Architecture

## Scope

This architecture governs **`fizbench`** (`v0.3.0+`), the endpoint capability,
wire-telemetry, and empirical `Power` 1–10 calibration harness, and its clean
interface boundaries within the four-repository ecosystem (`freehold`, `fizbench`,
`fizeau`, `erg`).

**In scope**:
- `fizbench` CLI, snapshot/sweep orchestration, transport adapters, stdlib runner,
  area graders, result normalizer, and markdown/JSON reporters.
- Agent-, harness-, and protocol-agnostic Phase 2 agent-loop driver interface
  (supporting direct model endpoints, `fizeau`'s encapsulated native engine
  `cmd/benchscore` / `fiz bench`, and AGP / `herdr` / `orca` / `omnigent`
  harnesses — zero dependency on legacy `fizeau` CLI wrappers).
- Direct export of 12-field `result-schema.md` records and empirical Quality +
  `Power` 1–10 calibrations to `fizeau`'s encapsulated model-selection and
  routing catalog (`modelcatalog` / `catalogdist`).

**Out of scope**:
- Inference server internals, model loading, or KV/prefix cache engines (`freehold`).
- Encapsulated model-selection/routing engine internals (`fizeau`: `modelcatalog`,
  `modeleligibility`, `routing`, `quota`, `routehealth`, `routingquality`,
  `catalogdist`), native agent-engine internals, or legacy agent wrappers.
- External agent harness internals (`herdr`, `orca`, `omnigent`, AGP runtimes)
  and multi-agent task/workflow orchestration (`erg`).

## Level 1: System Context (4-Repo Boundaries)

| Repo / System | Role & Boundary | Owns | Does NOT Own | Interface with `fizbench` |
|---------------|-----------------|------|--------------|---------------------------|
| **`freehold`** | Inference serving & runtime infrastructure | Model hosting (`ds4`, `QEngine`, `omlx`, `llama.cpp`), `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/props` | Benchmark suites, grading, or `Power` calibration | HTTP/SSE endpoints + `/props` host/card metadata |
| **`fizbench`** *(this repo)* | Capability, telemetry, and calibration harness | Vendored capability areas, transport adapters, `--thinking-style`, `--stream` TTFT/token capture, harness-agnostic Phase 2 runner interface, Quality + `Power` 1–10 aggregation, `result-schema.md` export | Model hosting (`freehold`), routing/selection engine (`fizeau`), external agent harnesses (`herdr`/`orca`/`omnigent`/AGP), workflow orchestration (`erg`) | Primary CLI/library & calibration exporter |
| **`fizeau`** | Encapsulated model-selection/routing engine & native engine | Encapsulated routing/selection (`modelcatalog`, `modeleligibility`, `routing`, `quota`, `routehealth`, `routingquality`, `catalogdist`) + encapsulated native engine (`cmd/benchscore` / `fiz bench`) | Endpoint micro-suites (`smoke`, `ds4-eval`, `longctx`) or legacy CLI wrapper coupling | Direct Quality + `Power` 1–10 export to `modelcatalog`/`catalogdist`; optional native engine via `cmd/benchscore`/`fiz bench` (`CONTRACT-003`) |
| **`erg`** *(+ `herdr` / `orca` / `omnigent` / AGP)* | Workflow orchestration & external agent harnesses | Task/experiment scheduling and harness-native agent execution | Inference serving (`freehold`), endpoint grading (`fizbench`), or routing engine (`fizeau`) | Invokes `fizbench` or runs as pluggable Phase 2 agent-loop harness emitting `CONTRACT-003` records |

```mermaid
graph LR
    Op["Operator / CI / erg"] -->|CLI / Python API| FB["fizbench (v0.3.0)"]
    FB -->|"HTTP/SSE: Chat, Responses, Messages, /props"| FH["freehold / Hosted APIs (OpenAI, Anthropic, ds4, QEngine, omlx, llama.cpp)"]
    FB -->|"pluggable Phase 2 driver (no legacy wrappers)"| AG["Agent Harnesses: fizeau native (fiz bench), AGP, herdr, orca, omnigent"]
    AG -->|"12-field result-schema.md JSON/JSONL"| FB
    FB -->|"empirical Quality + Power 1-10 calibration"| FZ["fizeau encapsulated routing catalog (modelcatalog / catalogdist)"]
```

## Level 2: Container Diagram (Inside `fizbench`)

| Container / Layer | Technology | Responsibilities | Communication |
|-------------------|------------|------------------|---------------|
| CLI & Orchestration | Python 3.10+ stdlib (`argparse`, `concurrent.futures`) | `fizbench`, `fizbench-probe`, `fizbench-report`, `fizbench-regrade`, `snapshot`, `submit-baseline`; back-compat `lucebench`/`luce-bench` aliases | Calls Runner, Areas, Normalize, Report |
| Transport & Runner | Python stdlib (`urllib.request`, `json`) | Non-streaming default + `--stream` SSE parser, TTFT/prefill/decode capture, `cached_read_tokens` + `reasoning_tokens` extraction, `--thinking-style` payload builder | HTTP/HTTPS to endpoints |
| Area Suites & Graders | Python stdlib + vendored JSON fixtures (`[forge]` optional `anthropic`) | Bounded suites (`smoke`, `ds4-eval`, `gsm8k`, `truthfulqa-mc1`, `hellaswag`, `code`/`code-exec`, `longctx`, `agent`, `agent_recorded`, `forge`) | Called by CLI/Orchestrator |
| `fizeau` & Harness Bridge *(Phase 2–3)* | Python stdlib (`subprocess`, `json`) | Agnostic Phase 2 agent-loop adapter (`fizeau` native `fiz bench`, AGP, `herdr`, `orca`, `omnigent`), 12-field `result-schema.md` export, direct Quality + `Power` 1–10 calibration to `fizeau` `modelcatalog` / `catalogdist` | Subprocess + JSON files (`CONTRACT-003`) |
| Schema, Normalize & Report | Python dataclasses + stdlib | Canonical schema v2, legacy/current unit normalization, host confounder checks, markdown/JSON reports | Reads/writes snapshot dirs |

## Level 3: Component & Module Boundaries

**Source Applicability**: Source project (`src/fizbench/` + `src/lucebench/` thin deprecation shim).

| Module | Responsibility / Owned Types | Public API | Allowed Dependencies | Forbidden Dependencies |
|--------|------------------------------|------------|----------------------|------------------------|
| `fizbench.runner` | Single-case HTTP/SSE transport, token detail extraction (`cached_read_tokens`, `reasoning_tokens`), client prefill/decode timing | `run_case`, `build_prompt` | `fizbench._thinking`, stdlib | `anthropic`, `fizbench.cli`, `fizbench.areas` |
| `fizbench._thinking` | Per-provider `--thinking-style` resolution (`auto\|openai\|anthropic\|qwen\|off`), prompt-token injection, post-run verifier | `resolve_thinking_style`, `maybe_inject_thinking_token`, `verify_thinking_control` | stdlib | `urllib`, `fizbench.cli` |
| `fizbench._preflight` | `/v1/models` resolution and `/props` probing | `_preflight`, `list_models`, `resolve_model` | `fizbench._display`, stdlib | `fizbench.areas` |
| `fizbench.cli` / `_orchestrate` / `snapshot` | Arg parsing, area dispatch, sweeps, snapshot capture (`host.json`, `props.json`, `config.json`) | `main`, `AREAS`, `resolve_sampling`, `write_sweep_summary` | `runner`, `_thinking`, `_preflight`, `areas`, `model_cards`, `hostinfo`, `levels` | Hard `anthropic` import at module top |
| `fizbench.areas.*` | Fixture loaders and deterministic graders (plus optional `forge` & `agent_recorded` runners) | `load_*_cases`, `grade_*_case`, `GRADER_VERSION` | `fizbench.grading`, stdlib (`anthropic` lazy in `forge` only until Phase 1B OpenAI transport) | `fizbench.cli` |
| `fizbench.schema` / `normalize` / `report` / `regrade` | `CanonicalResult`, `CanonicalRow`, `HostInfo`, unit normalization, regrade guardrails, markdown tables | `CanonicalResult`, `normalize_result`, `load_result`, `regrade_result`, `load_snapshot` | `fizbench._thinking`, stdlib | Network / `urllib` |
| `lucebench` *(shim)* | Back-compat import forwarding with `DeprecationWarning` | `__path__` forwarding to `fizbench` | `fizbench` | Own business logic |

**Integration Owners**:
- Endpoint HTTP/SSE wire format -> `fizbench.runner` & `fizbench._preflight`
- Provider thinking parameter formatting -> `fizbench._thinking`
- Calibration & harness bridge *(Phase 2–3)* -> dedicated `fizbench.agent_bridge` / `fizbench.calibration` module (governed by `CONTRACT-003`; zero coupling to legacy `fizeau` wrappers)

**Construction Policy**: Stdlib-first pure functions and dataclasses; optional SDKs (`anthropic`) imported lazily inside `[forge]` / `[judge]` code paths only.

**Boundary Check**: `uv run pytest && uv run ruff check src tests scripts && uv run ruff format --check src tests scripts`

## Data Flow

```mermaid
sequenceDiagram
    participant Op as Operator / fizeau / erg
    participant CLI as fizbench CLI
    participant Pre as _preflight + _thinking
    participant Run as runner.run_case
    participant Srv as Target Endpoint
    participant Grd as Area Grader + Report

    Op->>CLI: fizbench --areas code --thinking-style auto [--stream]
    CLI->>Pre: /v1/models + /props + resolve_card + resolve_thinking_style
    Pre-->>CLI: model, card, style (openai|anthropic|qwen|off)
    CLI->>Run: run_case(..., stream=bool, thinking_style=style)
    Run->>Srv: POST /v1/chat/completions (single style param)
    Srv-->>Run: JSON or SSE chunks + usage(prompt_tokens_details, completion_tokens_details, timings)
    Run-->>CLI: row (ttft_seconds, prefill_ms, decode_ms, cached_read_tokens, reasoning_tokens)
    CLI->>Grd: grade_case + verify_thinking_control + write JSON / _summary.md
```

## Quality Attributes

| Attribute | Target | Strategy | Verification |
|-----------|--------|----------|--------------|
| Zero core bloat | `dependencies = []` | Pure stdlib HTTP/SSE/JSON/stats; lazy optional `[forge]`/`[judge]` | Wheel inspection + `pyproject.toml` |
| Wire compatibility | Zero rejected unknown params on OpenAI/Anthropic/local | `--thinking-style` sends only the matching parameter | Unit tests per style (`test_runner.py`) |
| Telemetry fidelity | Capture `cached_read_tokens`, `reasoning_tokens`, TTFT | Normalize OpenAI, Anthropic, and local `timings` fields | Unit + mock-server e2e tests |
| Cost & comparability | Bounded runs + non-mixed `grader_version` | Tiered levels/profiles, non-pooled modes, `CONTRACT-002` | `test_normalize_and_regrade.py`, `test_report.py` |

## Decisions and Tradeoffs

| Decision | Status | Rationale | Follow-up |
|----------|--------|-----------|-----------|
| `ADR-001`: 4-repo boundaries (`freehold`, `fizbench`, `fizeau`, `erg`) | Accepted | Prevents duplicate server/agent-loop ownership | Maintain contracts at boundaries |
| `ADR-002`: `fizbench` <-> `fizeau` `cmd/benchscore` + 12-field export | Accepted | Keeps agent-loop inside `fizeau` while `fizbench` aggregates | Phase 2 implementation |
| `ADR-003`: Multi-axis empirical `Power` 1–10 calibration | Accepted | Grounds `models.yaml` routing tiers in measured performance | Phase 3 implementation |
| `ADR-004`: Stdlib-only core + `--thinking-style` + non-streaming default | Accepted | Avoids dependency bloat and provider 400 errors | Implemented in Phase 1A |
