---
ddx:
  id: prd
  kind: product
  links:
    - kind: informed_by
      target: product-vision
    - kind: informed_by
      target: research-capability-bench-landscape
    - kind: informed_by
      target: competitive-analysis
    - kind: informed_by
      target: concerns
    - kind: informs
      target: feature-registry
    - kind: informs
      target: user-stories
---

# Product Requirements Document

## Summary

**lucebench** is an installable capability-benchmark harness for OpenAI-compatible
chat-completion endpoints (and Anthropic-messages tool scenarios). Primary users
are inference-server authors (lucebox/dflash class), model porters, and lab
operators who need comparable smoke → full-suite evidence without standing up a
research eval platform.

It solves the failure mode where server and cache changes are validated with ad
hoc prompts or one-off scripts, so regressions in reasoning, long-context,
agent shape, or tool calling slip through until an external agent harness
(e.g. fizeau terminal-bench profiles against `sindri-lucebox`) fails later and
more expensively.

**Approach:** vendored multi-area fixtures, progressive snapshot levels
(`level0`–`level3`), machine-readable per-area JSON + summary reports, library
imports for specialized sweeps (cache latency with mock judge), and optional
LLM judging for multi-turn agent fidelity.

**Top success metrics**

| Metric | Target |
|--------|--------|
| Smoke wall time | Healthy local endpoint: ≤30s for default smoke |
| Progressive gate | `snapshot --level level1` usable as a post-change health gate |
| Importable library surface | External runners can import area internals without forking CLI |
| Report honesty | Headline metrics documented; diagnostic fields cannot be mistaken for scores |

## Problem and Goals

### Problem

Local and open-weight inference stacks (lucebox-hub / dflash, vLLM, MLX
siblings) ship faster than shared capability gates. Evidence from the monorepo
and downstream consumers:

1. **Server bring-up without a fixed gate** — Operators restart `lucebox.service`,
   wait on `/health`, then need a short, deterministic check that chat, code,
   agent shape, and long-context still work. Without lucebench they improvise
   curls; failures show up later in multi-hour agent or terminal-bench runs.

2. **Cache and prefill work needs latency signal, not only pass/fail** —
   lucebox prefix-cache and unified-cache sweeps
   (`benchmarks/sindri-prefix-cache-*`, `benchmarks/cache-sweep-*`) drive
   multi-turn recorded sessions specifically for cold/warm prefill and
   cache-speedup percentiles. Answer grading is intentionally disabled
   (mock/no-judge). A pure accuracy harness cannot serve this use case; a pure
   load generator cannot certify agent message shape.

3. **Downstream agent runtimes treat lucebox as a first-class provider** —
   fizeau ships `scripts/benchmark/profiles/sindri-lucebox.yaml` and a
   `lucebox` provider type so agentic benchmarks hold the harness constant and
   vary the runtime. When lucebox tool or thinking wire format regresses,
   fizeau’s agent and terminal-bench profiles fail late. lucebench is the
   cheaper *endpoint-level* filter before those runs.

4. **Cross-machine comparison is hard** — Labs compare hosts and configs via
   snapshot directories and baseline submission. Without stable schema versioning
   (`lucebench_version`, `grader_version`, host metadata), comparisons lie.

5. **Score misread risk** — Operators have misread diagnostic fields
   (`semantic_hint_rate`) as headline scores. The product must keep metrics
   vocabulary honest (see in-tree `docs/metrics.md`).

### Goals

1. Operators can validate a chat endpoint from smoke through heavy areas with
   one installable tool and progressive cost.
2. Server engineers can isolate capability regressions (format, strict pass,
   agent emission, forge tools) from performance work (cache speedups).
3. External systems (lucebox sweep scripts, future fizeau evidence import) can
   consume stable JSON envelopes and/or import Python area APIs.
4. Thinking-control and model-card behavior is measurable against non-lucebox
   and lucebox (`/props`) endpoints alike.

### Success Metrics

| Metric | Target | Measurement Method |
|--------|--------|--------------------|
| Smoke latency | ≤30s wall on a healthy local server, 3 cases | CI e2e smoke + local `lucebench` default run |
| Level1 gate | `snapshot --level level1` completes with per-area JSON written | Integration against mock or live server; monorepo runners already use this pattern |
| Area coverage | ≥10 named areas (smoke … forge) documented and runnable | README area table + CLI `--areas` help |
| Library reuse | At least one external runner imports area APIs without CLI fork | lucebox `run_cache_sweep.py` / `run-agent-recorded-nojudge.py` patterns |
| Metric honesty | Headline vs diagnostic fields documented; no resurrected always-zero semantic score | `docs/metrics.md` + schema normalize dropping dead fields |
| Python support | Package installs and unit+e2e tests pass on 3.10–3.13 | GitHub Actions matrix |

