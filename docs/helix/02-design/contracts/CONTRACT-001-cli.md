---
ddx:
  id: CONTRACT-001-cli
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: competitive-analysis
    - kind: enables
      target: FEAT-001
    - kind: enables
      target: FEAT-002
    - kind: enables
      target: FEAT-003
---

# Contract: CLI surface (v1)

**Contract ID**: CONTRACT-001  
**Type**: CLI  
**Version**: v1  
**Status**: active (`fizbench` v0.3.0+)  
**Related**: PRD FR-1..5; FEAT-001..003, FEAT-005, FEAT-006; levels module

## Purpose

Normative CLI flags and subcommands an operator or shell automation can
rely on for endpoint capability runs without reading `cli.py`.

## Scope and Boundaries

- **In scope**: console scripts `fizbench` (primary), `fizbench-probe`,
  `fizbench-report`, `fizbench-regrade`, and back-compat aliases (`lucebench`,
  `luce-bench`, `lucebench-probe`, `luce-bench-probe`, `lucebench-report`,
  `luce-bench-report`, `lucebench-regrade`, `luce-bench-regrade`); subcommands
  `snapshot`, `report`, `regrade`, `submit-baseline`; primary bench flags
  listed below; progressive levels; `--areas all` membership policy.
- **Out of scope**: exact HTTP request body shapes; library import
  stability (provisional — separate future contract); probe CLI full
  flag set (documented by `--help`); judge backend env var catalogs.
- **Owning system**: `fizbench` package entry points.

## Normative Surface

### Entry points (MUST exist)

| Element | Type / Shape | Required | Rules | Notes |
|---------|---------------|----------|-------|-------|
| `fizbench` | console script | yes | maps to `fizbench.cli:main` | primary CLI |
| `fizbench-probe` | console script | yes | `fizbench.probe:main` | primary probe |
| `fizbench-report` | console script | yes | `fizbench.report:main` | primary report |
| `fizbench-regrade` | console script | yes | `fizbench.regrade:main` | also `fizbench regrade` |
| `lucebench`, `luce-bench` | console script | yes | alias of `fizbench` | back-compat |
| `lucebench-probe`, `luce-bench-probe` | console script | yes | alias of `fizbench-probe` | back-compat |
| `lucebench-report`, `luce-bench-report` | console script | yes | alias of `fizbench-report` | back-compat |
| `lucebench-regrade`, `luce-bench-regrade` | console script | yes | alias of `fizbench-regrade` | back-compat |

### Subcommands (first argv token)

| Element | Required | Rules |
|---------|----------|-------|
| `regrade` | optional | delegates to regrade CLI |
| `snapshot` | optional | progressive level capture; see Snapshot section |
| `report` | optional | report generation from stored results |
| `submit-baseline` | optional | baseline contribution helper |

When the first token is not a subcommand, the **primary bench** parser
applies.

### Primary bench — targeting

| Element | Type | Required | Rules | Notes |
|---------|------|----------|-------|-------|
| `--base-url` / `--url` | URL string | no | default `http://127.0.0.1:8080` | aliases same dest |
| `--model` | string | no | default `default` → auto-resolve via `/v1/models` when single model | multi-model gateways need explicit id |
| `--auth-env` | env var name | no | bearer token from that env | e.g. `OPENROUTER_API_KEY` |
| `--timeout` | int seconds | no | default `300` | per-request wall |
| `--no-preflight` | flag | no | skip liveness / models / props | chaos / fixtures |
| `--list-models` | flag | no | print model ids, exit; no banner | machine-readable |
| `--version` | flag | no | print version and exit | |

### Primary bench — area selection

