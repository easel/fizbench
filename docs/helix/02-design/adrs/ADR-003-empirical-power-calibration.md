---
ddx:
  id: ADR-003
  authoring:
    home: repo
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: ADR-002
    - kind: informs
      target: CONTRACT-003-fizeau-benchscore-export
    - kind: informs
      target: FEAT-008
---

# ADR-003: Empirical Quality + `Power` 1–10 Calibration for `fizeau` `modelcatalog` / `catalogdist`

## Problem

`fizeau`'s encapsulated model-selection and routing engine (`modelcatalog`,
`modeleligibility`, `routing`, `quota`, `routehealth`, `routingquality`,
`catalogdist`) relies on accurate `Quality` and `Power` (`1–10`) metadata to
route tasks cleanly across models. Hand-guessed tiers drift across new weights,
quantizations (`Q4_K_M`, `Q8_0`), thinking modes, and long-context degradation.

## Decision

We will compute empirical **Quality** and **`Power` (`1.0`–`10.0`)** from a
weighted multi-axis capability profile and export calibration records **directly
to `fizeau`'s encapsulated model-selection/routing catalog (`modelcatalog` /
`catalogdist` / `models.yaml`)**, with zero dependency on `fizeau` agent
wrappers:

1. **Five capability axes (normalized `[0.0, 1.0]` from `grader_version`-pinned runs)**:
   - `reasoning` (`ds4-eval`)
   - `coding` (`code-exec` unit-test execution)
   - `long_context` (`longctx` 32k–256k needle/fact recall)
   - `tool_use` (`forge` over OpenAI & Anthropic)
   - `agent_loop` (harness-agnostic Phase 2 tasks: `fizeau` native `fiz bench`, AGP, `herdr`, `orca`, `omnigent`)
2. **Operational & efficiency telemetry attached alongside `Quality` / `Power`**
   (never pooled into capability scores): `ttft_seconds`, `decode_tokens_per_sec`,
   `cached_read_tokens` hit ratio, and `reasoning_tokens` efficiency.
3. **Config-pinned provenance**: Every calibration entry records `(model, quant,
   thinking_style, think_mode, harness, grader_versions, schema_version)` so
   `routingquality` / `modelcatalog` never merges incompatible configurations.

### Calibration scoring (Phase 4A polish P4A-2)

Composite Quality is difficulty-weighted across canonical areas — evidence that
requires real repo execution counts for more than recall-style probes:

| Area | Weight |
| --- | --- |
| `agent_loop` | 3.0 |
| `coding` | 1.5 |
| `tool_use` | 1.5 |
| `reasoning` | 1.25 |
| `long_context` | 0.75 |
| `math` | 0.75 |

(Unknown/extra areas fall back to weight 1.0.) Raw Power uses a tiered
non-linear ladder instead of the legacy linear `floor(q/10)+1` mapping:
`>=94 → 10`, `>=88 → 9`, `>=82 → 8`, `>=75 → 7`, `>=65 → 6`, `>=55 → 5`,
`>=45 → 4`, `>=35 → 3`, `>=25 → 2`, else `1`.

Final Power is `min(raw_power, coverage_cap, weak_axis_cap)`:

- **Axis-coverage ceilings.** Single-axis runs cap at Power 5. Without
  `agent_loop` repo-execution verification, two axes cap at 6 and
  endpoint-only multi-axis runs (≥ 3 axes) cap at 7 — strong endpoint models
  lift above the legacy `local_free <= 6` ceiling, while Power 8–10 strictly
  require `agent_loop`. With `agent_loop` present, runs of ≤ 3 axes cap at 8;
  ≥ 4 axes cap at 10 only when both `coding` and `tool_use` are verified,
  otherwise 9.
- **Weak core-axis guard.** Any present `coding`, `tool_use`, or `agent_loop`
  axis scoring below 60% pins Power at ≤ 6, so high needle/recall scores cannot
  mask broken code execution or tool use.

Active ceilings surface concisely in `power_provenance.override_reason`
(alongside the `local_free` cap-lift explanation and the partial-coverage note).
The diagnostics (`raw_power`, `power_cap`, `cap_reasons`) stay Python-side on
`CalibrationSummary` only; the manifest v5 field allowlists are unchanged, so
zero extra keys ever enter emitted JSON/YAML patches.

## Why We Chose This

### Over routing calibration through `fizeau` agent wrappers
Direct export to `modelcatalog` / `catalogdist` keeps calibration decoupled
from deprecated wrappers and aligns directly with `fizeau`'s encapsulated
routing architecture.

### Over folding latency into `Power`
`fizeau`'s `routing` / `routehealth` / `routingquality` layers need capability
(`Quality` + `Power` 1–10) separated from speed/cache telemetry (`tok/s`, TTFT,
`cached_read_tokens`) to make independent cost/latency/quality routing trades.

## Consequences

**Good**: Gives `fizeau`'s encapsulated routing engine (`modelcatalog` /
`catalogdist`) reproducible, auditable empirical Quality and `Power` 1–10
inputs.

**Trade-offs**: Full calibration requires running the discriminating endpoint
and agent-loop suites; partial runs must report `axis_coverage` explicitly.

**Drift signals to watch**: Coupling calibration output to `fizeau` wrapper
formats, pooling `think` and `nothink` scores, or omitting `axis_coverage`.
