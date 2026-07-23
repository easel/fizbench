---
ddx:
  id: alignment-external-release
  links:
    - kind: informed_by
      target: product-vision
    - kind: informed_by
      target: competitive-analysis
    - kind: informed_by
      target: research-capability-bench-landscape
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: concerns
---

# Alignment Review: External Release Readiness

**Review Date**: 2026-07-23  
**Scope**: repo-wide HELIX stack + packaging surface for a usable external release  
**Status**: complete (follow-up 2026-07-23 A/B/C executed)  
**Primary Governing Artifact**: `docs/helix/01-frame/prd.md`  
**Catalog bind**: HELIX source-checkout `workflows/graph.yml`  
**Flow**: `helix` (`docs/helix/`)

### Follow-up execution (same day)

| Track | Result |
|-------|--------|
| A PyPI + README | Root cause: `invalid-publisher` — no PyPI pending publisher matching env `pypi` + `ci.yml`. Runbook written; README niche + **git-primary install** honest. GitHub description/topics updated. Human step remains. |
| B Contracts + decisions | CONTRACT-001 CLI + CONTRACT-002 envelope; PRD open Qs closed for `all` / cache metrics; CLI help text aligned; metrics.md experimental section. |
| C Frame P0 | FEAT-001..005 + US-001..005 + feature-registry + parking-lot. |

## Scope and Governing Artifacts

### Scope

- Discover: vision, landscape research, competitive analysis
- Frame: concerns, PRD (features/stories absent)
- Design: contracts/ADRs empty
- Deploy: release notes v0.3.0–v0.3.1 (+ v0.3.2 noted)
- Implementation: `src/lucebench/`, CI publish job, GitHub releases
- External claim surface: README install path, PyPI, public niche messaging

### Governing Artifacts (inventory)

| Artifact | Path | State |
|----------|------|-------|
| Product vision | `00-discover/product-vision.md` | exists |
| Landscape research | `00-discover/research-capability-bench-landscape.md` | exists |
| Competitive analysis | `00-discover/competitive-analysis.md` | **authored this pass** |
| Concerns | `01-frame/concerns.md` | exists |
| PRD | `01-frame/prd.md` | exists |
| Feature registry / FEAT / US | `01-frame/features/` | **empty** |
| Contracts / ADRs | `02-design/` | **empty dirs** |
| Test / build plans | `03-test/`, `04-build/` | empty |
| Release notes | `05-deploy/release-notes-v0.3.*.md` | exists |
| Implementation | `src/lucebench/`, tests, `.github/workflows/ci.yml` | mature |
| PyPI package `lucebench` | pypi.org | **missing** (JSON has no package info) |

## Intent Summary

- **Vision**: Installable endpoint capability harness; `uvx` → trustworthy multi-area evidence in minutes.
- **Requirements (PRD)**: P0 endpoint targeting, progressive levels, reports, metrics honesty, library surface; P1 agent_recorded dual-use, thinking cards, forge, regrade; P2 evidence export, PyPI trusted publish, card drift guard.
- **Features / Stories**: Not framed — FR-n exist in PRD without FEAT/US decomposition.
- **Architecture / ADRs / Contracts**: Code is ahead of design authority (as-built stack noted in PRD Technical Context only).
- **Tests**: Pytest matrix 3.10–3.13 + wheel fixture checks in CI — implementation-strong, not mapped to US-AC IDs.
- **Implementation plans**: None under HELIX; releases already cut (v0.3.2).

## Planning Stack Findings

