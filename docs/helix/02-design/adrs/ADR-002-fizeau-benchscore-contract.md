---
ddx:
  id: ADR-002
  authoring:
    home: repo
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: ADR-001
    - kind: informs
      target: CONTRACT-003-fizeau-benchscore-export
    - kind: informs
      target: FEAT-008
---

# ADR-002: `fizbench` <-> `fizeau` `cmd/benchscore` / `fiz bench` Interface & 12-Field `result-schema.md` Export

## Problem

Phase 2 requires benchmarking real multi-file agent loops in `fizeau` while
aggregating results alongside `fizbench` endpoint suites (coding, long-context,
reasoning, tool-use) under one consistent telemetry and reporting envelope.
Without a narrow, versioned interface contract, either `fizbench` tightly couples
to `fizeau` internals or `fizeau` outputs cannot be combined with endpoint scores.

## Decision

We will connect `fizbench` and `fizeau` through two narrow, file/CLI-backed
contracts (specified in `CONTRACT-003-fizeau-benchscore-export.md`):

1. **Invocation boundary (`fiz bench` / `cmd/benchscore`)**: `fizbench` invokes
   `fizeau`'s `fiz bench` (backed by `cmd/benchscore`) as an external driver,
   passing target endpoint URL, model id, thinking/budget options, and output
   path, rather than importing or re-implementing `fizeau` agent internals.
2. **12-field `result-schema.md` export**: Both `fizbench` (via an export
   projection from `CanonicalResult` / row envelopes) and `fizeau` `cmd/benchscore`
   emit/consume a shared 12-field JSON/JSONL record covering run identity,
   harness/version, suite/area, model, provider/endpoint, pass/score,
   latency/TTFT, token breakdown (including `cached_read_tokens` and
   `reasoning_tokens`), and provenance/axis metadata.

## Why We Chose This

### Over a shared RPC daemon or Go/Python FFI
Subprocess CLI invocation plus a flat 12-field JSON/JSONL record requires zero
cross-language runtime coupling, works cleanly in CI and local labs, and lets
`fizbench` remain stdlib-only.

### Over ad hoc per-area JSON scraping
A fixed 12-field `result-schema.md` contract ensures `fizeau` `cmd/benchscore`
and `fizbench` agree on units (normalized fractions `[0.0, 1.0]` and ms/s) and
token fields (`cached_read_tokens`, `reasoning_tokens`).

## Consequences

**Good**: `fizbench` can score both standalone endpoint areas and `fizeau`
agent-loop runs through one calibration pipeline.

**Trade-offs**: Requires keeping `CONTRACT-003` synchronized with `fizeau`
`cmd/benchscore` in Phase 2.

**Drift signals to watch**: Parsing human-oriented `_summary.md` tables instead
of the 12-field JSON/JSONL export, or re-implementing `fiz bench` tasks inside
`fizbench`.
