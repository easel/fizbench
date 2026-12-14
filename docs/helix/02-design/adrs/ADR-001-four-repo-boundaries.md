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

# ADR-001: Clean Four-Repo Boundaries (`freehold`, `fizbench`, `fizeau`, `erg`)

## Problem

As benchmarking expands from single-turn endpoint checks to multi-file agent
loops, multi-provider calibration (`Power` 1–10), and orchestrated experiments,
responsibilities risk overlapping across four sibling repositories: `freehold`,
`fizbench`, `fizeau`, and `erg`. Duplicating server management, agent loops, or
workflow orchestration inside `fizbench` would bloat dependencies and create
conflicting sources of truth.

## Decision

We will enforce strict separation of responsibilities across the four repositories:

1. **`freehold`**: Owns model serving, inference runtimes (`ds4`, `QEngine`,
   `omlx`, `llama.cpp`), gateway routing, KV/prefix cache engines, and `/props`
   server introspection.
2. **`fizbench`** *(this repo)*: Owns endpoint capability suites (`smoke`,
   `ds4-eval`, `code`/`code-exec`, `longctx`, `agent`, `agent_recorded`,
   `forge`), provider/transport adapters, wire telemetry (`--stream`,
   `cached_read_tokens`, `reasoning_tokens`), `--thinking-style` controls,
   `fizeau` `fiz bench` invocation/ingestion, and empirical `Power` 1–10
   calibration export.
3. **`fizeau`**: Owns the live multi-file coding-agent loop benchmark driver
   (`cmd/benchscore` / `fiz bench`), `models.yaml` (where calibrated `Power` 1–10
   values live), and the analytical workbench / evidence ledger.
4. **`erg`**: Owns higher-level workflow, task, and workspace orchestration,
   invoking `fizbench` or `fizeau` without re-implementing endpoint graders or
   inference servers.

## Why We Chose This

### Over absorbing `fizeau`'s agent loop into `fizbench`
`fizeau` already owns tool execution, repo sandboxing, and provider/agent-loop
semantics (`cmd/benchscore` / `fiz bench`). Re-implementing an agent loop in
Python inside `fizbench` would violate agent-agnostic design and drift from
real `fizeau` behavior.

### Over absorbing endpoint capability suites into `fizeau` or `freehold`
Keeping endpoint suites in `fizbench` allows `freehold` server engineers,
`fizeau` runtime owners, and external users to run cheap, stdlib-only endpoint
gates without building or configuring a full coding agent.

## Consequences

**Good**: Clean dependency DAG (`freehold` <- `fizbench` <-> `fizeau` <- `erg`);
each repo keeps its native language/runtime (`fizbench` stays stdlib Python).

**Trade-offs**: Requires explicit interface contracts (`CONTRACT-003`) between
`fizbench` and `fizeau` `cmd/benchscore` / `fiz bench`.

**Drift signals to watch**: Adding model-server process lifecycle to `fizbench`,
implementing a multi-file coding-agent loop inside `fizbench` instead of invoking
`fiz bench`, or hardcoding `models.yaml` guesses instead of calibrated exports.
