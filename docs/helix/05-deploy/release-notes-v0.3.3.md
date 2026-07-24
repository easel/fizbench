---
ddx:
  id: release-notes-v0.3.3
  links:
    - kind: informed_by
      target: product-vision
    - kind: informed_by
      target: competitive-analysis
---

# Release Notes — v0.3.3

**Tag**: `v0.3.3`  
**Date**: 2026-07-24  
**GitHub**: https://github.com/easel/lucebench/releases/tag/v0.3.3  
**PyPI**: https://pypi.org/project/lucebench/0.3.3/

## Summary

First public **PyPI** release under the unified name **`lucebench`**. Package
name, primary CLI, and GitHub repository all match; trusted publishing is live.

## Added / Changed

- Distribution rename: `luce-bench` → **`lucebench`** (hyphen CLI aliases kept)
- GitHub repository: `easel/luce-bench` → **`easel/lucebench`**
- HELIX: competitive analysis, CLI/result contracts, P0 FEAT/US, PyPI runbook
- README install path: bare `uvx lucebench` / `pip install lucebench`

## Install

```bash
uvx lucebench --base-url http://127.0.0.1:8000
pip install lucebench==0.3.3
```

## Verification

- CI on tag: pytest 3.10–3.13, wheel fixture check, publish green
- https://pypi.org/pypi/lucebench/json reports version `0.3.3`
