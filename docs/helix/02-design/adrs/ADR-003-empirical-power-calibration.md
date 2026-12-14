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

# ADR-003: Multi-Axis Empirical `Power` 1–10 Calibration for `fizeau` `models.yaml`

## Problem

`fizeau` routes tasks across models using `models.yaml` (`Power` 1–10 and
quality/capability metadata). Hand-guessed `Power` ratings drift quickly across
new open-weight releases, quantizations (`Q4_K_M`, `Q8_0`), thinking modes, and
long-context degradation, while collapsing everything into a single ungrounded
number hides critical weaknesses (e.g., strong short math but broken tool calls
or 128k context collapse).

## Decision

We will compute `Power` (integer/decimal scale `1.0`–`10.0`) empirically from a
explicitly weighted multi-axis capability profile derived from discriminating
`fizbench` and `fizeau` suites, and export both the composite `Power` score and
per-axis breakdown for `fizeau` `models.yaml`:

1. **Five capability axes (each normalized to `[0.0, 1.0]` from `grader_version`-pinned runs)**:
   - `reasoning` (`ds4-eval`)
   - `coding` (`code-exec` unit-test execution)
   - `long_context` (`longctx` 32k–256k needle/fact recall)
   - `tool_use` (`forge` over OpenAI & Anthropic)
   - `agent_loop` (`fizeau` `fiz bench` multi-file tasks)
2. **Operational & efficiency telemetry attached alongside `Power`** (never pooled
   into quality pass rates): `ttft_seconds`, `decode_tokens_per_sec`,
   `cached_read_tokens` hit ratio, and `reasoning_tokens` efficiency.
3. **Config-pinned provenance**: Every `Power` score records `(model, quant,
   thinking_style, think_mode, grader_versions, schema_version)` so scores across
   incompatible modes (e.g., `think` vs `nothink`) are never silently merged.

## Why We Chose This

### Over single-benchmark ranking (e.g., `ds4-eval` alone)
A model that scores well on single-turn math can fail tool-calling schemas or
multi-file edits. Multi-axis calibration exposes axis-level bottlenecks while
producing a grounded `Power` 1–10 summary for routing.

### Over folding latency into `Power`
Routing needs *capability* (`Power` 1–10) separated from *speed/cost* (`tok/s`,
TTFT, cache hit rate) so fast-but-weak models do not masquerade as high-Power
models.

## Consequences

**Good**: Gives `fizeau` `models.yaml` reproducible, auditable `Power` values
backed by `result-schema.md` evidence.

**Trade-offs**: Full `Power` calibration requires running the discriminating
suites (`Phase 1B` + `Phase 2`); partial runs must report axis coverage
explicitly rather than extrapolating missing axes.

**Drift signals to watch**: Pooling `think` and `nothink` scores into one
`Power` entry, or emitting `Power` without recording which axes were actually
measured.
