---
ddx:
  id: FEAT-007
  authoring:
    home: repo
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: feature-registry
    - kind: informed_by
      target: roadmap
---

# Feature Specification: FEAT-007 — Hard Discriminating Endpoint Graders (Slice 1B)

**Feature ID**: FEAT-007  
**Status**: Built (Phase 1B)  
**Priority**: P0 (Phase 1B)  
**Owner**: maintainers  
**Covered PRD Subsystem(s)**: Hard Evaluation Areas (Phases 1B–2)  
**Covered PRD Requirements**: FR-8, FR-9, FR-10  
**Cross-Subsystem Rationale**: Single subsystem (`Evaluation areas and graders`) scoped specifically as Slice 1B.

## Overview

Replace weak structural proxies with discriminating execution and recall
graders so `fizbench` catches functional coding errors, long-context needle
degradation up to 256k tokens, and tool-calling defects across both OpenAI and
Anthropic transports.

## Scope (Explicit Slice 1B Deliverables)

1. **`code-exec` real unit-test grader (replacing `ast.parse`)**
   - Execute generated solutions against per-case unit-test assertions in an
     isolated temporary working directory and bounded-timeout subprocess (`sys.executable`).
   - Distinguish syntax failure, runtime exception, assertion failure, timeout,
     and pass (`strict_pass` vs `format_pass`).
   - Preserve deterministic grading with zero network access in the test sandbox.

2. **`longctx` 32k–256k needle/fact grader**
   - Expand `longctx` beyond 2k–64k format checks to structured needle-in-haystack
     and multi-fact verification tiers at `32k`, `64k`, `128k`, and `256k`
     nominal context lengths.
   - Grade exact needle/fact extraction (deterministic key/fact matching + strict
     normalization) rather than `^Risk:` prefix presence alone.
   - Respect model/endpoint `max_ctx` hints from `/props` or CLI budgets so
     smaller-context targets degrade gracefully with explicit `skipped_ctx_limit`
     provenance rather than spurious crashes.

3. **`forge` OpenAI tool-calling transport**
   - Add an OpenAI `/v1/chat/completions` (`tools`, `tool_choice`, `tool_calls`)
     transport adapter inside `fizbench.areas.forge` alongside the existing
     Anthropic `/v1/messages` client.
   - Allow `--area forge` (and multi-area sweeps) to run tool-calling scenarios
     over stdlib OpenAI transport without requiring `anthropic` SDK when
     targeting OpenAI-compatible servers.

## Out of Scope for Slice 1B

- Live multi-file repository editing agent loops (owned by `fizeau` `cmd/benchscore` / `fiz bench` in Phase 2, see `FEAT-008`).
- Automatic `models.yaml` writes (Phase 3, see `FEAT-008`).
