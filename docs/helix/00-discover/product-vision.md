---
ddx:
  id: product-vision
  links:
    - kind: informs
      target: concerns
    - kind: informs
      target: prd
    - kind: informs
      target: competitive-analysis
    - kind: informed_by
      target: research-capability-bench-landscape
    - kind: informed_by
      target: competitive-analysis
---

# Product Vision

## Mission Statement

lucebench is a capability benchmark harness for OpenAI-compatible (and
Anthropic-messages) chat endpoints. It gives model and server builders a
single installable CLI to measure reasoning, coding, long-context, agent, and
tool-calling quality with reproducible fixtures and machine-readable reports.

## Positioning

For engineers shipping local or hosted LLM inference servers who need
comparable capability numbers across models and machines, lucebench is a
stdlib-friendly evaluation harness that runs multi-area sweeps against any
chat-completions base URL. Unlike generic eval frameworks that require heavy
framework install and custom task plumbing, lucebench ships vendored cases,
one-command `uvx` runs, and report envelopes tuned for server bring-up and
regression tracking.

## Vision

When lucebench succeeds, every meaningful inference stack change is judged
by the same capability suite: smoke for health, full sweeps for release, and
targeted areas for regressions — with scores and timings that compare cleanly
across machines, models, and server versions.

**North Star**: A single `uvx lucebench` invocation yields trustworthy,
comparable capability evidence for a chat endpoint within minutes, without
rebuilding a private eval stack.

## User Experience

An engineer points lucebench at a running server (`--base-url`), optionally
picks a model, and runs smoke by default. For a release gate they run
`--areas all --name <host>` and get per-area JSON plus a `_summary.md` table
under `./snapshots/`. For agent fidelity they enable `agent_recorded` with a
judge backend. Results carry request/response payloads and server timings so
a bad tok/s or failed tool emission is diagnosable without re-running.

## Target Market

| Attribute | Description |
|-----------|-------------|
| Who | Inference server authors, model porters, and hardware/lab operators validating chat endpoints |
| Pain | Ad hoc prompts and one-off scripts do not give comparable capability or regression signal across machines |
| Current Solution | lm-eval-harness, HELM, private notebooks, and provider playgrounds |
| Why They Switch | Need a light, installable harness with vendored fixtures, agent/tool areas, and snapshot reports that works against local OpenAI-compatible servers without a research-platform install |

## Key Value Propositions

| Value Proposition | Customer Benefit |
|-------------------|------------------|
| Multi-area capability suite | One tool covers smoke through agent and forge, not only MCQA |
| `uvx` / PyPI install path | Zero-repo setup for one-shot runs and CI |
| Vendored fixtures | Reproducible cases without external dataset download gates |
| Snapshot reports | Machine- and model-comparable JSON + markdown summaries |
| Server-oriented UX | Auto model resolve, auth env vars, timings, thinking/model-card awareness |

## Success Definition

| Metric | Target |
|--------|--------|
| Primary KPI | Smoke completes against a healthy local server in ≤30s on a mid-range workstation |
| Area coverage | ≥10 named areas shipped and documented (smoke through forge) |
| Install friction | `uvx lucebench --base-url …` works without a prior clone for tagged releases |
| Regression signal | Same snapshot name + model yields comparable pass rates across runs when the server is unchanged |

## Why Now

Local and open-weight inference stacks (llama.cpp derivatives, OpenRouter
routes, card-driven thinking control) are shipping faster than shared
capability gates. lucebench left the monorepo as a standalone package so
server work and bench work can version independently while still scoring the
same agent and long-context behaviors that production users hit.
