---
ddx:
  id: CONTRACT-002-result-envelope
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: concerns
    - kind: enables
      target: FEAT-003
    - kind: enables
      target: FEAT-004
---

# Contract: Result envelope and metrics (v1)

**Contract ID**: CONTRACT-002  
**Type**: schema  
**Version**: v1  
**Status**: complete (as-built + metrics policy)  
**Related**: PRD FR-10..15, FR-18; `docs/metrics.md`; `schema.py` SCHEMA_VERSION=2

## Purpose

Normative fields for per-area result JSON, multi-area `_summary.json`,
and which metrics are **headline** vs **diagnostic** / **experimental**
for regression comparison.

## Scope and Boundaries

- **In scope**: external JSON consumers (shell, notebooks, lucebox
  sweeps, future baselines); field names and units; regrade mixing rules.
- **Out of scope**: full row payload of raw model `content` (opaque
  string); HTTP wire protocol; markdown layout details.
- **Owning system**: lucebench report / normalize / schema modules.

## Normative Surface

### Schema identity

| Element | Type | Required | Rules | Notes |
|---------|------|----------|-------|-------|
| `schema_version` | int | SHOULD | current canonical schema is `2` | loaders warn/refuse unknown higher |
| `fizbench_version` | string | MUST | package version string (`lucebench_version` accepted on legacy loads) | on per-area and summary |
| `grader_version` | string | SHOULD | composed from area grader constants | regrade MUST NOT mix different grader_versions in one compare row |

### Per-area result file (`<area>.json`)

Minimum fields external tools MAY rely on:

| Element | Type | Required | Rules | Notes |
|---------|------|----------|-------|-------|
| `lucebench_version` | string | yes | | |
| `area` | string | yes | area name | |
| `url` | string | yes | base URL used | |
| `model` | string | yes | model id sent | |
| `n` | int | yes | case count | |
| `pass` | int | yes | count of passed cases | |
| `pass_rate` | number | yes | **see units note** | live files may still use percent; canonical normalize uses fraction — consumers MUST document which path they use |
| `wall_total` | number | SHOULD | seconds | |
| `wall_median` | number | SHOULD | seconds | |
| `rows` | array | yes | per-case objects | |
| `thinking_control_requested` | string | MAY | `think` / `nothink` | |
| `thinking_control_honored` | bool | MAY | | |
| `contradicting_rows` | int | MAY | | |
| `host` | object | MAY | HostInfo shape (schema v2) | |

#### Per-case row (minimum)

| Element | Type | Required | Rules |
|---------|------|----------|-------|
| `case_id` or legacy `id` | string | yes | normalize prefers `case_id` |
| `pass` or legacy `graded_pass` / `ok` | bool | yes | |
| `wall_seconds` or legacy `wall_s` | number | SHOULD | |
| `content` or legacy `output` | string | MAY | model text |
| `graded` | object | MAY | grader detail |
| `error` | string/null | MAY | transport or runtime error |
| `http_status` | int | MAY | |
| `prompt_tokens` / `completion_tokens` | int | MAY | |
| `cached_read_tokens` | int\|null | MAY | extracted from `prompt_tokens_details.cached_tokens`, `cache_read_input_tokens`, or server timings |
| `reasoning_tokens` | int\|null | MAY | extracted from `completion_tokens_details.reasoning_tokens` or server fields |
| `ttft_seconds` | number\|null | MAY | streaming TTFT when `--stream` is active |
| `prefill_ms` / `decode_ms` | number\|null | MAY | server timings preferred, else derived from streaming TTFT vs wall |
| `thinking_style` | string | MAY | resolved thinking style (`openai`\|`anthropic`\|`qwen`\|`off`) |
| `timings` | object | MAY | server-surfaced |
| `cache_speedup_x` | number | MAY | **experimental** — see Metrics policy |

### Multi-area `_summary.json`

| Element | Type | Required | Rules |
|---------|------|----------|-------|
| `lucebench_version` | string | yes | |
| `name` | string | yes | snapshot name |
| `url` | string | yes | |
| `model` | string | yes | |
| `areas` | array | yes | one object per area |

#### `_summary.json` area entry

