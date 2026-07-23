---
ddx:
  id: US-002
  links:
    - kind: informed_by
      target: FEAT-002
    - kind: informed_by
      target: prd
    - kind: depends_on
      target: CONTRACT-001-cli
---

# US-002: Run a named evaluation area

**Feature**: FEAT-002 — Vendored evaluation areas  
**Feature Requirements**: AREA-02, AREA-03, AREA-04  
**PRD Requirements**: FR-6, FR-7, FR-8  
**Priority**: P0  
**Status**: Approved (as-built)

## Story

**As a** server engineer  
**I want** to run a single named area with vendored fixtures  
**So that** I can isolate a capability regression without standing up a research eval platform

## Context

When code or long-context regressions are suspected, engineers need one-area
runs with fixtures that ship in the package.

## Walkthrough

1. User installs lucebench (git pin or PyPI).
2. User runs `lucebench --areas code --base-url …` (or gsm8k, longctx, …).
3. System loads vendored cases from the package, runs and grades them.
4. User inspects pass rate and optional `--json-out`.

## Acceptance Criteria

- [ ] **US-002-AC1** — Given an installed package, when the user runs `--areas <valid-name>` against a mock or live server, then fixtures load without external dataset download.
- [ ] **US-002-AC2** — Given `--areas all`, when the run starts, then `agent_recorded` is not in the area list (CONTRACT-001).
- [ ] **US-002-AC3** — Given an unknown area name, when the user runs the CLI, then the process errors with a valid-name list and does not start cases.

## Edge Cases

- **`--areas agent_recorded`**: allowed explicitly; may require judge config.
- **`--questions N`**: limits cases after filters.

## Test Scenarios

| Scenario | AC ID | Input / State | Action | Expected Result |
|----------|-------|---------------|--------|-----------------|
| Vendored load | US-002-AC1 | wheel/editable install | `--areas code` | cases load offline |
| all policy | US-002-AC2 | any | `--areas all` | no agent_recorded |
| bad name | US-002-AC3 | `--areas not-an-area` | parse | argparse error |

## Dependencies

- **Feature Spec**: FEAT-002  
- **PRD**: FR-6..8  
- **External**: CONTRACT-001

## Out of Scope

- Snapshot levels (US-003); metrics vocabulary (US-004).