| Finding | Type | Evidence | Impact | Classification |
|---------|------|----------|--------|----------------|
| Competitive niche was research-only, not a governed competitive-analysis instance | missing-link | research note vs empty competitive-analysis path before this pass | External messaging risk: “tiny lm-eval” misread | INCOMPLETE → addressed in `competitive-analysis.md` |
| No FEAT registry / user stories from PRD FR-n | missing-link | empty `01-frame/features/`; HELIX README “Next” | Cannot AC-trace external release checklist to stories | INCOMPLETE |
| No CLI/JSON Contracts | underspecified | empty `02-design/contracts/`; PRD defers exact surface | External users lack stability promise; regrade/baselines fragile | UNDERSPECIFIED |
| Code ahead of design docs | divergence (healthy backfill shape) | rich `src/lucebench/` vs empty design activity | Risk of silent public API drift | DIVERGENT (plan lag) |
| README / vision claim `uvx lucebench` without live PyPI | phantom-claim / claims-vs-reality | README L12–14; `curl pypi.org/pypi/lucebench/json` fails info; CI publish job present; release notes recommend `uvx --from git+…@v0.3.x` | **Blocks “usable external release” as defined by vision KPI** | DIVERGENT |
| PRD open questions still open (areas all, ledger, baselines, cache metrics) | underspecified | PRD Open Questions | CLI policy + metrics contract ambiguity | UNDERSPECIFIED |
| Concerns correctly override web/UI slots | aligned | `concerns.md` python-uv, library-cli, no frontend | Frame matches product nature | ALIGNED |
| Non-goals (not lm-eval, not fizeau loop) match competitive attack/avoid | aligned | vision + PRD non-goals + competitive strategy | Niche is coherent once published | ALIGNED |
| Release notes document v0.3.x capability set | aligned | `05-deploy/release-notes-*` | GitHub tag install works | ALIGNED (git path) |

## Implementation Map

- **Topology**: `src/lucebench/` package — CLI, runner, areas (10), fixtures, grading, snapshot/levels, probe, regrade, model cards, vendored forge.
- **Entry points**: `lucebench`, `lucebench`, `lucebench-probe`, `lucebench-regrade` (`pyproject.toml` scripts).
- **Test surfaces**: `tests/` unit + e2e smoke; CI ruff + pytest + wheel content asserts.
- **Unplanned / under-documented for external**: public stability of library imports (`agent_recorded` internals used by lucebox); PyPI trusted-publishing environment wiring; topics/homepage on GitHub repo (homepage null, 1 star).

## Acceptance Criteria Status

No user-story ACs exist yet. PRD acceptance *sketches* vs implementation:

| PRD sketch | Status | Evidence |
|------------|--------|----------|
| FR-1/5 default smoke | SATISFIED (impl) | CLI default areas; smoke area; tests |
| FR-9/10 level1 snapshot | SATISFIED (impl) | `levels.py` level0–3; snapshot module |
| FR-11 version banner | SATISFIED (impl) | hatch-vcs + CLI banner |
| FR-13/14 metrics honesty | PARTIAL | `docs/metrics.md` exists; contracts for field labeling still missing |
| FR-16/17 agent_recorded dual-use | SATISFIED (impl) | area + library patterns; excluded from `--areas all` |
| FR-19 CLI shell gate | SATISFIED (impl) | lucebox scripts consume CLI |
| FR-20 library import | SATISFIED (impl) | documented in README/PRD |
| FR-25 py matrix | SATISFIED (impl) | CI 3.10–3.13 |
| Vision: `uvx lucebench` without clone | **FAILED externally** | PyPI package absent; only git/tag path works |

## Gap Register

| Area | Classification | Planning Evidence | Implementation Evidence | Resolution Direction | Suggested mode |
|------|----------------|-------------------|------------------------|----------------------|----------------|
| Competitive niche named | ALIGNED (post-pass) | competitive-analysis.md | N/A (docs) | Keep niche in README + vision touch | `evolve` (messaging) |
| Feature registry + US for FR-n | INCOMPLETE | PRD FR-1..26; empty features/ | Code implements most FRs | FEAT/US with US-n-ACm | `frame` |
| CLI + result JSON Contracts | UNDERSPECIFIED | PRD defers contracts | cli.py / schema.py / report.py as-built | Contract docs for external stability | `design` |
| ADRs for packaging / judge / levels | INCOMPLETE | PRD technical context | as-built | Optional thin ADRs for contested choices | `design` |
| PyPI trusted publish live | DIVERGENT | PRD P2 #3; vision install KPI | CI job; no package on PyPI | Fix OIDC/environment; verify `pip install lucebench` | runtime handoff |
| README install truth | DIVERGENT | README quick start | git-only verified | README dual path until PyPI green; then primary uvx | runtime + docs |
| `--areas all` vs agent_recorded policy | UNDERSPECIFIED | PRD open Q | cli excludes agent_recorded from all | Decide + document in Contract + README | `evolve` / decide |
| Metrics normative fields | UNDERSPECIFIED | PRD open Q; docs/metrics.md | cache_speedup fields in agent_recorded | Contract or mark experimental | `design` |
| Baseline repo trust model | UNDERSPECIFIED | PRD open Q | submit_baseline module | Parking lot unless baselines are release-critical | defer |
| fizeau evidence export | INCOMPLETE (P2) | PRD P2 | none required for v0.3 external | Stay non-blocking for first external | defer |
| Traceability FR→test citation | INCOMPLETE | no US-AC IDs | tests uncited | After US exist, add `@covers` | `frame` then `polish` |

