---
ddx:
  id: release-notes-v0.3.1
  links:
    - kind: informed_by
      target: product-vision
---

# Release Notes — v0.3.1

**Tag**: `v0.3.1`  
**Date**: 2026-07-22  
**GitHub**: https://github.com/easel/luce-bench/releases/tag/v0.3.1

## Summary

Hotfix on v0.3.0: forge area imports cleanly on Python 3.10/3.11, and CI
runs on version tags so trusted-publishing can fire.

## Fixed

- Vendored forge `LLMResponse` type alias no longer uses PEP 695 syntax
- GitHub Actions `on.push.tags: ["v*"]` so publish job is reachable

## Install

```bash
uvx --from "git+https://github.com/easel/luce-bench@v0.3.1" \
  luce-bench --base-url http://127.0.0.1:8000
```

# v0.3.2

Exclude hatch-generated `_version.py` from ruff format so tag CI stays green.
