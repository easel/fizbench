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
**Status**: Specified (Built / Deploy blocked on PyPI)  
**Priority**: P0  
**Owner**: maintainers  
**Covered PRD Subsystem(s)**: Packaging and compatibility  
**Covered PRD Requirements**: FR-25, FR-26; P2 public PyPI  
**Cross-Subsystem Rationale**: None.

## Overview

Package installs on Python 3.10–3.13 with documented entry points; the
wheel includes fixtures and model cards. Vision KPI requires
`uvx lucebench` without cloning once PyPI trusted publishing works.

## Ideal Future State

Any engineer runs `uvx lucebench --base-url …` against a release version
from PyPI; git pins remain for unreleased commits.

## Problem Statement

- **Current situation**: Tags and CI publish job exist; PyPI returns 404
  (`invalid-publisher` — pending publisher not configured).
- **Pain points**: README previously claimed bare `uvx` without a live package.
- **Desired outcome**: Runbook completed; PyPI 200; README primary path flips.

## Requirements

- **PKG-01**. Package installs on Python 3.10–3.13 with entry points for main bench, probe, and regrade.
- **PKG-02**. Wheel contents include fixtures and bundled model cards required for shipped areas.
- **PKG-03**. Version derives from git tags via hatch-vcs; banner shows installed version.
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