### Quality Findings

| Area | Dimension | Concern | Severity | Resolution |
|------|-----------|---------|----------|------------|
| Public discovery | packaging | Package invisible on PyPI despite tags | high | Complete trusted publishing |
| Messaging | maintainability | GitHub description still “stdlib-only, ds4/HumanEval” understates v0.3 surface | medium | Update description + topics |
| Docs | robustness | HELIX frame incomplete vs shipped code | medium | Frame FEAT/US; design Contracts before claiming API stability |
| Scope | maintainability | Temptation to grow task zoo under competitive pressure | medium | Hold competitive “Avoid” list in release criteria |

## Traceability Matrix (compressed)

| Vision KPI | PRD | FEAT/US | Contract | Tests | Code | External | Class |
|------------|-----|--------|----------|-------|------|----------|-------|
| uvx install | FR-25, P2 PyPI | — | — | wheel CI | package builds | PyPI missing | DIVERGENT |
| Smoke ≤30s | FR-5 | — | — | e2e smoke | smoke area | works via git | ALIGNED (impl) |
| Progressive levels | FR-9 | — | — | partial | levels.py | works | ALIGNED (impl) |
| Multi-area suite | FR-6 | — | — | area tests | 10 areas | works | ALIGNED (impl) |
| Niche vs lm-eval/app evals | non-goals | competitive-analysis | — | — | — | not in README | INCOMPLETE (messaging) |
| Endpoint preflight before agent loop | personas / non-goals | competitive | — | — | agent/forge areas | docs internal | ALIGNED (intent) |

## Niche Decision (alignment conclusion)

**Useful niche is confirmed and specific enough to ship against:**

> **Endpoint capability gate for inference servers** — progressive, vendored, report-oriented evaluation of OpenAI-compatible chat endpoints, including agent *shape* and dual-use multi-turn replay — complementary to research harnesses (lm-eval), app eval tools (Promptfoo/DeepEval), and full agent loops (fizeau/terminal-bench).

This niche is **already reflected** in vision non-goals and PRD personas; it was **under-externalized** (no competitive-analysis artifact, README does not lead with niche, package not on PyPI).

## Path Forward: Usable External Release

Definition used here: a stranger can discover the repo, understand the niche in 60 seconds, install without cloning via PyPI (or documented fallback), run smoke against a local OpenAI-compatible server, and trust that headline metrics/levels are intentional product surface.

### Critical path (ordered)

