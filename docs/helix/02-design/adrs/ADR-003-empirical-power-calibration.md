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

1. **Six core capability axes (normalized `[0.0, 1.0]` from `grader_version`-pinned
   runs; these are exactly `fizbench.calibrate.CORE_AXES`)**:
   - `reasoning` (`ds4-eval`)
   - `coding` (`code-exec` unit-test execution)
   - `long_context` (`longctx` 32k–256k needle/fact recall)
   - `tool_use` (`forge` over OpenAI & Anthropic)
   - `agent_loop` (harness-agnostic Phase 2 tasks: `fizeau` native `fiz bench`, AGP, `herdr`, `orca`, `omnigent`)
   - `math` (grade-school math word problems, e.g. `gsm8k`)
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

**Unrounded threshold evaluation.** All threshold checks — the `<60.0%`
weak-axis guard below and every `quality_to_raw_power` ladder rung above —
evaluate **unrounded** per-area percentages and the **unrounded** composite
Quality. The 1-decimal rounding (`round(v, 1)`) is applied only when emitting
display metrics (e.g. `power_provenance.benchmarks`, summary `quality`), so a
score like `59.96%` can display as `60.0` yet still trip the weak-axis guard,
and a composite of `93.96%` stays raw tier 9 even though it displays as `94.0`.

Final Power is `min(raw_power, coverage_cap, weak_axis_cap)`:

- **Axis-coverage ceilings.** Single-axis runs cap at Power 5. Without
  `agent_loop` repo-execution verification, two axes cap at 6 and
  endpoint-only multi-axis runs (≥ 3 axes) cap at 7 — strong endpoint models
  lift above the legacy `local_free <= 6` ceiling, while Power 8–10 strictly
  require `agent_loop`. With `agent_loop` present, runs of ≤ 3 axes cap at 8;
  ≥ 4 axes cap at 10 only when both `coding` and `tool_use` are verified,
  otherwise 9.
- **Weak core-axis guard.** Any present `coding`, `tool_use`, or `agent_loop`
  axis scoring below 60% (unrounded) pins Power at ≤ 6, so high needle/recall
  scores cannot mask broken code execution or tool use.

Canonical `CORE_AXES` handling differs by layer, deliberately:

- `coverage_power_cap` intersects present axes with canonical `CORE_AXES`, so
  unknown/custom benchmark areas never inflate the coverage count or lift a run
  into a higher cap.
- The Python Quality API (`compute_quality` / `compute_power`) weights known
  areas per the table above and falls back to a default weight of `1.0` for
  unknown/custom areas, so custom-area evidence still contributes to composite
  Quality.
- The CLI drops non-canonical areas during aggregation (`--area`/`--areas`
  selection plus `normalize_area` mapping): rows whose area is not a known
  alias never enter calibration groups at all.

Active ceilings surface concisely in `power_provenance.override_reason`
(alongside the `local_free` cap-lift explanation and the partial-coverage note).
The diagnostics (`raw_power`, `power_cap`, `cap_reasons`) stay Python-side on
`CalibrationSummary` only; the manifest v5 field allowlists are unchanged, so
zero extra keys ever enter emitted JSON/YAML patches. `grader_version` clash
checking is likewise scoped per `(group, area)` on incoming CONTRACT-003
evidence rows — distinct areas naturally ship distinct grader versions, and a
clash raises only within one model variant × area bucket — while the emitted
manifest v5 YAML patches keep the strict v5 schema fields only (zero extra
fields).

### CalibrationRecord export (`easel/fizeau` v0.18.0, item 152)

Alongside the manifest v5 patch document, `fizbench-calibrate` can emit the
`[]modelcatalog.CalibrationRecord` list consumed by `fizeau` v0.18.0's
`internal/modelcatalog.ApplyCalibration` (`build_calibration_records` /
`validate_calibration_records` in `src/fizbench/calibrate.py`, rendered with
stdlib-only JSON (`allow_nan=False`) and YAML formatters). Each record mirrors
the Go struct exactly:

- `model_id`: trimmed non-empty group model.
- `quant_label`: omitted unless an explicit row-level `quant` metadata value is
  present or a non-empty `--quant-label` override (stripped) is given; the
  `group_key` `"default"` placeholder and `"unknown"` never fabricate a label,
  and a row's `backend` alone is **never** promoted into `quant_label`
  (backends may pool under one group without quantizing it). Whitespace-only
  overrides are rejected (CLI exit `2`). More than one distinct explicit quant
  inside a single group raises `ValueError`; `group_key` grouping itself is
  unchanged (Go `omitempty`).
- `quality`: the **unrounded** area pass rate / composite percentage divided by
  `100.0`, cleanly rounded to 6 decimals, within `[0.0, 1.0]`.
- `n_graded`: int > 0; areas with no graded items are skipped entirely.
- `speed_tokens_per_sec`: emitted only when measured from timing plus
  output-token fields on the input envelopes, from a **single provenance per
  record**: decode-only token-weighted `sum(tokens)/sum(decode_s)` first, then
  the arithmetic mean of server-reported `decode_tokens_per_sec` when every
  row carries one, else wall-clock weighted `sum(tokens)/sum(wall_s)`
  (`wall_seconds`/`latency_s`/`wall_ms`). Decode-only and wall-clock
  measurements are never averaged together; mixed-provenance composites omit
  the field rather than fabricate a blended rate. Rounded values normalize
  `-0.0` to `0.0`; never fabricated.
- `suite`: `f"{suite_prefix}/{area}"` per graded area **plus** one
  `f"{suite_prefix}/composite"` record per calibration group, each suffixed
  `:think-on`/`:think-off` when the resolved thinking mode is `on`/`off` so
  both variants never overwrite each other in `ApplyCalibration`'s
  `(suite, quant_label)` deduplication. Default `suite_prefix = "fizbench"`;
  prefixes that are empty or contain whitespace, `:`, or `#` are rejected
  because they would spoof or corrupt the `:think-on`/`:think-off` suffixes.
  When distinct calibration groups would collapse onto duplicate
  `(model_id, suite, quant_label)` slots — differing `thinking_style`, a global
  `--quant-label` override masking differing backends/quants, or unknown think
  mode — `build_calibration_records` raises `ValueError` with guidance to
  narrow via `--thinking-mode`/`--quant` or drop the override instead of
  emitting records that overwrite each other downstream.
- `captured_at`: strict Go `time.RFC3339` grammar
  `YYYY-MM-DDTHH:MM:SS[.fraction{1,9}](Z|±HH:MM)` — no stripping, padding,
  space separators, lowercase `t`/`z`, or missing seconds — with manual
  calendar, clock, and offset-range validation (works identically on Python
  3.10–3.13+); precedence is explicit
  `--captured-at`, else the latest valid input-envelope timestamp normalized to
  UTC, else current UTC time.
- `method`: always the exact literal `"empirical_calibration"` required by
  `fizeau` v0.18.0 validation.

CLI flags (all opt-in; behavior without them is unchanged): `--records-out
<path>` writes the validated record list (JSON or YAML inferred from the
`.yaml`/`.yml` vs `.json` extension, overridable with `--records-format`)
and exits `2` when `validate_calibration_records` reports any error;
`--suite-prefix`, `--quant-label`, and `--captured-at` control naming, the
quantization label, and the capture timestamp respectively; all three reject
malformed values with exit `2` (empty/whitespace prefix, whitespace-only label,
non-strict timestamp). Validation enforces
the strict field allowlist, type/range rules (`bool` never counts as a number),
strict RFC 3339 timestamps, duplicate-slot conflicts keyed by
`(model_id, suite, quant_label)` **regardless of `captured_at`** (distinguishing
an "exact duplicate record" from a "colliding entry sharing the same slot",
since `ApplyCalibration` dedups per model by `(suite, quant_label)` and a
differing timestamp cannot save both), and zero content-leak keys or sensitive
substrings. The manifest v5 patch path (`--output`, field allowlists,
`validate_calibration_patch`) is untouched and stays byte-compatible.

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
