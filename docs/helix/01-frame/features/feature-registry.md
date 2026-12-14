---
ddx:
  id: feature-registry
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: competitive-analysis
    - kind: informed_by
      target: roadmap
    - kind: informs
      target: FEAT-001
    - kind: informs
      target: FEAT-002
    - kind: informs
      target: FEAT-003
    - kind: informs
      target: FEAT-004
    - kind: informs
      target: FEAT-005
    - kind: informs
      target: FEAT-006
    - kind: informs
      target: FEAT-007
    - kind: informs
      target: FEAT-008
---

# Feature Registry

**Status**: Active  
**Last Updated**: 2026-12-14  
**Scope**: `fizbench` v0.3.0 (Phase 1A–4 feature map from PRD FR-1..13)

## Active Features

| ID | Name | Description | Status | Priority | Owner | Source | Updated |
|----|------|-------------|--------|----------|-------|--------|---------|
| FEAT-001 | Endpoint targeting & preflight | Base URL, auth-env, model resolve, preflight | Built | P0 | maintainers | PRD FR-3 | 2026-12-14 |
| FEAT-002 | Vendored evaluation areas | Multi-area suite with fixtures in wheel | Built | P0 | maintainers | PRD FR-8..10 | 2026-12-14 |
| FEAT-003 | Progressive snapshots & reports | Levels, named snapshots, summary envelope | Built | P0 | maintainers | PRD FR-6..7 | 2026-12-14 |
| FEAT-004 | Metrics honesty & regrade | Headline vs diagnostic; grader_version | Built | P0 | maintainers | PRD FR-7 | 2026-12-14 |
| FEAT-005 | Packaging & install surface | `fizbench` v0.3.0, stdlib-only core, back-compat aliases | In Build (Phase 1A) | P0 | maintainers | PRD FR-1..2 | 2026-12-14 |
| FEAT-006 | Streaming telemetry, cache/reasoning tokens & thinking style | `--stream` TTFT/prefill-decode, `cached_read_tokens`, `reasoning_tokens`, `--thinking-style` | In Build (Phase 1A) | P0 | maintainers | PRD FR-2, FR-4..7 | 2026-12-14 |
| FEAT-007 | Hard discriminating endpoint graders | Slice 1B: `code-exec` unit tests, `longctx` 32k–256k, `forge` OpenAI transport | Specified (Slice 1B) | P0 | maintainers | PRD FR-8..10 | 2026-12-14 |
| FEAT-008 | `fizeau` agent-loop & `Power` calibration | Phase 2–4: `cmd/benchscore`/`fiz bench`, 12-field `result-schema.md`, `Power` 1–10, quick/full budgets | Specified (Phase 2–4) | P1 | maintainers | PRD FR-11..13 | 2026-12-14 |

## Dependencies

| Feature | Depends On | Type | Notes |
|---------|------------|------|-------|
| FEAT-002 | FEAT-001 | Required | Areas need a reachable endpoint |
| FEAT-003 | FEAT-002 | Required | Snapshots compose areas |
| FEAT-004 | FEAT-003 | Required | Metrics live on result envelopes |
| FEAT-006 | FEAT-001, FEAT-005 | Required | Runner telemetry and thinking-style controls |
| FEAT-007 | FEAT-006 | Required | Hard graders build on v0.3 runner telemetry and transports |
| FEAT-008 | FEAT-006, FEAT-007 | Required | Calibration synthesizes hard endpoint graders + `fizeau` agent loops |

## ID Rules

1. Sequential FEAT-XXX (3 digits)
2. Never reuse IDs
3. Behavior detail lives in feature specs, not this table