### Non-Goals

- Not a full research suite replacement for lm-eval-harness / HELM task breadth.
- Not an agent *loop* runtime (that is fizeau / coding CLIs); lucebench scores
  the **endpoint**, including multi-turn *replay* of recorded sessions.
- Not a model host, trainer, or speculative-decode server.
- Not a hosted public leaderboard product (optional baseline PR flow may exist;
  governance of `lucebench-baselines` is out of band).
- Not a browser workbench (fizeau owns analytical workbench / evidence ledger UI).
- Exact CLI flag catalogs and JSON field normative specs belong in Contracts,
  not this PRD’s functional requirements prose.

Deferred items: `docs/helix/01-frame/parking-lot.md` (to be created as needed).

## Users and Scope

### Primary Persona: Server engineer (lucebox / inference runtime)

**Role**: Builds and tunes local OpenAI-compatible servers (dflash, cache,
thinking control, tool parsers).  
**Goals**: Ship server PRs with confidence that capability did not regress;
measure cache/prefill wins with realistic multi-turn agent traces.  
**Pain Points**: Long agent harness runs are expensive feedback; ad hoc prompts
do not catch tool-emission or longctx regressions; need library hooks for
custom sweeps (mock judge, selected case indexes, prefix-cache slot grids).

**Evidence**: lucebox `benchmarks/sindri-prefix-cache-20260613/run-prefix-cache-sweep.sh`
(health wait → `lucebench snapshot --level level1` → agent_recorded no-judge);
`benchmarks/cache-sweep-20260615/run_cache_sweep.py` imports
`lucebench.areas.agent_recorded` internals.

### Secondary Persona: Lab / machine operator

**Role**: Runs models on one or more GPUs/hosts; compares configs and machines.  
**Goals**: Named snapshots, host metadata, comparable summary tables, optional
baseline submission.  
**Pain Points**: Results without host/config identity are incomparable; full
level3 is too expensive for every reboot.

**Evidence**: snapshot name/out-dir patterns; `host.json` / collector fields in
snapshot outputs; `submit_baseline` package surface.

### Tertiary Persona: Downstream agent-runtime owner (fizeau-class)

**Role**: Embeds providers (`lucebox`, vLLM, OpenRouter, …) and runs agentic
benchmarks / evidence ledgers.  
**Goals**: Know when a local runtime is *endpoint-ready* for tool calling and
thinking before spending budget on terminal-bench / harness matrix.  
**Pain Points**: Provider integration bugs surface mid-agent run; need cheaper
capability preflight against the same base URL the agent will use.

**Evidence**: fizeau `scripts/benchmark/profiles/sindri-lucebox.yaml`; vision
pillar “make local models a real option”; CHANGELOG lucebox provider + tool
support research; external-benchmark / evidence-ledger designs that import
third-party scores.

### Out of persona scope

- End users of chat UIs (they do not run lucebench).
- Pure academic benchmark maintainers (they already have lm-eval).

## Requirements

### Must Have (P0)

1. Multi-area evaluation against a configurable chat base URL with vendored fixtures.
2. Default fast smoke path and progressive snapshot levels for cost control.
3. Machine-readable per-area results plus human summary, including harness version.
4. Strict headline metrics separated from diagnostic fields.
5. Library-importable area runners for specialized (non-CLI) sweeps.
6. Support for auth-to-gateway and model auto-resolution used in local and remote runs.

### Should Have (P1)

1. Multi-turn recorded agent area with optional LLM judge and cache-aware summaries.
2. Thinking-control / model-card awareness for servers that expose cards or `/props`.
3. Regrade path that respects `grader_version` when comparing historical JSON.
4. Anthropic-messages forge area for tool-calling server paths.
5. Probe utility for single-case multi-mode reasoning exploration.
6. Baseline submission helper for shared snapshot repos.

### Nice to Have (P2)

1. First-class export adapter into fizeau-style evidence-ledger records.
2. Parallel request mode for stateless gateways (not default on single-GPU local).
3. Public PyPI trusted-publishing fully wired for tag releases.
4. CI drift guard between packaged model cards and server card registry.

## Functional Requirements

### Subsystem: Endpoint targeting and preflight

- **FR-1** — Operator can point the harness at any OpenAI-compatible chat base URL and run evaluation without embedding server process management in the harness.
- **FR-2** — When model id is omitted or defaulted, the harness resolves a model from the server’s model listing when available.
- **FR-3** — Operator can supply authentication via environment variable reference suitable for gateways (e.g. OpenRouter).
- **FR-4** — Preflight reports reachability and distinguishes lucebox-like `/props` presence from generic servers.

