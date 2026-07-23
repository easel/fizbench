---
ddx:
  id: US-003
  links:
    - kind: informed_by
      target: FEAT-003
    - kind: informed_by
      target: prd
    - kind: depends_on
      target: CONTRACT-001-cli
    - kind: depends_on
      target: CONTRACT-002-result-envelope
---

# US-003: Level1 snapshot after a server change

**Feature**: FEAT-003 — Progressive snapshots & reports  
**Feature Requirements**: SNAP-01, SNAP-02, SNAP-03  
**PRD Requirements**: FR-9, FR-10, FR-11, FR-19  
**Priority**: P0  
**Status**: Approved (as-built)

## Story

**As a** lab operator  
**I want** to capture a level1 snapshot after a server or config change  
**So that** I get a progressive multi-area gate with a named report directory I can compare later

## Context

lucebox-class workflows wait on `/health` then run `snapshot --level level1`.
This is the primary post-change health gate.

## Walkthrough

1. User confirms server health on base URL.
2. User runs `lucebench snapshot --level level1 --base-url … --name post-change`.
3. System runs level1 area set with caps (CONTRACT-001).
4. System writes `<out-dir>/<name>/` with per-area JSON, `_summary.json`, `_summary.md`, and version identity.

## Acceptance Criteria

- [ ] **US-003-AC1** — Given a reachable server, when the user runs `snapshot --level level1`, then areas smoke, code, gsm8k, agent, longctx run with the caps in CONTRACT-001.
- [ ] **US-003-AC2** — Given a completed level1 snapshot, when the snapshot directory is listed, then `_summary.json` and `_summary.md` exist with `lucebench_version` present per CONTRACT-002.
- [ ] **US-003-AC3** — Given shell automation, when the snapshot CLI is invoked after a health check, then a non-zero exit indicates harness/server failure modes suitable for gating.

## Edge Cases

- **level3 includes agent_recorded**: distinct from `--areas all`.
- **`--baselines`**: requires level3.

## Test Scenarios

| Scenario | AC ID | Input / State | Action | Expected Result |
|----------|-------|---------------|--------|-----------------|
| Level map | US-003-AC1 | mock server | snapshot level1 | capped areas run |
| Envelope | US-003-AC2 | completed dir | read summary | version + areas array |
| Gate | US-003-AC3 | dead server | snapshot | non-zero |

## Dependencies

- **Feature Spec**: FEAT-003  
- **PRD**: FR-9..11, FR-19  
- **External**: CONTRACT-001, CONTRACT-002

## Out of Scope

- Baseline repo PR workflow; fizeau import.
