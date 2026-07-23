---
ddx:
  id: research-capability-bench-landscape
  links:
    - kind: informs
      target: product-vision
---

# Research Note: Capability Bench Landscape

**Status**: Complete (codebase-grounded + known prior art; no live market survey)
**Created**: 2026-07-22
**Disposition**: Research recorded at genesis for an already-shipping package.

## Research Objectives

1. What do engineers use today to score chat-completion endpoints during server bring-up?
2. Where do heavyweight eval platforms leave a gap that a light harness can fill?
3. Which capability surfaces (agent, longctx, forge) are underserved by MCQA-only suites?

## Findings

### Prior art (category level)

| Approach | Strength | Gap for local server bring-up |
|----------|----------|-------------------------------|
| [lm-evaluation-harness](https://github.com/EleutherAI/lm-evaluation-harness) | Broad task zoo, research default | Heavy install; model-loading oriented more than remote OpenAI-compatible endpoints |
| HELM / large platform suites | Coverage and publication norms | Slow feedback loop; not a one-command smoke for a local port |
| Provider playgrounds / ad hoc curl | Instant | Not comparable, not versioned, no multi-area report envelope |
| Monorepo-private scripts | Fit one stack | Not publishable; drift when the server and bench co-evolve without tags |

### Defensible gap for luce-bench

- **Endpoint-first**: drive any OpenAI-compatible `/v1/chat/completions` (and Anthropic-messages for forge) by `--base-url`.
- **Vendored MIT fixtures**: ds4-eval, HumanEval-style code, agent_recorded sessions ship in the wheel.
- **Server ops UX**: auto model from `/v1/models`, auth via env, sweep snapshots, timings when the server exposes them.
- **Agent + tool areas**: multi-turn replay and forge scenarios measure behaviors that MCQA misses.
- **Standalone packaging**: PyPI / `uvx` without cloning lucebox-hub.

### Constraints validated by the codebase

- Python ≥3.10, hatch-vcs versioning from git tags.
- `anthropic` is a hard dependency (forge + default judge path).
- Model cards are package data under `lucebench/_model_cards/` for non-lucebox endpoints.
- Optional judge backends: Anthropic API, `claude-cli`, `codex-cli`.

## Decision Enabled

Genesis vision and initial concerns treat luce-bench as a **capability harness
CLI/library**, not a research platform or a model host. Downstream `frame`
should keep non-goals: no training loop, no hosted leaderboard service, no
replacement for full academic suite breadth.

## Open questions for frame

- Public baseline submission flow (submit_baseline) maturity and trust model.
- Which areas are release-blocking vs optional/expensive (`agent_recorded` cost).
- Cross-machine baseline repo (`luce-bench-baselines`) governance.
