---
ddx:
  id: FEAT-008
  authoring:
    home: repo
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: feature-registry
    - kind: informed_by
      target: roadmap
    - kind: depends_on
      target: ADR-002-fizeau-benchscore-contract
    - kind: depends_on
      target: ADR-003-empirical-power-calibration
    - kind: depends_on
      target: CONTRACT-003-fizeau-benchscore-export
---

# Feature Specification: FEAT-008 — Harness-Agnostic Agent-Loop Driver & `fizeau` Routing Catalog Calibration (Phases 2–4)

**Feature ID**: FEAT-008  
**Priority**: P1 (Phases 2–4)  
**Owner**: `fizbench` + `fizeau` maintainers  
**Covered PRD Subsystem(s)**: Hard Evaluation Areas (Phases 1B–2); Cost Control, Export, and `Power` Calibration  
**Covered PRD Requirements**: FR-11, FR-12, FR-13  
**Cross-Subsystem Rationale**: Bridges `fizbench` endpoint sweeps, harness-agnostic agent-loop runs (`fizeau` native `cmd/benchscore` / `fiz bench`, AGP, `herdr`, `orca`, `omnigent`), tiered budgets, and direct empirical Quality + `Power` 1–10 export to `fizeau`'s encapsulated routing catalog (`modelcatalog` / `catalogdist`) via `CONTRACT-003`.

## Overview

Phase 2 provides a pluggable, **agent-, harness-, and protocol-agnostic**
agent-loop runner interface supporting direct model endpoints, `fizeau`'s
encapsulated native execution engine (`cmd/benchscore` / `fiz bench`), and
AGP / `herdr` / `orca` / `omnigent` harnesses — with zero coupling to legacy
`fizeau` CLI agent wrappers. Phase 3–4 add tiered quick/full budget profiles,
resumable/cached runs, and direct export of empirical Quality + `Power` (1–10)
calibrations (via 12-field `result-schema.md` records) into `fizeau`'s
encapsulated model-selection/routing engine (`modelcatalog` / `catalogdist`).

## Planned Capabilities

### Phase 2: Harness-Agnostic Agent-Loop Integration
- Define a pluggable agent-loop adapter interface supporting:
  1. Direct model endpoints (`/v1/chat/completions`, `/v1/responses`, `/v1/messages`)
  2. `fizeau`'s encapsulated native engine (`cmd/benchscore` / `fiz bench`)
  3. AGP-compatible harnesses, `herdr`, `orca`, and `omnigent`
- Never couple to legacy `fizeau` CLI agent wrappers (deprecated/outside boundary).
- Ingest normalized 12-field `result-schema.md` records alongside `fizbench`
  native area results.

### Phase 3: Budgets, Resumable Runs & Direct `fizeau` Routing Catalog Calibration
- **Quick / Full profiles**: Bounded cost/wall profiles (`quick` for fast PR
  gates; `full` for release/model calibration) with resumable per-case cache keys.
- **Multi-axis empirical Quality + `Power` 1–10**: Aggregate normalized scores
  across `reasoning` (`ds4-eval`), `coding` (`code-exec`), `long_context`
  (`longctx` 32k–256k), `tool_use` (`forge`), and `agent_loop` (native `fiz bench`,
  AGP, `herdr`, `orca`, `omnigent`) into a calibrated 1–10 `Power` score and
  per-axis Quality breakdown, plus latency/cache efficiency (`ttft_seconds`,
  `decode_tokens_per_sec`, `cached_read_tokens`).
- **Direct routing-catalog export**: Export calibration records directly to
  `fizeau`'s encapsulated model-selection and routing catalog (`modelcatalog` /
  `catalogdist` / `models.yaml`) with zero dependency on agent wrappers.

### Phase 4: Multi-Provider Matrix
- Comparable calibration runs across OpenAI Chat/Responses, Anthropic Messages,
  and local `freehold` servers (`ds4`, `QEngine`, `omlx`, `llama.cpp`).
