---
ddx:
  id: FEAT-006
  authoring:
    home: repo
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: feature-registry
    - kind: depends_on
      target: CONTRACT-001-cli
    - kind: depends_on
      target: CONTRACT-002-result-envelope
    - kind: depends_on
      target: ADR-004-stdlib-core-and-thinking-style
---

# Feature Specification: FEAT-006 — Streaming Telemetry, Cache/Reasoning Tokens & Thinking Style

**Feature ID**: FEAT-006  
**Priority**: P0  
**Owner**: maintainers  
**Covered PRD Subsystem(s)**: Endpoint targeting, Transports, and Thinking Style; Telemetry, Result Envelope, and Reports  
**Covered PRD Requirements**: FR-2, FR-4, FR-5, FR-6, FR-7  
**Cross-Subsystem Rationale**: Wire-level `--thinking-style` and `--stream` transport selection directly govern the telemetry (`ttft_seconds`, `prefill_ms`, `decode_ms`, `cached_read_tokens`, `reasoning_tokens`) persisted in row outputs and reports.

## Overview

Phase 1A modernization of `runner.py`, `cli.py`, `snapshot.py`, and
`report.py` so `fizbench` defaults to non-streaming requests while offering
`--stream` for TTFT and prefill-vs-decode timing, captures `cached_read_tokens`
and `reasoning_tokens` across OpenAI and local server schemas, and selects a
single provider-appropriate thinking parameter via `--thinking-style`.

## Requirements

### Streaming & Timing
- **TEL-01**: Non-streaming (`stream=False`) MUST remain the default behavior for both `cli.py` and `run_case`.
- **TEL-02**: `--stream` enables SSE streaming, capturing `ttft_seconds` on the first non-empty content or reasoning delta and computing client-observed `prefill_ms` / `decode_ms` / `decode_tokens_per_sec` when server `timings` are absent.
- **TEL-03**: When server `usage.timings` (or top-level `timings`) provides `prefill_ms` / `decode_ms` / `decode_tokens_per_sec` (or llama.cpp `prompt_ms` / `predicted_ms` / `predicted_per_second`), server metrics take precedence.

### Token Telemetry
- **TEL-04**: Runner MUST extract and persist `cached_read_tokens` from `usage.prompt_tokens_details.cached_tokens`, `usage.input_tokens_details.cached_tokens`, `usage.cache_read_input_tokens`, `usage.cached_read_tokens`, `usage.cached_tokens`, and `timings.prompt_n_cached` / `timings.cache_n`.
- **TEL-05**: Runner MUST extract and persist `reasoning_tokens` from `usage.completion_tokens_details.reasoning_tokens`, `usage.output_tokens_details.reasoning_tokens`, `usage.reasoning_tokens`, and `usage.thinking_tokens`.
- **TEL-06**: `CanonicalRow`, `normalize.py`, `_display.py`, and `report.py` persist and surface `cached_read_tokens` and `reasoning_tokens` totals and `ttft_median`.

### Thinking Style
- **THK-01**: `--thinking-style` accepts `auto|openai|anthropic|qwen|off` (default `auto`).
- **THK-02**: `qwen` emits `chat_template_kwargs.enable_thinking`; `openai` emits `reasoning_effort`; `anthropic` emits `thinking` (with `budget_tokens` if set); `off` emits none of them. Requests MUST NOT emit all three simultaneously.
- **THK-03**: `auto` resolves deterministically from model card, `--thinking-budget-tokens`, URL host, model id, and `/props` capability flags.

### Runtime Footprint
- **PKG-01**: Core runtime remains stdlib-only (`dependencies = []`); `anthropic` is optional under `[project.optional-dependencies]`.
