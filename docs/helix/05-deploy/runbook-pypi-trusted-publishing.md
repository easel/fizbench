---
ddx:
  id: runbook-pypi-trusted-publishing
  links:
    - kind: informed_by
      target: product-vision
    - kind: informed_by
      target: alignment-external-release
---

# Runbook — PyPI trusted publishing

**Status**: blocked on human PyPI configuration (2026-07-23)  
**Symptom**: tag CI `publish` job fails; package absent on pypi.org  
**Error** (tag `v0.3.2` run):

```text
invalid-publisher: valid token, but no corresponding publisher
(Publisher with matching claims was not found)
```

## What already works

| Piece | State |
|-------|--------|
| GitHub Environment `pypi` | exists (`repos/easel/luce-bench/environments`) |
| Workflow job `publish` | `.github/workflows/ci.yml` — `id-token: write`, `environment: pypi` |
| Trigger | `push` tags matching `v*` |
| Test matrix on tag | green on v0.3.2 |
| Package on PyPI / TestPyPI | **404 — not published** |
| Distribution name | **`lucebench`** (no hyphen; matches import package) |
| GitHub repository | still `easel/luce-bench` (hyphenated clone path) |

## OIDC claims from failed run (configure publisher to match)

GitHub **repository** claim stays hyphenated even though the PyPI
**project** name is unhyphenated:

| Claim | Value |
|-------|--------|
| `repository` | `easel/luce-bench` |
| `repository_owner` | `easel` |
| `repository_owner_id` | `94159` |
| `workflow_ref` | `easel/luce-bench/.github/workflows/ci.yml@refs/tags/…` |
| `environment` | `pypi` |
| `ref` | `refs/tags/v…` |

## Operator steps (human)

### 1. Create pending trusted publisher on PyPI

Project name does not exist yet — use **Publishing → Pending publishers** (or project create flow):

1. Sign in as the intended package owner at https://pypi.org/
2. Account settings → **Publishing** → **Add a new pending publisher**
3. Fill:

| Field | Value |
|-------|--------|
| PyPI Project Name | `lucebench` |
| Owner | `easel` |
| Repository name | `luce-bench` |
| Workflow name | `ci.yml` |
| Environment name | `pypi` |

4. Save. Do **not** leave Environment blank — the workflow sets `environment: pypi`.

Reference: https://docs.pypi.org/trusted-publishers/

### 2. Re-run publish

After the pending publisher exists, either:

```bash
# Re-run the failed tag workflow (preferred if commit is still the tag tip)
gh run rerun 29972712802 --failed

# Or move the tag to current main and push (only if intentional)
# git tag -f v0.3.2 && git push -f origin v0.3.2
```

Or cut a new patch tag after docs land:

```bash
git tag v0.3.3 && git push origin v0.3.3
```

### 3. Verify

```bash
curl -sS https://pypi.org/pypi/lucebench/json | python3 -c 'import sys,json; print(json.load(sys.stdin)["info"]["version"])'
uvx lucebench --version
```

### 4. Flip README primary install

Once verify succeeds, README “Install” may lead with bare `uvx lucebench` / `pip install lucebench`. Until then, keep **git pin as primary** (see current README).

## Non-goals

- Do not commit API tokens or long-lived PyPI passwords.
- Do not switch the workflow to TestPyPI unless deliberately staging (would need a second publisher + `repository-url`).

## Troubleshooting

| Symptom | Likely cause |
|---------|----------------|
| `invalid-publisher` | Pending publisher missing or Environment/Workflow name mismatch |
| `invalid-publisher` after rename | Workflow file renamed without updating PyPI publisher |
| Publish skipped | Tag does not match `v*` or push was not a tag event |
| Tests fail on tag | Fix main first; re-tag |

## Done when

- [ ] `https://pypi.org/p/lucebench` returns 200
- [ ] `uvx lucebench --version` resolves from PyPI without `--from git+…`
- [ ] README primary install path updated
