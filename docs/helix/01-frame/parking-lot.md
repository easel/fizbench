---
ddx:
  id: parking-lot
  links:
    - kind: informed_by
      target: prd
    - kind: informed_by
      target: competitive-analysis
---

# Parking Lot

Deferred items not on the critical path for usable external release.

| Item | Source | Why deferred | Revisit when |
|------|--------|--------------|--------------|
| fizeau evidence-ledger export | PRD P2 / open Q | Non-blocking for endpoint gate; fizeau can import JSON | fizeau owners request adapter |
| Baselines repo trust model | PRD open Q | Optional social process | first external baseline PRs |
| Full FEAT coverage for P1 (thinking cards, probe, forge polish) | Frame | P0 external path first | after PyPI + Contract adoption |
| Library import stability Contract | alignment | Provisional docs enough for now | lucebox external consumers break |
| Market-analysis artifact | competitive-analysis follow-up | OSS; no pricing track | commercial decision |
| Expand MCQA task zoo toward lm-eval | competitive avoid list | Dilutes niche | never, unless strategy changes |
