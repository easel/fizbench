---
ddx:
  id: research-capability-bench-landscape
  links:
    - kind: informs
      target: product-vision
    - kind: informs
      target: prd
    - kind: informs
      target: competitive-analysis
---

# Research Note: Capability Bench Landscape

**Status**: Complete (codebase-grounded + upstream consumer evidence)
**Created**: 2026-07-22
**Updated**: 2026-07-22 — lucebox-hub + fizeau use-case pass
**Disposition**: Research recorded at genesis; extended with upstream evidence for PRD.

## Research Objectives

1. What do engineers use today to score chat-completion endpoints during server bring-up?
2. Where do heavyweight eval platforms leave a gap that a light harness can fill?
3. Which capability surfaces (agent, longctx, forge) are underserved by MCQA-only suites?
4. How do lucebox (server) and fizeau (agent runtime) already consume or depend on this class of signal?

## Findings

### Prior art (category level)

| Approach | Strength | Gap for local server bring-up |
|----------|----------|-------------------------------|
| [lm-evaluation-harness](https://github.com/EleutherAI/lm-evaluation-harness) | Broad task zoo, research default | Heavy install; model-loading oriented more than remote OpenAI-compatible endpoints |
| HELM / large platform suites | Coverage and publication norms | Slow feedback loop; not a one-command smoke for a local port |
| Provider playgrounds / ad hoc curl | Instant | Not comparable, not versioned, no multi-area report envelope |
| Monorepo-private scripts | Fit one stack | Not publishable; drift when the server and bench co-evolve without tags |
| fizeau agent / terminal-bench matrix | Honest agent-loop + provider comparison | Expensive late signal; assumes endpoint already tool- and chat-ready |

### Upstream evidence: lucebox-hub (server)

| Use case | Evidence | Product implication |
|----------|----------|---------------------|
| Progressive health gate after server restart | `benchmarks/sindri-prefix-cache-20260613/run-prefix-cache-sweep.sh` waits on `/health`, then `lucebench snapshot --level level1` | Snapshot levels (level0–level3) are P0 product surface, not convenience |
| Multi-area capability snapshot | `snapshot-level1` runs smoke, code, gsm8k, agent, longctx with caps | Area set + per-area caps must be stable and documentable |
| Cache latency without answer grading | Same suite + `run-agent-recorded-nojudge.py`; JSON fields `cache_speedup_p50`, cold/warm prefill | Dual-use agent_recorded: fidelity **or** performance; judge must be optional |
| Library import for config sweeps | `benchmarks/cache-sweep-20260615/run_cache_sweep.py` imports `lucebench.areas.agent_recorded` internals | Public-ish library surface for automation (not CLI-only) |
| Model cards / thinking budgets | `share/model_cards/` + thinking-budget specs drive server defaults; bench packages cards for non-props clients | Card resolution order: props → bundled → none |
| Hosted path identity | Snapshot outputs include `lucebench_version`, `collector`, host metadata | Version banner + envelope identity for cross-machine compare |

### Upstream evidence: fizeau (agent runtime / benchmark consumer)

| Use case | Evidence | Product implication |
|----------|----------|---------------------|
| Local models as first-class | fizeau product vision: “Make local models a real option”; same provider surface for cloud and local | Endpoint capability preflight reduces false “model bad” conclusions that are really “server wire broken” |
| lucebox as provider | `scripts/benchmark/profiles/sindri-lucebox.yaml`; provider type `lucebox`; CHANGELOG tool-support work | When dflash tool/thinking regresses, fizeau agent benches fail late — lucebench is cheaper preflight |
| Evidence ledger for external scores | `scripts/benchmark/benchmark-evidence.schema.json`; docs for importing HumanEval/MHI/etc. | P2: stable export mapping from lucebench JSON → evidence records |
| Complementary measurement layers | fizeau owns agent loop, harness matrix, terminal-bench; not endpoint MCQA smoke | Non-goal: do not absorb fizeau’s loop or workbench |

### Defensible gap for lucebench

- **Endpoint-first**: drive any OpenAI-compatible `/v1/chat/completions` (and Anthropic-messages for forge) by base URL.
- **Vendored fixtures**: ds4-eval, code, agent_recorded sessions ship in the wheel.
- **Server ops UX**: progressive levels, snapshots, auth env, timings, version banners.
- **Dual-use multi-turn**: fidelity grading **and** no-judge performance sweeps (proven in lucebox).
- **Complement to fizeau**: endpoint filter before agent-harness spend.
- **Standalone packaging**: `uvx` / tags without cloning lucebox-hub.

### Constraints validated by the codebase

- Python ≥3.10, hatch-vcs versioning from git tags.
- `anthropic` is a hard dependency (forge + default judge path).
- Model cards are package data under `lucebench/_model_cards/` for non-lucebox endpoints.
- Optional judge backends: Anthropic API, `claude-cli`, `codex-cli`.
- Metrics vocabulary documented in `docs/metrics.md` (strict headline vs diagnostic).

## Decision Enabled

Vision, concerns, and PRD treat lucebench as a **capability harness CLI/library**
for endpoints, not a research platform, model host, or agent loop. Non-goals
explicitly exclude fizeau’s territory (embeddable agent runtime, terminal-bench
matrix, browser workbench).

## Open questions (carried into PRD)

- Whether `--areas all` includes `agent_recorded` (cost quarantine).
- Evidence-ledger export ownership (lucebench vs fizeau import).
- Baseline repo trust model.
- Normative status of cache-speedup summary fields.
