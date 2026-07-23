---
ddx:
  id: FEAT-003
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: feature-registry
    - kind: informs
      target: US-003
    - kind: depends_on
      target: CONTRACT-001-cli
    - kind: depends_on
      target: CONTRACT-002-result-envelope
---

# Feature Specification: FEAT-003 — Progressive snapshots & reports

**Feature ID**: FEAT-003  
**Status**: Specified (as-built)  
**Priority**: P0  
**Owner**: maintainers  
**Covered PRD Subsystem(s)**: Progressive snapshots and reports; Library and automation (CLI gate)  
**Covered PRD Requirements**: FR-9, FR-10, FR-11, FR-12, FR-19  
**Cross-Subsystem Rationale**: Snapshot workflow unifies multi-area selection with report identity; still one capability (progressive gates).

## Overview

Operators run named progressive levels (level0–level3) or multi-area
sweeps and receive per-area JSON plus human summary with harness version
and optional host identity for cross-machine compare.

## Ideal Future State

After a server restart, `snapshot --level level1` is the standard health
gate; heavier levels are deliberate escalations. Snapshots are comparable
across machines via name + host metadata + version fields.

## Problem Statement

- **Current situation**: Full suites are too expensive every reboot; ad hoc multi-area lists drift.
- **Pain points**: Results without version/host identity mislead comparisons.
- **Desired outcome**: Stable level map (CONTRACT-001); envelopes (CONTRACT-002).

## Requirements

- **SNAP-01**. Operator can run `--level level0|level1|level2|level3` with area sets and caps defined in CONTRACT-001.
- **SNAP-02**. Completed runs write per-area structured results and `_summary.json` / `_summary.md`.
- **SNAP-03**. Every primary bench run identifies harness version on console and in result envelopes.
- **SNAP-04**. Snapshots can capture host and/or server config identity when available.
- **SNAP-05**. External automation can invoke CLI snapshot/area runs as a shell gate after `/health`.

### Non-Functional Requirements

- **Performance**: level0/smoke suitable for frequent gates; level3 may be long-running and includes agent_recorded.
- **Clarity**: level3 vs `--areas all` membership differences are documented (CONTRACT-001).

## User Stories

- [US-003 — Level1 snapshot after server change](../user-stories/US-003-level1-snapshot.md)

## Edge Cases

- **`--baselines` without level3**: refuse to run.
- **Unknown area inside level definition**: skip with warning (implementation).

## Success Metrics

- level1 usable as post-change health gate (PRD).
- Snapshot dirs contain `_summary.md` scannable in under a minute.

## Constraints and Assumptions

- Single-GPU local servers should keep `--parallel` at 1.