| Element | Type | Required | Rules | Notes |
|---------|------|----------|-------|-------|
| `--areas` | string | no | default when omitted: `smoke` | comma list or literal `all` |
| `--area` | enum | no | **deprecated**; MUST NOT combine with `--areas` | prints deprecation note |
| Valid area names | enum | — | `smoke`, `ds4-eval`, `gsm8k`, `truthfulqa-mc1`, `hellaswag`, `code`, `code-exec`, `longctx`, `agent`, `agent_recorded`, `agent_recorded_v1`, `forge` | unknown name → argparse error; `code-exec` aliases `code` |

#### `--areas all` membership (normative policy)

When `--areas all` is set, the harness MUST run exactly this ordered set
(implementation may reorder only if documented; current code uses this
order):

1. `smoke`
2. `ds4-eval`
3. `gsm8k`
4. `truthfulqa-mc1`
5. `hellaswag`
6. `code`
7. `longctx`
8. `agent`
9. `forge`

MUST NOT include `agent_recorded` or `agent_recorded_v1` in `all`.

**Rationale (non-normative):** side effects (service restart option,
judge cost/billing). Operators MUST pass `--areas agent_recorded`
explicitly.

### Primary bench — output and limits

| Element | Type | Required | Rules | Notes |
|---------|------|----------|-------|-------|
| `--name` | string | no | snapshot subdir label under `--out-dir` | multi-area runs write under `<out-dir>/<name>/` |
| `--out-dir` | path | no | default `./snapshots` | |
| `--questions` | int | no | first N cases after filters | |
| `--case-id` | string | no | single case by id | |
| `--case-index` | int | no | single case by index | |
| `--sources` | string | no | comma source filter | area-dependent |
| `--json-out` | path | no | write row array for single-area style runs | |
| `--no-fail-fast` | flag | no | continue after connection errors in multi-area | default fail-fast on |
| `--parallel` | int | no | default `1`; MUST be ≥ 1 | raise only for stateless gateways |

### Primary bench — sampling, streaming, and thinking (optional)

| Element | Type | Required | Rules |
|---------|------|----------|-------|
| `--stream` / `--no-stream` | flag | no | default `False` (non-streaming); `--stream` enables SSE TTFT & prefill/decode timing |
| `--temperature`, `--top-p`, `--top-k` | number | no | omit from request when unset (server defaults) |
| `--no-card-sampling` | flag | no | do not apply model-card sampling block |
| `--think` / `--no-think` | flag | no | force think mode |
| `--thinking-style` | `auto`\|`openai`\|`anthropic`\|`qwen`\|`off` | no | default `auto`; sends only the matching provider parameter |
| `--prompt-thinking-control` | `auto`\|`on`\|`off` | no | default `auto` |
| `--reasoning-effort` | `low`\|`medium`\|`high` | no | default `high`; used by `openai` thinking style |
| `--thinking-budget-tokens` | int | no | Anthropic-shape budget when think (`anthropic` style) |
| `--client-thinking-budget` | int | no | client abort mode — separate benchmark mode (auto-enables streaming) |
| `--longctx-tier` | `quick`\|`full` | no | default `full` (32k–256k); `quick` selects 32k & 64k |
| `--forge-transport` | `auto`\|`openai`\|`anthropic` | no | default `auto` (`openai` stdlib `/v1/chat/completions` except `api.anthropic.com`) |

### agent_recorded-only flags

| Element | Type | Required | Rules |
|---------|------|----------|-------|
| `--no-agent-recorded-restart` | flag | no | default restart **on** for agent_recorded |
| `--agent-recorded-replay-mode` | `sequential`\|`exact-repeat` | no | default `sequential` |

### Version banner

On primary bench runs (not `--list-models`), the harness MUST print as
the first stdout line:

```text
[fizbench] v<version>
```

where `<version>` is the package version (hatch-vcs / installed dist).

### Snapshot subcommand

Invocation: `lucebench snapshot …`