### Subsystem: Evaluation areas and fixtures

- **FR-5** — Harness provides a default smoke area that completes quickly on a healthy endpoint.
- **FR-6** — Harness provides bounded capability areas covering at least: multi-choice / math / code / long-context / agent-shape / multi-turn recorded agent / forge-style tool scenarios (exact area set as shipped in package docs).
- **FR-7** — Fixtures for shipped areas are available from an installed package without external dataset download as a hard gate.
- **FR-8** — Operator can select a single area, multiple areas, or a full “all” style sweep excluding areas that are cost-quarantined by product policy (e.g. expensive judge areas not implied by casual “all” if documented).

### Subsystem: Progressive snapshots and reports

- **FR-9** — Operator can run a named progressive level (e.g. level0–level3) that expands area set and case caps without manually listing every area.
- **FR-10** — A completed run writes per-area structured results and a combined summary suitable for human scan and machine compare.
- **FR-11** — Every run identifies harness version in console and result envelopes so stale installs are detectable.
- **FR-12** — Snapshots can capture host and/or server config identity sufficient for cross-machine comparison workflows.

### Subsystem: Metrics honesty and regrade

- **FR-13** — Each area exposes a documented headline pass metric (e.g. strict pass) suitable for regression comparison under a named grader version.
- **FR-14** — Diagnostic metrics (near-miss / hint rates) are labeled so they cannot be mistaken for the headline score in summary output.
- **FR-15** — Operator can regrade stored results under the current grader when schema allows, without silently mixing incompatible grader versions.

### Subsystem: Agent recorded and performance dual-use

- **FR-16** — Multi-turn recorded sessions can be replayed against an endpoint for agent fidelity evaluation.
- **FR-17** — Replay can run with judging disabled or mocked so performance/cache experiments are not blocked on LLM judge availability or cost (lucebox cache-sweep pattern).
- **FR-18** — When cache-related timings are present, summaries expose cold vs warm / speedup-style aggregates usable by server engineers.

### Subsystem: Library and automation surface

- **FR-19** — External automation can invoke the harness as a CLI for snapshot-style gates in shell workflows.
- **FR-20** — External Python automation can import area loaders/runners and produce custom result envelopes without forking the package (library consumer pattern).
- **FR-21** — Optional baseline submission validates a snapshot directory and supports contribution to a baselines repository workflow.

### Subsystem: Thinking control and model cards

- **FR-22** — When a server provides model card / props metadata, the harness prefers that authoritative card for thinking-related behavior.
- **FR-23** — When props are absent, bundled model cards may resolve by normalized model id for known families; unknown models degrade safely without inventing capabilities.
- **FR-24** — Operator can probe a single case under multiple thinking modes for bring-up diagnosis.

### Subsystem: Packaging and compatibility

- **FR-25** — Package installs on Python 3.10–3.13 with documented entry points for main bench, probe, and regrade.
- **FR-26** — Wheel contents include fixtures and bundled model cards required for offline-ish evaluation of shipped areas.

## Acceptance Test Sketches

| Requirement | Scenario | Input | Expected Output |
|-------------|----------|-------|-----------------|
| FR-1, FR-5 | Default smoke | Healthy mock or live OpenAI-compatible server base URL | Exit 0; smoke area results written; pass rate defined |
| FR-9, FR-10 | Level1 snapshot | `snapshot` level1 against mock server | Areas smoke/code/gsm8k/agent/longctx (capped) produce JSON + summary |
| FR-11 | Version banner | Any CLI invoke | First lines include harness version string |
| FR-13, FR-14 | Metrics scan | ds4-eval or documented area result JSON | Headline strict-style rate present; diagnostic fields not labeled as primary score |
| FR-16, FR-17 | Cache-style replay | Import multi-turn runner with mock judge; 1 recorded case | Rows + summary without requiring live Anthropic key |
| FR-19 | Shell gate | lucebox-style script calls CLI snapshot after `/health` | Snapshot directory populated; non-zero only on harness failure modes |
| FR-20 | Library import | `from lucebench.areas.agent_recorded import …` in external script | Callable without package edit |
| FR-22, FR-23 | Card resolution | Model id with/without `/props` | Props wins when present; bundled or none otherwise |
| FR-25 | Matrix | CI 3.10–3.13 | Unit + e2e smoke tests pass |

## Technical Context

Current stack decisions (rationale in ADRs when filed; recorded here as as-built):

