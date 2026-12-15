---
ddx:
  id: ADR-001
  authoring:
    home: repo
  links:
    - kind: informed_by
      target: product-vision
    - kind: informed_by
      target: prd
    - kind: informs
      target: architecture
---

# ADR-001: Clean Four-Repo & Routing/Harness Boundaries (`freehold`, `fizbench`, `fizeau`, `erg`)

## Problem

As benchmarking expands from single-turn endpoint checks to multi-file agent
loops, multi-provider calibration (Quality + `Power` 1–10), and orchestrated
experiments, responsibilities risk overlapping across four sibling repositories:
`freehold`, `fizbench`, `fizeau`, and `erg` — and with legacy `fizeau` agent
wrappers that are being deprecated in favor of `herdr`, `orca`, `omnigent`, and
AGP-compatible harnesses.

## Decision

We will enforce strict separation of responsibilities across the ecosystem:

1. **`freehold`**: Owns model serving, inference runtimes (`ds4`, `QEngine`,
   `omlx`, `llama.cpp`), gateway routing, KV/prefix cache engines, and `/props`
   server introspection.
2. **`fizbench`** *(this repo)*: Owns endpoint capability suites (`smoke`,
   `ds4-eval`, `code`/`code-exec`, `longctx`, `agent`, `agent_recorded`,
   `forge`), provider/transport adapters, wire telemetry (`--stream`,
   `cached_read_tokens`, `reasoning_tokens`), `--thinking-style` controls,
   a harness-/protocol-agnostic Phase 2 agent-loop interface, and empirical
   Quality + `Power` 1–10 calibration export directly to `fizeau`'s
   encapsulated routing catalog (`modelcatalog` / `catalogdist`).
3. **`fizeau`**: Encapsulates its model-selection and routing engine
   (`modelcatalog`, `modeleligibility`, `routing`, `quota`, `routehealth`,
   `routingquality`, `catalogdist`) away from both its native execution engine
   (`cmd/benchscore` / `fiz bench`) and legacy agent wrappers. `fizbench`
   consumes/exports against the routing catalog and optionally drives the
   encapsulated native engine, with **zero dependency on `fizeau` agent
   wrappers**.
4. **`erg`** *(alongside `herdr`, `orca`, `omnigent`, AGP harnesses)*: Owns
   workflow orchestration and external agent-harness execution, invoking
   `fizbench` or plugging into Phase 2 via `CONTRACT-003`.

## Why We Chose This

### Over coupling `fizbench` to legacy `fizeau` CLI agent wrappers
`fizeau` is deprecating/removing legacy agent wrappers now that `herdr`, `orca`,
`omnigent`, and AGP-compatible harnesses exist, while tightening around its
encapsulated routing engine and native execution engine. Keeping `fizbench`
zero-coupled from legacy wrappers prevents churn and preserves true
agent-/harness-agnosticism.

### Over absorbing `fizeau`'s routing engine or agent harnesses into `fizbench`
Keeping `modelcatalog` / `routing` inside `fizeau` and agent loops inside
pluggable harnesses keeps `fizbench` focused, stdlib-only, and usable as an
objective calibration authority across any runner.

## Consequences

**Good**: Clean boundary (`freehold` <- `fizbench` <-> pluggable harnesses &
`fizeau` `modelcatalog`/`catalogdist` <- `erg`); zero legacy wrapper coupling.

**Trade-offs**: Requires explicit interface contracts (`CONTRACT-003`) for both
harness-agnostic Phase 2 runs and `modelcatalog` / `catalogdist` calibration
exports.

**Drift signals to watch**: Importing or shelling out to legacy `fizeau` agent
wrappers, duplicating `modeleligibility` / `routing` logic in `fizbench`, or
hardcoding a single agent harness protocol in Phase 2.
