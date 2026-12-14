---
ddx:
  id: CONTRACT-003-fizeau-benchscore-export
  links:
    - kind: informed_by
      target: architecture
    - kind: informed_by
      target: ADR-001
    - kind: informed_by
      target: ADR-002
    - kind: informed_by
      target: ADR-003
    - kind: enables
      target: FEAT-008
---

# Contract: Harness-Agnostic Agent-Loop Interface, 12-Field `result-schema.md` Export & `fizeau` `modelcatalog` Calibration (v1)

**Contract ID**: CONTRACT-003  
**Type**: Interface + Schema  
**Version**: v1  
**Status**: Proposed (Phase 2–3 interface specification)  
**Related**: PRD FR-11, FR-13; `ADR-001`; `ADR-002`; `ADR-003`; `FEAT-008`

## Purpose

Define the boundary contract between `fizbench`, pluggable Phase 2 agent-loop
harnesses, and `fizeau`'s encapsulated routing catalog (`modelcatalog` /
`catalogdist`):
1. Keep `fizbench`'s Phase 2 agent-loop interface **agent-, harness-, and
   protocol-agnostic** — supporting direct model endpoints, `fizeau`'s
   encapsulated native engine (`cmd/benchscore` / `fiz bench`), and AGP /
   `herdr` / `orca` / `omnigent` harnesses, with **zero dependency on legacy
   `fizeau` CLI agent wrappers**.
2. Exchange normalized 12-field `result-schema.md` records.
3. Export empirical **Quality + `Power` (`1–10`)** calibrations directly to
   `fizeau`'s encapsulated model-selection and routing catalog (`modelcatalog` /
   `catalogdist` / `models.yaml`).

## Scope and Boundaries

- **In scope**: Pluggable Phase 2 driver contract; 12-field `result-schema.md`
  JSON/JSONL record shape; direct empirical Quality + `Power` 1–10 calibration
  export envelope for `fizeau` `modelcatalog` / `catalogdist`.
- **Out of scope**: Legacy `fizeau` CLI agent wrappers (explicitly excluded);
  internal `fizeau` Go packages (`modeleligibility`, `routing`, `quota`,
  `routehealth`, `routingquality`); `freehold` server management.

## Normative Surface

### 1. Harness-Agnostic Phase 2 Driver Contract

`fizbench` drives Phase 2 agent-loop evaluations through pluggable harness
adapters (`direct`, `fizeau-native` via `cmd/benchscore`/`fiz bench`, `agp`,
`herdr`, `orca`, `omnigent`) using explicit endpoint, model, budget, and output
inputs:

| Parameter | Required | Semantics |
|-----------|----------|-----------|
| `--harness` | no | `direct` \| `fizeau-native` \| `agp` \| `herdr` \| `orca` \| `omnigent` |
| `--base-url` / endpoint | yes | OpenAI / Anthropic / local endpoint URL |
| `--model` | yes | Model identifier to evaluate |
| `--suite` / profile | no | `quick` \| `full` or named task set |
| `--out` | yes | Output path for 12-field `result-schema.md` JSON/JSONL records |
| `--timeout` / budget | no | Wall/token/cost cap per task or run |

Adapters MUST NOT import, invoke, or assume legacy `fizeau` agent wrappers.

### 2. 12-Field `result-schema.md` Export Record

Every exported record (emitted by `fizbench` or ingested from a Phase 2 harness)
MUST contain these 12 canonical top-level fields:

| # | Field | Type | Rules | Notes |
|---|-------|------|-------|-------|
| 1 | `schema_version` | string | `"result-schema/v1"` | Schema identifier |
| 2 | `run_id` | string | Non-empty unique run/snapshot ID | |
| 3 | `timestamp` | string | ISO-8601 UTC timestamp | e.g. `2026-12-14T17:00:00Z` |
| 4 | `harness` | string | `"fizbench"` \| `"fizeau-native"` \| `"agp"` \| `"herdr"` \| `"orca"` \| `"omnigent"` | Producer/harness identity |
| 5 | `harness_version` | string | Package/binary version (e.g. `"0.3.0"`) | |
| 6 | `area` | string | Area/suite name (`ds4-eval`, `code-exec`, `longctx`, `forge`, `agent-loop`, …) | |
| 7 | `model` | string | Normalized/target model ID | |
| 8 | `endpoint` | string | Base URL or provider identifier | |
| 9 | `score` | object | `{passed: int, total: int, pass_rate: float}` | `pass_rate` in `[0.0, 1.0]` |
| 10 | `timing` | object | `{wall_seconds: float, ttft_ms: float\|null, prefill_ms: float\|null, decode_ms: float\|null, decode_tokens_per_sec: float\|null}` | `null` when unavailable |
| 11 | `tokens` | object | `{prompt_tokens: int\|null, completion_tokens: int\|null, cached_read_tokens: int\|null, reasoning_tokens: int\|null}` | Preserves cache & reasoning telemetry |
| 12 | `metadata` | object | `{grader_version: string, thinking_style: string, think: bool, quant: string\|null, host: object\|null, axes: object\|null}` | Config provenance |

### 3. Direct Export to `fizeau` Routing Catalog (`modelcatalog` / `catalogdist`)

When `fizbench` exports empirical calibration data directly to `fizeau`'s
encapsulated model-selection/routing catalog (`modelcatalog` / `catalogdist`),
each model calibration record carries:

| Field | Type | Rules |
|-------|------|-------|
| `model` | string | Target model ID |
| `quality` | number | Empirical composite Quality score in `[0.0, 1.0]` |
| `power` | number | Calibrated `Power` in `[1.0, 10.0]` |
| `axes` | object | `{reasoning, coding, long_context, tool_use, agent_loop}` — each `float \| null` in `[0.0, 1.0]` |
| `axis_coverage` | string | e.g. `"5/5"` (missing axes MUST stay `null`, never fabricated) |
| `mode` | object | `{think: bool, thinking_style: string, quant: string \| null, harness: string \| null}` |
| `telemetry` | object | `{ttft_p50_ms, decode_tps_p50, cache_hit_rate, reasoning_token_share}` |
| `evidence_run_ids` | array[string] | `run_id` values backing this calibration |

## Compatibility & Error Semantics

- Missing optional numeric telemetry (`ttft_ms`, `cached_read_tokens`, `reasoning_tokens`) MUST serialize as `null`, never `0` (distinguishes "unreported" from "measured zero").
- Calibration MUST refuse to pool rows with mismatched `grader_version` or mismatched `think` modes (`ADR-003`).
- Calibration export targets `fizeau`'s encapsulated routing catalog (`modelcatalog` / `catalogdist`) directly and MUST NOT depend on `fizeau` agent wrappers.
