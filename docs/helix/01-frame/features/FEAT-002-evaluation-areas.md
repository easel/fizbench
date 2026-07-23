---
ddx:
  id: FEAT-002
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: feature-registry
    - kind: informs
      target: US-002
    - kind: depends_on
      target: CONTRACT-001-cli
---

# Feature Specification: FEAT-002 — Vendored evaluation areas

**Feature ID**: FEAT-002  
**Status**: Specified (as-built)  
**Priority**: P0  
**Owner**: maintainers  
**Covered PRD Subsystem(s)**: Evaluation areas and fixtures  
**Covered PRD Requirements**: FR-5, FR-6, FR-7, FR-8  
**Cross-Subsystem Rationale**: None.

## Overview

Ship a bounded multi-area capability suite with fixtures inside the wheel
so evaluation does not hard-gate on external dataset downloads.

## Ideal Future State

Operator selects smoke, a named area, or the standard `all` set and gets
graded results without cloning datasets or the monorepo.

## Problem Statement

- **Current situation**: Research harnesses require heavy setup and task config.
- **Pain points**: Server ops need a fixed, vendored suite for regression.
- **Desired outcome**: ≥10 named areas runnable from install; fixtures in wheel.

## Requirements

- **AREA-01**. Default area when none selected is `smoke` (fast sanity).
- **AREA-02**. Package provides bounded areas covering MCQA/math, code, long-context, agent shape, multi-turn recorded agent, and forge-style tools (shipped set in README).
- **AREA-03**. Fixtures for shipped areas are available from the installed package without external download as a hard gate.
- **AREA-04**. Operator can select one area, a comma list, or `all` per CONTRACT-001 membership (agent_recorded opt-in).
- **AREA-05**. Operator can limit cases via `--questions` / `--case-id` / filters.

### Non-Functional Requirements

- **Reliability**: Wheel CI asserts key fixtures and model cards are packaged.
- **Scope**: Do not absorb full lm-eval task zoo (competitive avoid list).

## User Stories

- [US-002 — Run a named area](../user-stories/US-002-run-named-area.md)

## Edge Cases

- **Unknown area name**: argparse error with valid list.
- **forge import on older Python**: must remain importable on 3.10+ (v0.3.1 fix).

## Success Metrics

- Ten areas documented and runnable on 3.10–3.13 CI matrix.
- Wheel content check green on every tag.

## Constraints and Assumptions

- Upstream fixture licenses retained in NOTICE.
