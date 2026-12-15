"""Long-context structured needle/fact recall cases + grader for ``--area longctx``.

Upgrades ``longctx`` from the old 2k-64k ``^Risk:`` prefix check to
deterministic multi-depth needle/fact extraction across four context tiers:

  * ``32k``  (32,768 tokens)  — quick tier
  * ``64k``  (65,536 tokens)  — quick tier
  * ``128k`` (131,072 tokens) — full tier
  * ``256k`` (262,144 tokens) — full tier

Each case plants deterministic structured facts at specific fractional depths
(e.g. 15% early, 50% middle, 85% late) inside repository/telemetry haystack
logs containing decoy entries, and grades exact key-value recall from JSON
(or ``key: value`` fallback).
"""

from __future__ import annotations

import json
import re
from typing import Any

# Bumped 1 -> 2 when longctx moved from ^Risk: prefix check to structured
# 32k-256k needle/fact recall.
GRADER_VERSION = 2

CHARS_PER_TOKEN = 4

QUICK_TARGETS = [32768, 65536]
FRONTIER_TARGETS = [32768, 65536, 131072, 262144]

_CORPUS_BLOCKS = [
    "You are auditing a distributed inference cluster for API compatibility, "
    "tool-call fidelity, prefix-cache eviction, and reproducibility.\n",
    "File: freehold/engine/scheduler.py\n"
    "The runtime schedules prefill chunks, tracks KV cache blocks, and exposes "
    "runtime metadata via /props without mutating active requests.\n",
    "File: fizbench/runner.py\n"
    "The client records streaming TTFT, cached_read_tokens, reasoning_tokens, "
    "and per-provider thinking-style payloads.\n",
    "Telemetry note: cluster=slate-09 region=us-west-2 status=healthy "
    "heartbeat_token=DECOY-0000-IGNORE queue_depth=4.\n",
]

_TIER_FACTS: dict[int, list[tuple[str, str, str]]] = {
    32768: [
        ("rotation_code", "KESTREL-7492-NORTH", "cobalt-router"),
        ("checksum_prefix", "9F3A-88C1", "granite-04"),
        ("eviction_epoch", "4182", "amber-11"),
    ],
    65536: [
        ("vault_shard", "OSPREY-3104-EAST", "quartz-api"),
        ("canary_digest", "C4E7-19B2", "basalt-07"),
        ("snapshot_seq", "7739", "indigo-02"),
    ],
    131072: [
        ("failover_key", "FALCON-5821-WEST", "topaz-gateway"),
        ("manifest_tag", "7D2B-40E6", "obsidian-12"),
        ("compaction_gen", "6045", "copper-08"),
    ],
    262144: [
        ("anchor_token", "MERLIN-9364-SOUTH", "onyx-proxy"),
        ("ledger_crc", "2A8F-65D4", "beryl-19"),
        ("checkpoint_rev", "8914", "zircon-03"),
    ],
}

_SINGLE_NEEDLE_FACTS: dict[int, tuple[str, str, str, float]] = {
    32768: ("sentinel_id", "HERON-1183-ALPHA", "jade-worker", 0.50),
    65536: ("sentinel_id", "PLOVER-6240-BETA", "garnet-worker", 0.85),
    131072: ("sentinel_id", "SWIFT-8509-GAMMA", "opal-worker", 0.15),
    262144: ("sentinel_id", "HARRIER-4726-DELTA", "pearl-worker", 0.50),
}


