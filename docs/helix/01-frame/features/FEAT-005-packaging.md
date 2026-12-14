---
ddx:
  id: FEAT-005
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: feature-registry
    - kind: informs
      target: US-005
    - kind: depends_on
      target: runbook-pypi-trusted-publishing
---

# Feature Specification: FEAT-005 — Packaging & install surface

**Feature ID**: FEAT-005  
**Status**: In Build (`fizbench` v0.3.0)  
**Priority**: P0  
**Owner**: maintainers  
**Covered PRD Subsystem(s)**: Package Identity & Runtime Footprint  
**Covered PRD Requirements**: FR-1, FR-2  
**Cross-Subsystem Rationale**: None.

## Overview

Package `fizbench` (`v0.3.0`) installs on Python 3.10–3.13 with stdlib-only
core runtime (`dependencies = []`), primary entry points (`fizbench`,
`fizbench-probe`, `fizbench-report`, `fizbench-regrade`), backwards-compatibility
aliases (`lucebench`, `luce-bench`, …), and bundled fixtures + model cards.

## Ideal Future State

Any engineer runs `uvx fizbench --base-url …` with zero heavy runtime dependencies
while existing scripts using `lucebench` / `luce-bench` continue working via thin
deprecation shims.

## Problem Statement

- **Current situation**: Tags and CI publish job exist; PyPI returns 404
  (`invalid-publisher` — pending publisher not configured).
- **Pain points**: README previously claimed bare `uvx` without a live package.
- **Desired outcome**: Runbook completed; PyPI 200; README primary path flips.

## Requirements

- **PKG-01**. Package installs on Python 3.10–3.13 with `dependencies = []` (stdlib-only core; optional `[forge]`/`[judge]`) and primary entry points (`fizbench`, `fizbench-probe`, `fizbench-report`, `fizbench-regrade`) plus `lucebench`/`luce-bench` back-compat aliases.
- **PKG-02**. Wheel contents include fixtures, bundled model cards, and the thin `lucebench` deprecation shim.
- **PKG-03**. Package version is `0.3.0` (`pyproject.toml`); banner prints `[fizbench] v<version>`.
- **PKG-04**. CI publishes to PyPI on `v*` tags via trusted publishing once publisher is configured (runbook).
- **PKG-05**. Until PyPI is live, public docs MUST document git pin as primary install (honesty).

### Non-Functional Requirements

- **Reliability**: Tag CI must stay green on ruff/pytest/wheel checks before publish.
- **Security**: Trusted publishing only (no long-lived tokens in repo).

## User Stories

- [US-005 — Install and see version banner](../user-stories/US-005-install-and-version-banner.md)

## Edge Cases

- **Pending publisher mismatch**: environment name must be `pypi`; workflow file `ci.yml`.
- **Stale uvx cache**: version banner surfaces mismatch.

## Success Metrics

- `https://pypi.org/p/lucebench` serves current tag.
- CI matrix green on 3.10–3.13.

## Constraints and Assumptions

- Human must configure PyPI pending publisher (runbook).
