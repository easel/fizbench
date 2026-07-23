---
ddx:
  id: release-notes-v0.3.0
  links:
    - kind: informed_by
      target: product-vision
---

# Release Notes — v0.3.0

**Tag**: `v0.3.0`  
**Date**: 2026-07-22  
**GitHub**: https://github.com/easel/luce-bench/releases/tag/v0.3.0

## Summary

Standalone luce-bench is aligned with the lucebox-hub harness fork and published
as a self-contained package: ten evaluation areas, bundled model cards, agent
session replay, and optional CLI judge backends.

## Added

- Areas: `smoke`, `gsm8k`, `truthfulqa-mc1`, `hellaswag`, `longctx`, `agent`,
  `agent_recorded` (plus expanded `ds4-eval`, `code`, `forge`)
- Bundled model cards under `lucebench/_model_cards/`
- `scripts/extract-agentic-fixture.py`
- Judge backends: Anthropic API, `claude-cli`, `codex-cli`
- CLI module split: `_display`, `_preflight`, `_orchestrate`

## Changed

- README and install paths target `easel/luce-bench` (no monorepo subdirectory)
- hatch-vcs accepts both `vX.Y.Z` and `luce-bench-vX.Y.Z` tags

## Install

```bash
uvx --from "git+https://github.com/easel/luce-bench@v0.3.0" \
  luce-bench --base-url http://127.0.0.1:8000
```

## Verification

- Local pytest suite green at tag time
- CI on tag push runs ruff, pytest (3.10–3.13), wheel content checks

## Follow-up

`v0.3.1` fixes forge import on Python 3.10/3.11 (TypeAlias) and enables CI
tag triggers for PyPI publish. Prefer `v0.3.1` over `v0.3.0` for installs.