def build_needle_case(
    *,
    case_id: str,
    target_tokens: int,
    facts: list[tuple[str, str, str, float]],
    tier: str = "full",
    source: str | None = None,
) -> dict[str, Any]:
    """Build one deterministic multi-depth needle/fact longctx case."""
    # Insert needles in descending depth order so earlier offsets don't shift.
    sorted_facts = sorted(facts, key=lambda item: item[3], reverse=True)
    expected: dict[str, str] = {}
    depths_map: dict[str, float] = {}
    for key, value, _service, depth in facts:
        expected[key] = value
        depths_map[key] = depth

    needle_entries = [
        (
            depth,
            f"[verified-fact] service={service} {key}={value} depth_pct={int(round(depth * 100))}\n",
        )
        for key, value, service, depth in sorted_facts
    ]

    header = (
        "Read the full repository telemetry log below carefully and extract the exact "
        "values recorded on `[verified-fact]` lines for the requested keys. Ignore decoy "
        "entries.\n\n"
    )
    keys_list = [f'"{k}"' for k in expected]
    schema_hint = "{" + ", ".join(f'{k}: "..."' for k in keys_list) + "}"
    footer = (
        "\n\n"
        "Final instruction: Respond ONLY with a valid JSON object mapping these exact keys "
        f"({', '.join(expected.keys())}) to their exact values from `[verified-fact]` lines:\n"
        f"{schema_hint}"
    )

    overhead_chars = len(header) + len(footer) + sum(len(line) for _, line in needle_entries)
    target_chars = max(512, target_tokens * CHARS_PER_TOKEN)
    haystack_budget = max(256, target_chars - overhead_chars)

    # Pre-build a 4-line unit (~560 chars) so assembly is O(N) and sub-millisecond.
    unit_chunks = [
        f"[log-{idx % 4}] {_CORPUS_BLOCKS[idx % len(_CORPUS_BLOCKS)]}" for idx in range(4)
    ]
    unit = "".join(unit_chunks)
    repeats = max(1, (haystack_budget // len(unit)) + 1)
    haystack = (unit * repeats)[:haystack_budget]

    buf = haystack
    for depth, needle_line in needle_entries:
        pos = int(len(haystack) * max(0.02, min(0.98, depth)))
        # Snap to nearest newline so the needle sits cleanly on its own line.
        nl = buf.find("\n", pos)
        insert_at = nl + 1 if nl != -1 else pos
        buf = buf[:insert_at] + needle_line + buf[insert_at:]

    prompt = f"{header}{buf}{footer}"

    label = f"{target_tokens // 1024}k" if target_tokens >= 1024 else str(target_tokens)
    return {
        "area": "longctx",
        "source": source or f"longctx-{label}",
        "tier": tier,
        "id": case_id,
        "kind": "longctx-frontier",
        "prompt": prompt,
        "expected_facts": expected,
        "depths": depths_map,
        "answer": expected,
        "domain": "longctx",
        "title": f"longctx needle/fact {label} ({len(expected)} facts)",
        "target_tokens": target_tokens,
        "prompt_chars": len(prompt),
    }


def _build_cases(targets: list[int] | None = None) -> list[dict[str, Any]]:
    chosen = targets if targets is not None else FRONTIER_TARGETS
    cases: list[dict[str, Any]] = []
    for target in chosen:
        label = f"{target // 1024}k" if target >= 1024 else str(target)
        tier = "quick" if target in QUICK_TARGETS else "full"

        # 1. Multi-depth 3-fact case (early 15%, mid 50%, late 85%).
        triplets = _TIER_FACTS[target]
        multi_facts = [
            (triplets[0][0], triplets[0][1], triplets[0][2], 0.15),
            (triplets[1][0], triplets[1][1], triplets[1][2], 0.50),
            (triplets[2][0], triplets[2][1], triplets[2][2], 0.85),
        ]
        cases.append(
            build_needle_case(
                case_id=f"needle-{label}-multi",
                target_tokens=target,
                facts=multi_facts,
                tier=tier,
                source=f"longctx-{label}",
            )
        )

        # 2. Single deep-needle case probing a specific depth.
        s_key, s_val, s_svc, s_depth = _SINGLE_NEEDLE_FACTS[target]
        cases.append(
            build_needle_case(
                case_id=f"needle-{label}-d{int(round(s_depth * 100))}",
                target_tokens=target,
                facts=[(s_key, s_val, s_svc, s_depth)],
                tier=tier,
                source=f"longctx-{label}",
            )
        )
    return cases


def load_longctx_cases(*, tier: str = "full") -> list[dict[str, Any]]:
    """Load long-context needle/fact cases for ``tier`` (``quick`` or ``full``)."""
    if tier == "quick":
        return [c for c in LONGCTX_CASES if c.get("target_tokens") in QUICK_TARGETS]
    if tier == "full":
        return list(LONGCTX_CASES)
    raise ValueError(f"unknown longctx tier {tier!r}; expected 'quick' or 'full'")


LONGCTX_CASES = _build_cases()

_FENCE_RE = re.compile(r"```(?:json)?\s*\n?(.*?)```", re.DOTALL | re.IGNORECASE)
_KV_RE = re.compile(
    r'^\s*["\']?([A-Za-z0-9_.-]+)["\']?\s*[:=]\s*["\']?([^"\'\n,}]+)["\']?\s*,?\s*$'
)
_RISK_PREFIX_STRICT = re.compile(r"^\s*Risk\s*:\s*\S", re.IGNORECASE)
_RISK_LINE_LENIENT = re.compile(r"^\s*Risk\s*:\s*\S", re.IGNORECASE | re.MULTILINE)


def _extract_mapping(content: str) -> tuple[dict[str, str], bool]:
    """Parse JSON object (or ``key: value`` fallback) from model text.

    Returns ``(mapping, used_json)``.
    """
    text = (content or "").strip()
    if not text:
        return {}, False

    candidates = [text]
    m = _FENCE_RE.search(text)
    if m:
        candidates.insert(0, m.group(1).strip())

    # Also try the outermost {...} slice in case the model added preamble prose.
    brace_start = text.find("{")
    brace_end = text.rfind("}")
    if brace_start != -1 and brace_end > brace_start:
        candidates.append(text[brace_start : brace_end + 1])

    for cand in candidates:
        try:
            obj = json.loads(cand)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return {str(k): str(v) for k, v in obj.items() if v is not None}, True

    # Fallback: line-by-line key: value / key=value pairs.
    parsed: dict[str, str] = {}
    for line in text.splitlines():
        kv = _KV_RE.match(line)
        if kv:
            parsed[kv.group(1).strip()] = kv.group(2).strip()
    return parsed, False


def grade_longctx(
    prompt: str,
    completion: str,
    *,
    expected_facts: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Grade structured needle/fact recall (or legacy ``Risk:`` if no facts passed)."""
    if expected_facts:
        text = completion or ""
        extracted, used_json = _extract_mapping(text)
        extracted_norm = {k.strip(): v.strip() for k, v in extracted.items()}

        total = len(expected_facts)
        matched = 0
        keys_present = 0
        for key, expected_val in expected_facts.items():
            actual = extracted_norm.get(key)
            if actual is not None:
                keys_present += 1
                if actual == str(expected_val).strip():
                    matched += 1

        all_matched = total > 0 and matched == total
        format_pass = total > 0 and keys_present == total
        hint = any(str(val).lower() in text.lower() for val in expected_facts.values())
        if all_matched:
            status = "passed"
        elif matched > 0:
            status = "partial"
        else:
            status = "failed"
        return {
            "graded_pass": all_matched,
            "strict_pass": all_matched and used_json,
            "format_pass": format_pass,
            "semantic_pass": all_matched,
            "semantic_hint": hint,
            "matched_facts": matched,
            "total_facts": total,
            "recall": round(matched / total, 4) if total else 0.0,
            "status": status,
            "ok": all_matched,
        }

    # Legacy fallback when called directly without expected_facts.
    text = (completion or "").lstrip()
    nonempty = len(text.strip()) >= 8
    strict_match = bool(_RISK_PREFIX_STRICT.match(text))
    lenient_match = bool(_RISK_LINE_LENIENT.search(text))
    return {
        "graded_pass": lenient_match and nonempty,
        "strict_pass": strict_match and nonempty,
        "format_pass": lenient_match,
        "semantic_pass": lenient_match and nonempty,
        "semantic_hint": "risk" in text.lower(),
        "status": "passed" if (lenient_match and nonempty) else "failed",
        "ok": lenient_match and nonempty,
    }


def grade_longctx_case(case: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """Wrap ``grade_longctx`` to match the ``fizbench.cli`` runner shape."""
    completion = row.get("content") or ""
    expected_facts = case.get("expected_facts")
    g = grade_longctx(
        case["prompt"],
        completion,
        expected_facts=expected_facts if isinstance(expected_facts, dict) else None,
    )
    if isinstance(expected_facts, dict) and expected_facts:
        matched = g["matched_facts"]
        total = g["total_facts"]
        given = f"{matched}/{total}" if g["format_pass"] or matched > 0 else "parse_fail"
        return {
            "pass": g["graded_pass"],
            "given": given,
            "correct": f"{total}/{total}",
            "status": g["status"],
            "format_pass": g["format_pass"],
            "strict_pass": g["strict_pass"],
            "semantic_hint": g["semantic_hint"],
            "recall": g["recall"],
            "matched_facts": matched,
            "total_facts": total,
        }
    return {
        "pass": g["graded_pass"],
        "given": "risk_prefix_ok" if g["format_pass"] else "risk_prefix_missing",
        "correct": "starts-with-Risk:",
        "status": g["status"],
        "format_pass": g["format_pass"],
        "strict_pass": g["strict_pass"],
        "semantic_hint": g["semantic_hint"],
    }


def is_skipped_ctx_limit_row(row: dict[str, Any]) -> bool:
    """Return True if ``row`` was skipped due to endpoint context limit."""
    if row.get("status") == "skipped_ctx_limit":
        return True
    graded = row.get("graded")
    return isinstance(graded, dict) and graded.get("status") == "skipped_ctx_limit"


def build_skipped_ctx_limit_row(
    case: dict[str, Any],
    *,
    effective_max_ctx: int,
    max_ctx_source: str,
) -> dict[str, Any]:
    """Build a non-scoring row for a longctx case exceeding ``effective_max_ctx``."""
    target_tokens = case.get("target_tokens")
    reason = f"target_tokens={target_tokens} exceeds max_ctx={effective_max_ctx} ({max_ctx_source})"
    graded = {
        "pass": False,
        "strict_pass": False,
        "format_pass": False,
        "semantic_hint": False,
        "status": "skipped_ctx_limit",
        "given": "skipped_ctx_limit",
        "correct": f"<=max_ctx({effective_max_ctx})",
        "skipped": True,
        "skip_reason": reason,
        "max_ctx": effective_max_ctx,
        "max_ctx_source": max_ctx_source,
        "target_tokens": target_tokens,
    }
    return {
        "case_id": case["id"],
        "source": case.get("source", ""),
        "kind": case.get("kind", ""),
        "status": "skipped_ctx_limit",
        "skipped": True,
        "skip_reason": reason,
        "max_ctx": effective_max_ctx,
        "max_ctx_source": max_ctx_source,
        "target_tokens": target_tokens,
        "prompt_chars": case.get("prompt_chars"),
        "pass": False,
        "wall_seconds": 0.0,
        "ttft_seconds": None,
        "prefill_ms": None,
        "decode_ms": None,
        "decode_tokens_per_sec": None,
        "timing_source": None,
        "streaming": False,
        "http_status": None,
        "prompt_tokens": None,
        "completion_tokens": None,
        "cached_read_tokens": None,
        "reasoning_tokens": None,
        "content": "",
        "reasoning_content": None,
        "finish_reason": None,
        "timings": None,
        "error": None,
        "graded": graded,
    }
