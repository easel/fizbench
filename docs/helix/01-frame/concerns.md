---
ddx:
  id: concerns
  links:
    - kind: informed_by
      target: product-vision
---

# Project Concerns

Project Concerns declare active cross-cutting context for downstream work. They
are not principles, requirements, ADRs, test plans, or implementation tasks.

## Active Concerns

| Concern | Source | Areas | Why Active | Key Practices |
|---------|--------|-------|------------|---------------|
| language-runtime: python-uv | assumption | `area:cli`, `area:package` | Package is Python 3.10+ with `uv`/`hatch` packaging and pytest/ruff CI | Keep stdlib-first where practical; pin dev tools via `pyproject` extras; hatch-vcs tags are the version source of truth |
| architecture-style: library-cli | assumption | `area:cli`, `area:harness` | Product is an installable library + console scripts, not a service | Preserve public entry points (`luce-bench`, probe, regrade); avoid server process ownership inside the package |
| verification | library (practices) | `area:cli`, `area:harness`, `area:package` | Capability claims must match runnable tests and fixtures | Zero phantom claims; wheel must ship fixtures + model cards; CI matrix 3.10–3.13 |
| scope-discipline | assumption | `area:*` | Harness scope must not grow into a model host or full research platform | Non-goals stay in PRD; new areas need fixture ownership and a grader contract |
| o11y-report-envelope | project-local | `area:harness`, `area:cli` | Snapshots and timings are the product surface for operators | Stable per-area JSON + `_summary.md`; version banner on every run |

## Project Overrides

| Concern | Practice | Override | Authority |
|---------|----------|----------|-----------|
| language-runtime | shipped default `typescript-bun` | Use **Python + uv/hatch** | Codebase + packaging contract (`pyproject.toml`) — ADR optional |
| frontend-framework | shipped default `react-nextjs` | **None selected** — no product UI | Product is CLI-only |
| e2e-framework | shipped default `e2e-playwright` | **None selected** — no browser UI | Coverage via pytest unit + optional live endpoint runs |
| auth-provider | shipped default `auth-local-sessions` | **None selected** — no multi-tenant product auth | Endpoint auth is caller-supplied (`--auth-env`) |

## Area Labels

- `area:cli` — console scripts and argparse UX
- `area:harness` — areas, runners, graders, fixtures, snapshots
- `area:package` — packaging, PyPI, wheel contents, versioning
- `area:judge` — LLM judge backends and cache
- `area:docs` — README and HELIX artifacts

## Concern Conflicts

| Conflict | Resolution |
|----------|------------|
| Broad academic coverage vs install lightness | Prefer vendored, bounded fixtures; do not absorb full lm-eval task zoo |
| Live API judge cost vs offline CI | Default unit tests mock/seam; live judge is opt-in via env |
