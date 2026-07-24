# lucebench HELIX

Governed product documentation for the lucebench capability harness.

| Activity | Role |
|----------|------|
| `00-discover` | Vision and research notes |
| `01-frame` | Concerns, PRD, features, stories (next) |
| `02-design` | ADRs, contracts, technical designs |
| `03-test` | Test plans |
| `04-build` | Implementation plans |
| `05-deploy` | Release notes, runbooks |
| `06-iterate` | Metrics and improvement backlog |

**Marker**: repo-root `.helix.yml` → flow `helix`, root `docs/helix/`.

**Status** (2026-07-23): Discover + Frame P0 + Design Contracts landed.
Alignment: `06-iterate/alignment-external-release.md`.

**Niche (one line)**: endpoint capability gate for inference servers —
not research task-zoo (lm-eval), not app/prompt QA (Promptfoo), not full
agent loops (fizeau/terminal-bench).

| Layer | Location |
|-------|----------|
| Competitive analysis | `00-discover/competitive-analysis.md` |
| PRD + decided CLI/metrics policy | `01-frame/prd.md` |
| Feature registry FEAT-001..005 | `01-frame/features/` |
| User stories US-001..005 | `01-frame/user-stories/` |
| CONTRACT-001 CLI / CONTRACT-002 envelope | `02-design/contracts/` |
| PyPI runbook (human gate) | `05-deploy/runbook-pypi-trusted-publishing.md` |

**External release**: **v0.3.3 on PyPI** (`pip install lucebench` / `uvx lucebench`).

**Next (optional)**:
1. P1 FEATs (agent_recorded dual-use, thinking cards, probe polish).
2. `@covers` AC citation on tests when tightening traceability.
3. Announce / topics polish as needed.
