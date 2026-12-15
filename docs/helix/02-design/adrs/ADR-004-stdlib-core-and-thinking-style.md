---
ddx:
  id: ADR-004
  authoring:
    home: repo
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: concerns
    - kind: informs
      target: FEAT-005
    - kind: informs
      target: FEAT-006
    - kind: informs
      target: CONTRACT-001-cli
    - kind: informs
      target: CONTRACT-002-result-envelope
---

# ADR-004: Stdlib-Only Core Runtime & Explicit Per-Provider `--thinking-style`

## Problem

Two issues blocked `lucebench` from serving cleanly as an agent- and
model-agnostic benchmark harness across OpenAI, Anthropic, and local servers:

1. **Hard dependency bloat**: Requiring `anthropic>=0.40.0` as a mandatory core
   runtime dependency pulled in `pydantic`, `httpx`, and `anyio` even when
   running standard OpenAI-compatible or local endpoint sweeps.
2. **Simultaneous multi-provider thinking parameters**: `runner.py` previously
   sent `chat_template_kwargs`, `thinking`, and `reasoning_effort` together on
   every `/v1/chat/completions` request. Strict provider endpoints (OpenAI API,
   Anthropic gateways, strict local servers) reject unrecognized parameters with
   HTTP 400.
3. **Default streaming behavior**: Streaming was forced on by default without a
   CLI opt-in toggle, complicating debugging and non-streaming server paths.

## Decision

1. **Stdlib-only core (`dependencies = []`)**: Move `anthropic>=0.40.0` out of
   core `dependencies` into `[project.optional-dependencies]` (`forge`, `judge`).
   Core CLI, runner, areas, normalization, snapshot, and reporting run on Python
   stdlib only.
2. **Explicit `--thinking-style` (`auto|openai|anthropic|qwen|off`)**:
   - `qwen`: sends `chat_template_kwargs: {"enable_thinking": bool(think)}`.
   - `openai`: sends `reasoning_effort: <tier>|"none"`.
   - `anthropic`: sends `thinking: {"type": "enabled"|"disabled", ...}`.
   - `off`: sends none of the three thinking parameters.
   - `auto` (default): deterministically selects the single best matching style
     from model card metadata, `--thinking-budget-tokens`, URL host, model id,
     and server `/props` capability flags.
3. **Non-streaming default + `--stream` opt-in**: Preserve non-streaming
   (`stream=False`) as the default for both `cli.py` and `run_case`, while
   `--stream` enables SSE streaming for TTFT and client-observed prefill/decode
   timing (and auto-enables when `--client-thinking-budget` requires streaming).

## Why We Chose This

### Over "send all parameters and hope servers ignore extras"
Strict OpenAI and Anthropic endpoints reject unknown body keys; deterministic
per-provider style selection is mandatory for provider-agnostic benchmarking.

### Over requiring SDKs for every provider
Using stdlib `urllib.request` keeps `uvx fizbench` fast, inspectable, and
zero-dependency across Python 3.10–3.13.

## Consequences

**Good**: Clean installs (`dependencies = []`), zero 400 errors from stray
thinking keys, predictable non-streaming default, and accurate TTFT/cache/
reasoning token telemetry when requested.

**Trade-offs**: Legacy `forge` Anthropic-SDK path requires `fizbench[forge]`
until Slice 1B adds the stdlib OpenAI tool-calling transport (`FEAT-007`).

**Drift signals to watch**: Re-adding third-party packages to `[project].dependencies`
or re-introducing simultaneous `chat_template_kwargs` + `thinking` +
`reasoning_effort` keys in one request body.
