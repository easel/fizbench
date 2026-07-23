---
ddx:
  id: FEAT-004
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: feature-registry
    - kind: informs
      target: US-004
    - kind: depends_on
      target: CONTRACT-002-result-envelope
---

# Feature Specification: FEAT-004 — Metrics honesty & regrade

**Feature ID**: FEAT-004  
**Status**: Specified (as-built)  
**Priority**: P0  
**Owner**: maintainers  
**Covered PRD Subsystem(s)**: Metrics honesty and regrade  
**Covered PRD Requirements**: FR-13, FR-14, FR-15  
**Cross-Subsystem Rationale**: None.

## Overview

Each area exposes a documented headline pass metric; diagnostic fields
are labeled so operators cannot mistake them for scores; regrade respects
`grader_version`.

## Ideal Future State

Two runs with the same harness + grader version + model + server config
yield comparable headline rates. Cache and near-miss fields never drive
ship/no-ship alone.

## Problem Statement

- **Current situation**: Operators misread `semantic_hint_rate` and dead `semantic_pass_rate`.
- **Pain points**: Bad ship decisions from diagnostic columns.
- **Desired outcome**: CONTRACT-002 classification + metrics.md discipline.

## Requirements

- **MET-01**. Each area exposes a documented headline pass metric suitable for regression under a named `grader_version`.
- **MET-02**. Diagnostic metrics (e.g. semantic_hint) are labeled so they cannot be mistaken for the headline score in summary output.
- **MET-03**. Operator can regrade stored results under current grader when schema allows without silently mixing incompatible grader versions.
- **MET-04**. Cache-speedup aggregates are experimental diagnostics only (PRD decision 2026-07-23).
- **MET-05**. New emits MUST NOT include always-zero `semantic_pass_rate`; normalize drops it on load.

### Non-Functional Requirements

- **Reliability**: Regrade CLI refuses mixed grader_version compares.
- **Documentation**: `docs/metrics.md` remains the prose companion to CONTRACT-002.

## User Stories

- [US-004 — Trust headline metrics only](../user-stories/US-004-headline-metrics.md)

## Edge Cases

- **Legacy result JSON**: normalize accepts legacy row keys.
- **pass_rate percent vs fraction**: consumers use normalize for cross-run compare.

## Success Metrics

- Zero resurrected always-zero semantic score fields in new runs.
- Documented headline vs diagnostic vocabulary.

## Constraints and Assumptions

- No real semantic judge plumbed today.