- **Language/Runtime**: Python ≥3.10, packaging via hatchling + hatch-vcs
- **Key Libraries**: `anthropic` (forge + default judge); vendored forge_eval fixtures; pytest/ruff for dev
- **Data/Storage**: Local snapshot directories; optional git baselines repo; judge disk cache outside repo
- **APIs consumed**: OpenAI-compatible `/v1/models`, `/v1/chat/completions`; optional `/props`; Anthropic-messages for forge
- **Platform Targets**: Linux primary (lab servers); macOS/Windows best-effort for CLI consumers
- **Upstream consumers (evidence)**:
  - lucebox-hub benchmark runners and snapshot levels
  - fizeau `lucebox` provider + `sindri-lucebox` benchmark profiles (downstream of endpoint quality)

## Constraints, Assumptions, Dependencies

### Constraints

- **Technical**: Single-GPU local servers often cannot safely default to high parallel request counts; agent_recorded judge cost/latency.
- **Business**: Standalone package must version independently of lucebox-hub server releases.
- **Legal/Compliance**: Vendored fixtures retain upstream licenses (MIT ds4, etc.); NOTICE/LICENSE shipped.

### Assumptions

- Target endpoints speak OpenAI chat completions or documented Anthropic-messages forge path.
- Operators can reach the base URL from the machine running the harness.
- For judge-backed areas, either API credentials or an installed CLI judge backend is available when fidelity grading is required.
- fizeau remains the agent-loop / terminal-bench measurement system; lucebench does not absorb that role.

### Dependencies

- Model cards may lag server registry (`share/model_cards` in lucebox-hub); bundled copies need periodic refresh.
- Optional: `lucebench-baselines` repository for shared snapshots.
- Optional: fizeau evidence-ledger import mapping (P2) depends on stable envelope fields.

## Risks

| Risk | Probability | Impact | Mitigation |
|------|-------------|--------|------------|
| Operators treat diagnostic metrics as scores | Med | High (bad ship decisions) | Document headline metrics; label diagnostics; refuse mixed grader_version compares |
| agent_recorded cost blocks CI/labs | High | Med | Default smoke/level1 without judge; mock/no-judge library path; quarantine expensive areas from casual “all” |
| Forge / vendored code breaks older Python | Med | High (CI matrix) | Keep 3.10–3.13 e2e; avoid 3.12-only syntax in import path |
| Drift from lucebox server wire format | Med | High (false passes/fails) | Living areas for agent emission + forge; preflight `/props`; probe tool |
| Dual maintenance monorepo vs standalone | Med | Med | Standalone is source of publish; document consumer pin to tags (`v0.3.x`) |
| fizeau/ledger import never lands | Low | Low | Keep JSON schema stable; P2 adapter only |

## Open Questions

### Decided (2026-07-23)

- [x] **`--areas all` vs `agent_recorded`** — **Remain opt-in forever for `all`.**
  `--areas all` MUST NOT include `agent_recorded` / `agent_recorded_v1`
  (side effects + judge cost). `snapshot --level level3` MAY include
  `agent_recorded` (baseline-grade suite). Normative: CONTRACT-001.
- [x] **Cache-speedup fields** — **Experimental diagnostics**, not headline
  capability metrics. Safe for lucebox cache sweeps; not release gates.
  Normative: CONTRACT-002.

### Still open

- [ ] Evidence-ledger export: first-class in lucebench vs import-only in fizeau? — P2; ask fizeau benchmark owners.
- [ ] Baseline repo trust model (who can PR, required host fields)? — ask baselines repo owner.

## Success Criteria

The product is successful when:

1. A lucebox (or equivalent) engineer can gate a server change with smoke/level1 in minutes and escalate to heavier levels only when needed.
2. Cache/prefill experiments can reuse multi-turn fixtures with judging off and still produce cold/warm timing aggregates.
3. A fizeau-class consumer can treat lucebench scores/snapshots as endpoint preflight before spending agent-bench budget on the same base URL.
4. Two runs with the same harness version, grader version, model, and server config produce comparable headline rates suitable for regression detection.
5. Install path remains `uvx`/pip without cloning lucebox-hub.

## Review Checklist

- [x] Summary works as a standalone 1-pager
- [x] Problem statement cites concrete upstream failure modes (lucebox sweeps, fizeau late failure)
- [x] Goals are outcomes
- [x] Success metrics have numeric/method targets
- [x] Non-goals exclude agent-loop platform and research-suite replacement
- [x] Personas grounded in lucebox + fizeau evidence
- [x] P0/P1/P2 prioritized
- [x] FR-n IDs under subsystem headings
- [x] Acceptance sketches for P0-class FRs
- [x] Risks mitigated
- [x] Open questions named
- [x] No exact CLI/schema contracts embedded as normative surface (deferred to Contracts)
