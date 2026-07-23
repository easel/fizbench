---
ddx:
  id: US-004
  links:
    - kind: informed_by
      target: FEAT-004
    - kind: informed_by
      target: prd
    - kind: depends_on
      target: CONTRACT-002-result-envelope
---

# US-004: Trust headline metrics only

**Feature**: FEAT-004 — Metrics honesty & regrade  
**Feature Requirements**: MET-01, MET-02, MET-04  
**PRD Requirements**: FR-13, FR-14  
**Priority**: P0  
**Status**: Approved (as-built)

## Story

**As a** lab operator  
**I want** headline pass metrics clearly separated from diagnostics  
**So that** I do not ship or reject a server build based on a near-miss or cache field

## Context

Operators have misread `semantic_hint_rate` as the score. Cache speedups are
useful for performance work but must not be capability gates.

## Walkthrough

1. User runs an area that emits both pass rate and diagnostic fields.
2. User opens `_summary.md` / metrics docs / CONTRACT-002.
3. User uses headline pass rate for regression compare under matching grader_version.
4. User treats semantic_hint and cache_speedup_* as non-headline.

## Acceptance Criteria

- [ ] **US-004-AC1** — Given a graded area result, when headline metrics are read per CONTRACT-002 / metrics.md, then a documented pass / strict_pass style rate is present for regression use.
- [ ] **US-004-AC2** — Given summary or metrics documentation, when diagnostic fields are listed, then `semantic_hint_rate` is labeled diagnostic and cache speedup fields are labeled experimental.
- [ ] **US-004-AC3** — Given two result files with different `grader_version`, when regrade/compare is attempted, then the tool refuses silent mixing.

## Edge Cases

- **Legacy `semantic_pass_rate`**: normalize drops; must not reappear as top-level score.
- **agent_recorded unjudged rows**: interpret `n_judged` carefully.

## Test Scenarios

| Scenario | AC ID | Input / State | Action | Expected Result |
|----------|-------|---------------|--------|-----------------|
| Headline present | US-004-AC1 | ds4 or smoke result | inspect | pass metric defined |
| Labels | US-004-AC2 | docs + CONTRACT-002 | read | diagnostic/experimental labels |
| Regrade mix | US-004-AC3 | two grader versions | regrade compare | refuse mix |

## Dependencies

- **Feature Spec**: FEAT-004  
- **PRD**: FR-13..15  
- **External**: CONTRACT-002, docs/metrics.md

## Out of Scope

- Implementing a real semantic judge.