| Step | Work | Destination artifact / surface | Mode | Blocks release? |
|------|------|--------------------------------|------|-----------------|
| 1 | **Land competitive niche in public docs** — short README “Who this is for / not for” from positioning statement | README (+ optional vision polish) | runtime docs / `evolve` | Soft — recommended before announce |
| 2 | **Make PyPI real** — verify GitHub Environment `pypi` + trusted publisher; re-tag or re-run publish; confirm `pip index versions lucebench` | Deploy / CI | runtime handoff | **Hard** for vision-shaped external |
| 3 | **README install truth** — primary `uvx lucebench` only after step 2; keep git pin as “unreleased / mirror” | README | runtime | Hard until PyPI green |
| 4 | **CLI + snapshot JSON Contract** (minimal) — flags for base-url/areas/level/name; envelope fields version/grader/pass rates; `--areas all` exclusion of agent_recorded | `02-design/contracts/` | `design` | Soft for git users; **Hard** for “stable external API” claim |
| 5 | **Frame release FEATs** — map P0 FR-n → FEAT-001.. and 1–2 US each for smoke, levels, reports | `01-frame/features/` | `frame` | Soft if treating v0.3 as as-built OSS; Hard if HELIX-complete release |
| 6 | **Close or park PRD open questions** that touch CLI: areas-all policy (code already excludes agent_recorded — document as decision); cache metrics experimental | PRD + Contract + parking-lot | `evolve` | Soft |
| 7 | **GitHub hygiene** — description, topics (`llm`, `benchmark`, `openai-compatible`), homepage | repo metadata | runtime | Soft |
| 8 | **Announce cut** — release notes for “first external” if needed (v0.3.2 already tags CI fixes); link niche + install | `05-deploy/` | deploy notes | — |

### Explicit non-blockers for first external

- Full FEAT/US/test citation graph (nice; code is already tested)
- fizeau evidence-ledger export (P2)
- Baselines repo trust model
- Matching lm-eval task breadth
- Business case / opportunity canvas (optional discover)

### Suggested next workflow (single recommendation)

**Immediate next mode: runtime handoff for PyPI + README truth**, in parallel with a short **`design`** pass on CLI/JSON Contract and a thin **`frame`** pass for release-critical FEATs.

Do **not** expand area count before niche messaging and install path are honest.

## Execution Order (work items, untracked)

1. **PUB-01** — Diagnose/fix PyPI trusted publishing; verify package page.  
2. **DOC-01** — README: niche box, install paths, who/not-for, link metrics.md.  
3. **CTR-01** — Contract: CLI + summary JSON + level definitions + areas-all policy.  
4. **FRM-01** — Feature registry entries for P0 FR clusters (endpoint, levels, reports, packaging).  
5. **DEC-01** — Record agent_recorded opt-in and cache metric experimental status as decisions (close PRD Qs).  
6. **REL-01** — Optional v0.3.3 or docs-only GitHub release “external ready” after PUB-01.

**Critical path**: PUB-01 → DOC-01 → announce.  
**Parallel**: CTR-01, FRM-01, DEC-01.  
**Blockers**: PyPI OIDC/environment (human/GitHub settings).

## Open Decisions

| Decision | Why Open | Recommended default | Owner |
|----------|----------|---------------------|-------|
| Is “usable external” blocked on PyPI? | Vision KPI says yes; git uvx works today | **Yes** — treat PyPI as release gate | maintainer |
| Minimum Contract depth | Full schema vs CLI+summary only | **CLI + summary + levels** for v1 Contract | product |
| Public library stability | lucebox imports internals | Document **provisional** library surface; stabilize later | product |
| First announce channel | silent PyPI vs blog/X | After niche README + PyPI | maintainer |

## Issue Coverage

| Gap | Covering work | Status |
|-----|---------------|--------|
| Competitive analysis missing | competitive-analysis.md | covered (this pass) |
| PyPI missing | PUB-01 | missing (runtime) |
| README niche | DOC-01 | missing |
| Contracts | CTR-01 | missing |
| FEAT/US | FRM-01 | missing |
| PRD open Qs | DEC-01 | missing |

## Summary Verdict

| Layer | Verdict |
|-------|---------|
| Niche / strategy | **ALIGNED** after competitive-analysis — clear, useful, defensible |
| PRD intent vs code | **Mostly ALIGNED** (implementation-led) |
| Frame completeness (FEAT/US) | **INCOMPLETE** |
| Design authority (Contracts/ADRs) | **UNDERSPECIFIED** |
| External install promise | **DIVERGENT** (PyPI) |
| Ready for usable external release? | **Not yet** — code and tags are ahead of packaging + public positioning; **1–2 focused passes** (PyPI + README/Contract) unstick it |

**North-star next action**: fix PyPI publish and rewrite the public README around the niche statement in `competitive-analysis.md`.