| Element | Type | Required | Rules |
|---------|------|----------|-------|
| `--level` | `level0`\|`level1`\|`level2`\|`level3` | **yes** | see level table |
| `--base-url` / `--url` | URL | **yes** | |
| `--out-dir` | path | no | default `./snapshots` |
| `--name` | string | no | explicit dir name; else auto-derived |
| `--label` | string | no | default `profile` for auto name |
| `--host-info` | path | no | JSON override for host probe |
| `--model`, `--timeout`, `--max-tokens`, `--reasoning-max-tokens`, think/sampling, `--auth-env`, `--no-fail-fast`, `--prompt-thinking-control` | as primary | no | forwarded to area runs |
| `--baselines` | flag | no | MUST refuse unless `--level level3` | guard for baselines promote |

#### Level → area mapping (normative)

| Level | `(area, n_cap)` — `n_cap` null means all cases |
|-------|--------------------------------------------------|
| `level0` | (smoke, null) |
| `level1` | (smoke, null), (code, 5), (gsm8k, 5), (agent, 2), (longctx, 1) |
| `level2` | smoke, code, gsm8k, truthfulqa-mc1, hellaswag, agent, longctx — all null caps |
| `level3` | level2 areas + (ds4-eval, null), (agent_recorded, null), (forge, null) |

**Policy note:** `level3` MUST include `agent_recorded` even though
`--areas all` excludes it. Snapshot levels and `all` are different
product surfaces.

### Snapshot directory contents (minimum)

A completed snapshot under `<out-dir>/<name>/` MUST include:

| Path | Rules |
|------|-------|
| per-area `<area>.json` | one file per run area |
| `_summary.json` | roll-up (see CONTRACT-002) |
| `_summary.md` | human table |
| `command.sh` | replayable invocation |

SHOULD include when available: `host.json`, `props.json`, `config.json`,
`bench.stdout`, `bench.stderr`.

## Precedence and Compatibility

- **Versioning**: Contract version `v1` tracks stable external CLI.
  Breaking flag renames require Contract major bump + deprecation window.
- **Deprecated**: `--area` remains accepted in v1 with stderr note.
- **`--areas` vs `--area`**: mutual exclusion; error if both set.
- **Default area**: when neither set → `smoke`.
- **Compatibility**: git-tagged releases and (when live) PyPI versions
  with the same major Contract claim SHOULD honor this surface.

## Error Semantics

| Condition | Outcome | Retry | Recovery |
|-----------|---------|-------|----------|
| Unknown `--areas` name | argparse error, non-zero | no | fix name |
| `--areas` + `--area` | argparse error | no | use `--areas` only |
| `--parallel` < 1 | argparse error | no | set ≥ 1 |
| Connection refused (default fail-fast) | abort multi-area early, non-zero | yes after fix URL | check `--base-url` |
| Preflight failure | non-zero before cases | yes | `--no-preflight` only if intentional |
| `--baselines` without level3 | non-zero before run | no | pass `--level level3` |
| Empty `/v1/models` with `--list-models` | exit 1 | yes | fix server |

## Examples

```bash
# Default smoke
lucebench --base-url http://127.0.0.1:8000

# Explicit multi-area without agent_recorded
lucebench --areas all --name lab1 --base-url http://127.0.0.1:8000

# Explicit expensive area
lucebench --areas agent_recorded --base-url http://127.0.0.1:8000

# Progressive gate
lucebench snapshot --level level1 --base-url http://127.0.0.1:8000 --name post-pr
```

## Non-Normative Notes

- Implementation lives in `src/fizbench/cli.py`, `snapshot.py`, `levels.py`
  (`lucebench` console scripts and `lucebench` package shim remain back-compat
  aliases).
- Help text for `--areas all` may lag the full area list; membership
  table above is authoritative for this Contract.
- PyPI install path is an ops concern (runbook), not CLI shape.

## Validation Checklist

- [x] Normative fields and rules are explicit.
- [x] Compatibility and precedence rules are explicit.
- [x] Error handling is explicit.
- [x] Tests can be derived (CLI help / argparse / levels unit tests).
- [x] Non-normative notes separated.
