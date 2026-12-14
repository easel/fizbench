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

# Feature Specification: FEAT-008 — `fizeau` Agent-Loop Driver & Empirical `Power` Calibration (Phases 2–4)

**Feature ID**: FEAT-008  
**Priority**: P1 (Phases 2–4)  
**Owner**: `fizbench` + `fizeau` maintainers  
**Covered PRD Subsystem(s)**: Hard Evaluation Areas (Phases 1B–2); Cost Control, Export, and `Power` Calibration  
**Covered PRD Requirements**: FR-11, FR-12, FR-13  
**Cross-Subsystem Rationale**: Bridges `fizbench` endpoint sweeps, `fizeau` `cmd/benchscore`/`fiz bench` agent-loop runs, tiered budgets, and `models.yaml` `Power` 1–10 calibration via one shared contract (`CONTRACT-003`).

## Overview

Phase 2 integrates `fizeau`'s `cmd/benchscore` / `fiz bench` multi-file agent
loop runner as a pluggable driver invoked by `fizbench`. Phase 3–4 add tiered
quick/full budget profiles, resumable/cached runs, and multi-axis empirical
`Power` (1–10) calibration exported in the 12-field `result-schema.md` format
to update `fizeau` `models.yaml`.

## Planned Capabilities

### Phase 2: `fizeau` Agent-Loop Integration
- Invoke `fiz bench` / `cmd/benchscore` via a clean subprocess/JSON adapter with
  explicit endpoint URL, model id, thinking-style, and wall/token budgets.
- Ingest `fizeau` 12-field `result-schema.md` records alongside `fizbench`
  native area results.

### Phase 3: Budgets, Resumable Runs & `Power` 1–10 Calibration
- **Quick / Full profiles**: Bounded cost/wall profiles (`quick` for fast PR
  gates; `full` for release/model calibration) with resumable per-case cache keys.
- **Multi-axis empirical `Power` 1–10**: Aggregate normalized scores across
  `reasoning` (`ds4-eval`), `coding` (`code-exec`), `long_context` (`longctx`
  32k–256k), `tool_use` (`forge`), and `agent_loop` (`fiz bench`) into a
  calibrated 1–10 `Power` score and per-axis breakdown, plus latency/cache
  efficiency (`ttft_seconds`, `decode_tokens_per_sec`, `cached_read_tokens`).
- Export calibration records matching `CONTRACT-003` for `fizeau` `models.yaml`.

### Phase 4: Multi-Provider Matrix
- Comparable calibration runs across OpenAI Chat/Responses, Anthropic Messages,
  and local `freehold` servers (`ds4`, `QEngine`, `omlx`, `llama.cpp`).