| Element | Type | Required | Rules |
|---------|------|----------|-------|
| `area` | string | yes | |
| `n` | int | yes | |
| `pass` | int | yes | |
| `rate` | number | yes | historically **percent** 0–100 in live snapshots | markdown shows percent |
| `wall_total` | number | SHOULD | |
| `wall_median` | number | SHOULD | |

### Canonical rates (normalize / regrade path)

When using `lucebench.normalize` / regrade / `schema.CanonicalResult`:

| Element | Type | Required | Rules |
|---------|------|----------|-------|
| `*_rate` fields | fraction | yes | MUST be in **[0.0, 1.0]** | markdown layer formats as percent |
| `strict_pass_rate` | fraction | headline for ds4-style areas | THE comparable accuracy score |
| `format_pass_rate` | fraction | diagnostic of extractability | not correctness |
| `semantic_hint_rate` | fraction | **diagnostic only** | MUST NOT be treated as headline |
| `semantic_pass_rate` | — | **MUST NOT** appear in new emits | always-zero historical field; normalize drops it |

### Metrics policy (normative classification)

| Metric / field | Class | Regression use |
|----------------|-------|----------------|
| Area `pass` / `pass_rate` (or `strict_pass_rate`) | **Headline** | Primary gate when `grader_version` matches |
| `format_pass_rate` | Diagnostic | Shape failures |
| `semantic_hint_rate` | Diagnostic | Near-miss only; never ship decision |
| `thinking_control_honored` | Diagnostic / verify | Think/nothink compliance |
| `cache_speedup_p50`, `cache_speedup_x`, cold/warm prefill aggregates | **Experimental** | Performance engineering only — MUST NOT be treated as capability pass criteria; schema may change without Contract major if still experimental |
| `wall_total` / `wall_median` | Operational | Latency signal; environment-dependent |

**Decision (2026-07-23):** cache-speedup fields remain **experimental**
public diagnostics for server engineers. They are not headline capability
metrics and are not required for external smoke/level1 gates.

### Regrade rules

| Rule | Normative |
|------|-----------|
| Same `grader_version` required to place two runs in one comparison row | MUST |
| Mixing grader versions silently | MUST NOT |
| Dropping dead `semantic_pass_rate` on load | MUST |

## Precedence and Compatibility

- **schema_version**: bump when CanonicalResult shape changes consumers care about.
- **grader_version**: bump per-area when extractor semantics change. Coding results record it (`code=6`, `code-exec=6`) in the area file and in envelope `metadata.grader_version`, with `reasoning_max_tokens` in the area file. Coding results without it predate version 4; regrade them before comparing.
- **Legacy vs current row keys**: normalize accepts both; new writes SHOULD use current keys (`case_id`, `pass`, `wall_seconds`).
- **pass_rate units divergence**: historical area files may store percent; canonical path uses fraction. Consumers comparing raw area JSON MUST not assume unit without checking `schema_version` / producer version. Prefer regrade/normalize for cross-run compare.

## Error Semantics

| Condition | Outcome | Recovery |
|-----------|---------|----------|
| Unknown higher `schema_version` | loader warn or refuse | upgrade consumer |
| Missing `rows` | treat as incomplete result | re-run area |
| Judge failed / unjudged agent_recorded | `pass` may reflect judged subset; see area summary `n_judged` | check judge credentials |

## Examples

```json
{
  "lucebench_version": "0.3.2",
  "name": "lab-level1",
  "url": "http://127.0.0.1:8000",
  "model": "my-model",
  "areas": [
    {
      "area": "smoke",
      "n": 3,
      "pass": 3,
      "rate": 100.0,
      "wall_total": 2.3,
      "wall_median": 0.3
    }
  ]
}
```

## Non-Normative Notes

- Human-oriented metric prose: `docs/metrics.md`.
- HostInfo field list mirrors `/props.host` where available.
- Full row dumps include request/response for diagnosis; size can be large.

## Validation Checklist

- [x] Normative fields and rules are explicit.
- [x] Compatibility and precedence rules are explicit.
- [x] Error handling is explicit.
- [x] Tests derivable from normalize/regrade/schema tests.
- [x] Experimental metrics labeled so they cannot be mistaken for headlines.
