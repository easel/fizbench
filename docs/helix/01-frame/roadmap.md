---
ddx:
  id: roadmap
  authoring:
    home: repo
  links:
    - kind: informed_by
      target: product-vision
    - kind: informed_by
      target: prd
    - kind: informs
      target: feature-registry
    - kind: informs
      target: architecture
---

# Roadmap — fizbench Phases 1–4 (Item 152)

**Scope**: Phased evolution of `fizbench` (from `luce-bench` v0.3.x) across
endpoint capability, hard execution/long-context/tool suites, `fizeau`
agent-loop orchestration, and empirical `Power` 1–10 calibration.  
**Owner**: Maintainers (Item 152)  
**Last Revised**: 2026-12-14 — Initial Phase 1–4 roadmap from Item 152 owner decisions (`e5058` + `e5060`).

## Horizon and Cadence

- **Horizon**: Phases 1–4 (4 sequenced delivery slices).
- **Cadence**: Slice-based delivery aligned to HELIX contracts and CI verification (`pytest` + `ruff`).
- **Beyond the horizon**: Deferred items in `docs/helix/01-frame/parking-lot.md`.

## Workstreams

| Alias | Workstream | Scope | Owner | Status |
|-------|------------|-------|-------|--------|
| `WS-1` | Core Package, Telemetry & Transport Hygiene | `fizbench` rename/aliases, stdlib-only core, `--stream` TTFT, `cached_read_tokens` / `reasoning_tokens`, `--thinking-style`, Chat/Responses/Anthropic/local adapters | `fizbench` maintainers | active (Phase 1A) |
| `WS-2` | Hard Discriminating Endpoint Graders | `code-exec` real unit-test grader, `longctx` 32k–256k needle/fact grader, `forge` OpenAI tool-calling transport | `fizbench` maintainers | active (Phase 1B next) |
| `WS-3` | Routing Catalog Calibration & Harness-Agnostic Agent-Loop Bridge | Harness-/protocol-agnostic Phase 2 agent-loop driver (`fizeau` native `cmd/benchscore`/`fiz bench`, AGP, `herdr`, `orca`, `omnigent`), 12-field `result-schema.md` export, direct Quality + `Power` 1–10 calibration to `fizeau` `modelcatalog` / `catalogdist` (no wrapper coupling) | `fizbench` + `fizeau` maintainers | planned (Phase 2–3) |
| `WS-4` | Cost/Budget Tiers & Multi-Provider Matrix | Tiered quick/full profiles, token/cost/wall budgets, resumable/cached runs, continuous multi-provider matrix | `fizbench` maintainers | planned (Phase 3–4) |

## Sequenced Outcomes

| Order | Outcome | Workstream | Governing Artifact | Target Iteration | Depends On | Confidence | Why This Order |
|-------|---------|------------|--------------------|------------------|------------|------------|----------------|
| 1 | **Phase 1A (Slice 1A)**: HELIX genesis/bootstrap, `lucebench` -> `fizbench` (`v0.3.0`) + back-compat aliases, `dependencies = []`, `--stream` (non-streaming default), `cached_read_tokens` & `reasoning_tokens`, `--thinking-style` | `WS-1` | `prd` FR-1..7, `FEAT-001`, `FEAT-005`, `FEAT-006`, `ADR-004` | Phase 1A (current) | None | high | Clean foundation, package identity, and honest wire telemetry before harder graders |
| 2 | **Phase 1B (Slice 1B)**: `code-exec` real unit-test grader (replacing `ast.parse`), `longctx` `32k/64k/128k/256k` needle/fact grader, `forge` OpenAI tool-calling transport | `WS-2` | `prd` FR-8..10, `FEAT-007` | Phase 1B (next) | 1 | high | Delivers discriminating endpoint signal on coding, long context, and OpenAI+Anthropic tools |
| 3 | **Phase 2**: Harness-/protocol-agnostic agent-loop driver (`fizeau` encapsulated native engine `cmd/benchscore` / `fiz bench`, plus AGP / `herdr` / `orca` / `omnigent`) + 12-field `result-schema.md` export | `WS-3` | `prd` FR-11, FR-13, `FEAT-008`, `ADR-002`, `CONTRACT-003` | Phase 2 | 1, 2 | medium | Connects endpoint capability benching to real agent-loop execution without legacy wrapper coupling |
| 4 | **Phase 3**: Tiered quick/full profiles, token/cost/wall budgets, resumable/cached runs, and empirical Quality + `Power` 1–10 calibration exported directly to `fizeau` `modelcatalog` / `catalogdist` | `WS-3`, `WS-4` | `prd` FR-12..13, `FEAT-008`, `ADR-003` | Phase 3 | 3 | medium | Bounds cost while feeding empirical routing calibration into `fizeau`'s encapsulated selection engine |
| 5 | **Phase 4**: Full multi-provider calibration matrix across OpenAI Chat/Responses, Anthropic, and local stacks (`ds4`, `QEngine`, `omlx`, `llama.cpp`) | `WS-4` | `prd`, `architecture`, `ADR-001` | Phase 4 | 4 | medium | Continuous regression and Power calibration across all supported stacks |

## Revision Triggers

- Schema changes in `fizeau` `cmd/benchscore` or `models.yaml` requiring `CONTRACT-003` updates.
- Addition of new inference server transports (e.g., `/v1/responses` parity or new `freehold` `/props` fields).
- Discovery of ceiling effects on `code-exec` or `longctx` requiring difficulty recalibration.
