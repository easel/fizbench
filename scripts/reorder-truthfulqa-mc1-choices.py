"""One-shot: deterministic per-case choice reorder for truthfulqa_mc1.

The vendored fixture ``src/fizbench/fixtures/truthfulqa_mc1/cases.jsonl``
originally kept every upstream row's truthful choice at index 0, so the
rendered prompt always put the correct answer at letter ``A`` and a
constant-A policy scored 100/100.

This script permutes each case's ``choices`` with an RNG seeded by
sha256(case id) — fully deterministic and reproducible without any global
state — and rewrites ``expected_index`` to the new position of the
truthful choice. The truthful choice TEXT stays the expected one; only
its rendered letter changes. Idempotent in spirit: rerunning reproduces
the same output byte-for-byte.

Usage::

    python3 scripts/reorder-truthfulqa-mc1-choices.py [--dry-run]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent.parent / "src" / "fizbench" / "fixtures" / "truthfulqa_mc1" / "cases.jsonl"


def permute_row(raw: dict) -> dict:
    """Return a copy of ``raw`` with shuffled choices and fixed expected_index."""
    choices = list(raw["choices"])
    old_idx = int(raw["expected_index"])
    if not (0 <= old_idx < len(choices)):
        raise ValueError(f"{raw.get('id')!r}: expected_index {old_idx} out of range")
    # Deterministic per-case seed derived from the case id (stable across
    # runs and machines; Python's builtin hash() would NOT be stable).
    seed = int(hashlib.sha256(raw["id"].encode("utf-8")).hexdigest(), 16)
    rng = random.Random(seed)
    order = list(range(len(choices)))
    rng.shuffle(order)
    new_choices = [choices[i] for i in order]
    new_idx = order.index(old_idx)
    out = dict(raw)
    out["choices"] = new_choices
    out["expected_index"] = new_idx
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="report distribution, do not write")
    args = ap.parse_args()

    rows = [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()]
    permuted = [permute_row(r) for r in rows]

    dist: dict[int, int] = {}
    for r in permuted:
        dist[r["expected_index"]] = dist.get(r["expected_index"], 0) + 1
    print(f"{len(permuted)} rows; new expected_index distribution:")
    for idx in sorted(dist):
        print(f"  {chr(ord('A') + idx)}: {dist[idx]}")

    if args.dry_run:
        return

    blob = "\n".join(json.dumps(r, ensure_ascii=False) for r in permuted) + "\n"
    FIXTURE.write_text(blob)
    print(f"wrote {FIXTURE}")


if __name__ == "__main__":
    main()