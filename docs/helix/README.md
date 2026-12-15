# fizbench HELIX

Governed product documentation for **`fizbench`** (`v0.3.0`, evolved from
`lucebench` / `luce-bench`), the capability, telemetry, and empirical `Power`
1–10 calibration harness.

| Activity | Role | Key Artifacts |
|----------|------|---------------|
| `00-discover` | Vision, landscape, positioning | `product-vision.md`, `competitive-analysis.md`, `research-capability-bench-landscape.md` |
| `01-frame` | Concerns, PRD, features, stories, roadmap | `concerns.md`, `prd.md`, `roadmap.md`, `features/FEAT-001..008`, `user-stories/US-001..005` |
| `02-design` | Architecture, ADRs, contracts | `architecture.md`, `adrs/ADR-001..004`, `contracts/CONTRACT-001..003` |
| `03-test` | Test plans | (covered by pytest unit + socket e2e suites) |
| `04-build` | Implementation plans | (tracked per phase via roadmap + feature specs) |
| `05-deploy` | Release notes, runbooks | `release-notes-v0.3.*.md`, `runbook-pypi-trusted-publishing.md` |
| `06-iterate` | Alignment and iteration logs | `alignment-external-release.md` |

**Marker**: repo-root `.helix.yml` → flow `helix`, root `docs/helix/`.

**Phase Status (Item 152)**:
- **Phase 1A (complete)**: HELIX genesis/evolution, `lucebench` -> `fizbench`
  (`v0.3.0`) rename + back-compat aliases, stdlib-only core (`dependencies = []`),
  `--stream` (non-streaming default), `cached_read_tokens` + `reasoning_tokens`
  capture, `--thinking-style` (`auto|openai|anthropic|qwen|off`).
- **Phase 1B (complete)**: `code-exec` real unit-test grader (replacing `ast.parse`),
  `longctx` 32k–256k structured needle/fact recall grader (`--longctx-tier quick|full`),
  `forge` stdlib OpenAI `/v1/chat/completions` tool-calling transport (`--forge-transport`).
- **Phase 2**: `fizeau` `cmd/benchscore` / `fiz bench` agent-loop driver +
  12-field `result-schema.md` export.
- **Phase 3–4**: Tiered quick/full profiles, budgets/resume, multi-axis
  empirical `Power` 1–10 calibration into `fizeau` `models.yaml`, continuous
  multi-provider matrix.
