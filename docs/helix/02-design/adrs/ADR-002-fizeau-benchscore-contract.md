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

# ADR-002: Harness-Agnostic Agent-Loop Interface, `fizeau` Native Engine & 12-Field `result-schema.md` Export

## Problem

Phase 2 requires benchmarking real multi-file agent loops while aggregating
results alongside `fizbench` endpoint suites (coding, long-context, reasoning,
tool-use) under one consistent telemetry and reporting envelope. At the same
time, `fizeau` is encapsulating its routing engine away from both its native
execution engine and legacy agent wrappers, while external AGP, `herdr`, `orca`,
and `omnigent` harnesses now exist.

## Decision

We will keep `fizbench`'s Phase 2 agent-loop interface **agent-, harness-, and
protocol-agnostic** via a narrow file/CLI contract (`CONTRACT-003`):

1. **Pluggable Phase 2 execution targets** (no coupling to legacy `fizeau` wrappers):
   - Direct model endpoints (`/v1/chat/completions`, `/v1/responses`, `/v1/messages`)
   - `fizeau`'s encapsulated native engine (`cmd/benchscore` / `fiz bench`)
   - External harnesses: AGP-compatible runners, `herdr`, `orca`, and `omnigent`
2. **12-field `result-schema.md` export**: Every supported Phase 2 driver and
   `fizbench` native area emits/ingests the shared 12-field JSON/JSONL record
   covering run identity, harness/version, suite/area, model, endpoint,
   pass/score, latency/TTFT, token breakdown (`cached_read_tokens`,
   `reasoning_tokens`), and provenance/axis metadata.

## Why We Chose This

### Over binding exclusively to `fizeau` CLI wrappers
Legacy `fizeau` agent wrappers may be deprecated or removed. A protocol- and
harness-agnostic adapter contract lets `fizbench` benchmark `fizeau`'s
encapsulated native engine alongside `herdr`, `orca`, `omnigent`, and AGP
harnesses without code churn.

### Over ad hoc per-harness JSON scraping
A fixed 12-field `result-schema.md` contract ensures every harness and
`fizeau`'s encapsulated routing catalog (`modelcatalog` / `catalogdist`) agree
on normalized units and token telemetry.

## Consequences

**Good**: `fizbench` compares models both directly and across heterogeneous
agent harnesses through one calibration pipeline.

**Trade-offs**: Each external harness adapter (native `fiz bench`, AGP, `herdr`,
`orca`, `omnigent`) must emit or map into the 12-field `result-schema.md` shape.

**Drift signals to watch**: Coupling Phase 2 driver flags to deprecated
`fizeau` wrapper CLIs or scraping human-oriented markdown summaries.
