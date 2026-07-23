---
ddx:
  id: US-001
  links:
    - kind: informed_by
      target: FEAT-001
    - kind: informed_by
      target: prd
    - kind: depends_on
      target: CONTRACT-001-cli
---

# US-001: Smoke against a base URL

**Feature**: FEAT-001 — Endpoint targeting & preflight  
**Feature Requirements**: TGT-01, TGT-02, TGT-04  
**PRD Requirements**: FR-1, FR-2, FR-5  
**Priority**: P0  
**Status**: Approved (as-built)

## Story

**As a** server engineer  
**I want** to run the default smoke suite against my chat base URL  
**So that** I know the endpoint is alive and answering before I invest in heavier areas

## Context

After restarting an inference server, the engineer needs a ≤30s check that
chat completions work. This story exercises targeting + default smoke without
requiring area names.

## Walkthrough

1. User starts a healthy OpenAI-compatible server on a local port.
2. User runs `lucebench --base-url http://127.0.0.1:8000` (no `--areas`).
3. System prints version banner, runs preflight, resolves model if needed.
4. System runs three smoke cases and reports pass/fail with non-zero exit only on harness/server failure modes.

## Acceptance Criteria

- [ ] **US-001-AC1** — Given a healthy OpenAI-compatible server, when the user runs the primary CLI with only `--base-url`, then the harness runs the `smoke` area and exits 0 with results.
- [ ] **US-001-AC2** — Given an unreachable base URL and default preflight, when the user runs the CLI, then the harness fails in preflight without attempting the full multi-case timeout loop.
- [ ] **US-001-AC3** — Given any successful primary bench invoke, when stdout is inspected, then the first line matches the version banner form in CONTRACT-001.

## Edge Cases

- **Multiple models exposed**: user may need explicit `--model` (TGT-02 fallback).
- **`--no-preflight`**: intentional skip for chaos tests.

## Test Scenarios

| Scenario | AC ID | Input / State | Action | Expected Result |
|----------|-------|---------------|--------|-----------------|
| Happy path | US-001-AC1 | mock/live healthy server | CLI default smoke | exit 0, smoke results |
| Dead port | US-001-AC2 | nothing listening | CLI default | preflight fail, fast |
| Banner | US-001-AC3 | any run | inspect stdout | `[lucebench] v…` first line |

## Dependencies

- **Feature Spec**: FEAT-001  
- **PRD**: FR-1, FR-2, FR-5  
- **External**: CONTRACT-001

## Out of Scope

- Multi-area sweeps; agent_recorded; PyPI install path (US-005).
