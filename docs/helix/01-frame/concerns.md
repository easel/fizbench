---
ddx:
  id: concerns
  links:
    - kind: informed_by
      target: product-vision
---

# Project Concerns

Project Concerns declare active cross-cutting context for downstream work.

## Active Concerns

| Concern | Source | Areas | Why Active | Key Practices |
|---------|--------|-------|------------|---------------|
| language-runtime: python-uv | project | `area:cli`, `area:package` | Package is Python 3.10+ with `uv`/`hatch` packaging and pytest/ruff CI | Core runtime MUST stay stdlib-only (`dependencies = []`); pin optional SDKs (`anthropic`) under `[project.optional-dependencies]`; keep version consistent across `pyproject.toml` and `fizbench.__version__` |
| architecture-style: library-cli | project | `area:cli`, `area:harness` | Product is an installable library + console scripts, not a service | Preserve primary (`fizbench`, `fizbench-probe`, `fizbench-report`, `fizbench-regrade`) and back-compat (`lucebench`, `luce-bench`, …) entry points; avoid owning server processes |
| verification | library (practices) | `area:cli`, `area:harness`, `area:package` | Capability claims must match runnable tests and fixtures | Zero phantom claims; wheel must ship fixtures + model cards; `pytest` + `ruff check` + `ruff format --check` green |
| scope-discipline | project | `area:*` | 4-repo boundary between `freehold`, `fizbench`, `fizeau`, and `erg` | `fizbench` owns endpoint suites + calibration export to `fizeau` `modelcatalog`/`catalogdist`; `fizeau` owns encapsulated routing/selection (`modelcatalog`, `modeleligibility`, `routing`, `quota`, `routehealth`, `routingquality`, `catalogdist`) and native engine (`cmd/benchscore`/`fiz bench`), with zero coupling to legacy `fizeau` wrappers; `freehold` owns serving; `erg` owns workflow orchestration |
| o11y-report-envelope | project-local | `area:harness`, `area:cli` | Snapshots, TTFT/prefill/decode, cache tokens, and reasoning tokens are the product surface | Persist `cached_read_tokens`, `reasoning_tokens`, `ttft_seconds`, and `thinking_style` in row JSON and report tables; keep diagnostics separate from headline scores |

## Project Overrides

| Concern | Practice | Override | Authority |
|---------|----------|----------|-----------|
| language-runtime | shipped default `typescript-bun` | Use **Python + uv/hatch (stdlib-only core)** | `pyproject.toml` + `ADR-004` |
| frontend-framework | shipped default `react-nextjs` | **None selected** — CLI/library only | PRD Non-Goals |
| e2e-framework | shipped default `e2e-playwright` | **None selected** — pytest + local HTTP mock server | `tests/conftest.py` |
| auth-provider | shipped default `auth-local-sessions` | **None selected** — caller-supplied `--auth-env` | `CONTRACT-001` |

## Area Labels

- `area:cli` — console scripts, argparse UX, thinking-style & stream flags
- `area:harness` — areas, runners, graders, fixtures, snapshots, telemetry
- `area:package` — packaging, stdlib-only core, wheel contents, versioning
- `area:judge` — LLM judge backends and cache
- `area:docs` — README and HELIX artifacts
- `area:calibration` — `result-schema.md` export and `Power` 1–10 calibration
