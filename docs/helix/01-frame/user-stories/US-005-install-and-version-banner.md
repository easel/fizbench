---
ddx:
  id: US-005
  links:
    - kind: informed_by
      target: FEAT-005
    - kind: informed_by
      target: prd
    - kind: depends_on
      target: runbook-pypi-trusted-publishing
---

# US-005: Install and see version banner

**Feature**: FEAT-005 — Packaging & install surface  
**Feature Requirements**: PKG-01, PKG-03, PKG-05  
**PRD Requirements**: FR-25, FR-26  
**Priority**: P0  
**Status**: Review (git path green; PyPI blocked)

## Story

**As a** lab operator  
**I want** to install lucebench without cloning lucebox-hub and see which version is running  
**So that** I can reproduce capability runs across machines with a known harness version

## Context

Vision KPI is `uvx lucebench` without clone. Until PyPI trusted publishing
is configured, git tag pins are the honest path.

## Walkthrough

1. User installs via documented primary method (git pin today; PyPI after runbook).
2. User runs `lucebench --version` or a smoke invoke.
3. System shows package version; smoke invoke prints banner as first line.
4. User confirms fixtures are present by completing smoke without dataset download.

## Acceptance Criteria

- [ ] **US-005-AC1** — Given the documented install path in README, when the user installs and runs `--version`, then a version string is printed without requiring a monorepo checkout.
- [ ] **US-005-AC2** — Given a primary bench run, when stdout is read, then the first line is the CONTRACT-001 version banner.
- [ ] **US-005-AC3** — Given a built wheel, when contents are inspected (CI), then key fixtures and model cards are present (FR-26).
- [ ] **US-005-AC4** — Given PyPI trusted publisher configured per runbook, when a `v*` tag is pushed and CI is green, then `lucebench` is installable from PyPI at that version.

## Edge Cases

- **Stale uvx cache**: banner exposes old version — re-run with refresh.
- **invalid-publisher**: tag publish fails until runbook step 1 done.

## Test Scenarios

| Scenario | AC ID | Input / State | Action | Expected Result |
|----------|-------|---------------|--------|-----------------|
| Git install | US-005-AC1 | network | uvx --from git+…@v0.3.2 --version | version prints |
| Banner | US-005-AC2 | installed | smoke run | first line version |
| Wheel | US-005-AC3 | CI | wheel zip assert | fixtures present |
| PyPI | US-005-AC4 | publisher live | tag push | pypi.org 200 |

## Dependencies

- **Feature Spec**: FEAT-005  
- **PRD**: FR-25..26  
- **External**: runbook-pypi-trusted-publishing

## Out of Scope

- Baselines repo publishing.
