---
ddx:
  id: feature-registry
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: competitive-analysis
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
---

# Feature Registry

**Status**: Active  
**Last Updated**: 2026-07-23  
**Scope**: P0 external-release clusters from PRD FR-1..15, FR-19, FR-25..26

## Active Features

| ID | Name | Description | Status | Priority | Owner | Source | Updated |
|----|------|-------------|--------|----------|-------|--------|---------|
| FEAT-001 | Endpoint targeting & preflight | Base URL, auth-env, model resolve, preflight | Built | P0 | maintainers | PRD FR-1..4 | 2026-07-23 |
| FEAT-002 | Vendored evaluation areas | Multi-area suite with fixtures in wheel | Built | P0 | maintainers | PRD FR-5..8 | 2026-07-23 |
| FEAT-003 | Progressive snapshots & reports | Levels, named snapshots, summary envelope | Built | P0 | maintainers | PRD FR-9..12, FR-19 | 2026-07-23 |
| FEAT-004 | Metrics honesty & regrade | Headline vs diagnostic; grader_version | Built | P0 | maintainers | PRD FR-13..15 | 2026-07-23 |
| FEAT-005 | Packaging & install surface | Py 3.10–3.13, entry points, wheel fixtures | Built / Deploy blocked | P0 | maintainers | PRD FR-25..26, P2 PyPI | 2026-07-23 |

## Status Definitions

- **Draft** / **Specified** / **Designed** / **In Test** / **In Build** / **Built** / **Deployed** / **Deprecated** / **Cancelled**
- **Built / Deploy blocked**: implementation and CI green; PyPI trusted publisher not configured (see runbook).

## Dependencies

| Feature | Depends On | Type | Notes |
|---------|------------|------|-------|
| FEAT-002 | FEAT-001 | Required | Areas need a reachable endpoint |
| FEAT-003 | FEAT-002 | Required | Snapshots compose areas |
| FEAT-004 | FEAT-003 | Required | Metrics live on result envelopes |
| FEAT-005 | — | — | Independent packaging track |

## Trace Links

| Feature | Spec | Stories | Designs | Tests | Release |
|---------|------|---------|---------|-------|---------|
| FEAT-001 | [FEAT-001](FEAT-001-endpoint-targeting.md) | [US-001](../user-stories/US-001-smoke-against-base-url.md) | CONTRACT-001 | tests/test_cli_helpers, test_probe, e2e smoke | v0.3.x |
| FEAT-002 | [FEAT-002](FEAT-002-evaluation-areas.md) | [US-002](../user-stories/US-002-run-named-area.md) | CONTRACT-001 | tests/test_* area graders | v0.3.x |
| FEAT-003 | [FEAT-003](FEAT-003-progressive-snapshots.md) | [US-003](../user-stories/US-003-level1-snapshot.md) | CONTRACT-001, 002 | tests/test_snapshot, test_levels, test_report | v0.3.x |
| FEAT-004 | [FEAT-004](FEAT-004-metrics-honesty.md) | [US-004](../user-stories/US-004-headline-metrics.md) | CONTRACT-002 | tests/test_normalize_and_regrade, test_report | v0.3.x |
| FEAT-005 | [FEAT-005](FEAT-005-packaging.md) | [US-005](../user-stories/US-005-install-and-version-banner.md) | runbook-pypi | CI wheel content check | **PyPI pending** |

## Feature Categories

### Endpoint ops
- FEAT-001, FEAT-003

### Capability suite
- FEAT-002, FEAT-004

### Distribution
- FEAT-005

## ID Rules

1. Sequential FEAT-XXX (3 digits)
2. Never reuse IDs
3. Behavior detail lives in feature specs, not this table

## Deferred (not registered yet)

P1 clusters: agent_recorded dual-use, thinking/model cards, forge polish,
probe, baseline submit — see parking-lot and PRD Should Have.
