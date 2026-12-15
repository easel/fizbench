---
ddx:
  id: FEAT-001
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: feature-registry
    - kind: informs
      target: US-001
    - kind: depends_on
      target: CONTRACT-001-cli
---

# Feature Specification: FEAT-001 — Endpoint targeting & preflight

**Feature ID**: FEAT-001  
**Status**: Specified (as-built)  
**Priority**: P0  
**Owner**: maintainers  
**Covered PRD Subsystem(s)**: Endpoint targeting and preflight  
**Covered PRD Requirements**: FR-1, FR-2, FR-3, FR-4  
**Cross-Subsystem Rationale**: None — single subsystem.

## Overview

Operators point `fizbench` at any OpenAI-compatible, Anthropic-compatible,
or local inference server base URL, supply optional gateway auth, resolve model
id when possible, and get a fast preflight failure instead of burning timeouts
on a dead port.

## Ideal Future State

A server engineer pastes one base URL and either gets a clear preflight
diagnostic in under a second or proceeds into evaluation with a resolved
model and known server shape (`/props` vs generic).

## Problem Statement

- **Current situation**: Ad hoc curls do not standardize auth, model
  resolution, or fail-fast reachability.
- **Pain points**: Typo'd URLs waste minutes; multi-model gateways need
  explicit model choice.
- **Desired outcome**: FR-1..4 acceptance sketches pass; CONTRACT-001 targeting flags stable.

## Requirements

#### Targeting

- **TGT-01**. Operator can set base URL via `--base-url` / `--url` without embedding server process management.
- **TGT-02**. When `--model` is the default sentinel, harness resolves a single model from `/v1/models` when available.
- **TGT-03**. Operator can pass `--auth-env NAME` to attach a bearer token from the environment.
- **TGT-04**. Preflight reports reachability and distinguishes lucebox-like `/props` presence from generic servers unless `--no-preflight`.
- **TGT-05**. `--list-models` prints model ids in a machine-readable form and exits without a full run.

### Non-Functional Requirements

- **Performance**: Preflight failure on connection refused in well under 1s typical LAN.
- **Security**: Tokens only from env var names supplied by operator; no token logging in banner.
- **Reliability**: Fail-fast multi-area abort on connection errors by default.

## User Stories

- [US-001 — Smoke against a base URL](../user-stories/US-001-smoke-against-base-url.md)

## Edge Cases and Error Handling

- **Zero or multiple models with default model**: fall back to literal `default` (often 404) — operator must pass `--model`.
- **Empty auth env**: documented behavior via resolve helper (ignore vs error per call site).

## Success Metrics

- Default smoke against healthy local server ≤30s wall (PRD KPI).
- Preflight connection errors do not start full area case loops.

## Constraints and Assumptions

- Endpoint speaks OpenAI-compatible chat completions for primary areas.
- Normative flags: CONTRACT-001.
