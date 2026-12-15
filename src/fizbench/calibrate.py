"""Phase 3: multi-axis empirical Quality / Power calibration and ``fizeau``
manifest v5 catalog patch export (FEAT-008 Phase 3, CONTRACT-003 §3).

Aggregates scored results across areas (``code-exec``/``code``, ``longctx``,
``forge``, ``agent_loop``/adapter rows, ``reasoning``, ``math``, …) per
``(model, quant_or_backend, think_mode, thinking_style)`` group into a
transparent difficulty-weighted composite Quality score (``0.0–100.0``) with a
per-area ``benchmarks`` map, then maps it deterministically to an integer Power
(``1–10``) through a tiered non-linear ladder constrained by axis-coverage and
weak-core-axis ceilings (Phase 4A polish P4A-2), with **no** static
``local_free <= 6`` cap — empirical evidence may lift a local model past the
legacy ceiling via ``agent_loop`` repo-execution verification (documented via
``override_reason``). Rows whose status is ``skipped_ctx_limit`` are excluded
from every denominator. Rows pooled within one ``(group, area)`` bucket must
share one ``grader_version`` (ADR-003 / CONTRACT-003); partial axis coverage is
recorded explicitly rather than silently inflating Quality.

Accepts either a CONTRACT-003 §2 envelope JSON (``{"schema_version": ...,
"records": [...]}``) or raw JSONL result rows. Emits ``fizeau``
``internal/modelcatalog/catalog/models.yaml`` manifest v5 patch documents in
strict-validated JSON or deterministic stdlib YAML form. Stdlib-only.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from typing import Any

from fizbench.envelope import _CONTENT_KEYS, SCHEMA_VERSION

__all__ = [
    "AREA_WEIGHTS",
    "CORE_AXES",
    "CalibrationSummary",
    "OVERRIDE_REASON_LOCAL_FREE",
    "compute_power",
    "coverage_power_cap",
    "load_rows",
    "normalize_area",
    "group_key",
    "aggregate_results",
    "compute_quality",
    "summarize_group",
    "quality_to_power",
    "quality_to_raw_power",
    "build_patch",
    "build_manifest",
    "validate_calibration_patch",
    "format_patch_json",
    "format_patch_yaml",
    "main",
]

METHOD = "fizbench-calibrate/v1"

#: Transparent difficulty-weighted composite weights per canonical area
#: (Phase 4A polish P4A-2; unknown/extra areas fall back to 1.0). ``agent_loop``
#: repo-execution evidence is the strongest signal, code/tool execution next,
#: then reasoning; pure recall/needle axes count least.
AREA_WEIGHTS: dict[str, float] = {
    "agent_loop": 3.0,
    "coding": 1.5,
    "tool_use": 1.5,
    "reasoning": 1.25,
    "long_context": 0.75,
    "math": 0.75,
}

#: The core benchmark axes whose coverage defines a *complete* calibration run.
CORE_AXES: tuple[str, ...] = tuple(sorted(AREA_WEIGHTS))

_AREA_ALIASES = {
    "code-exec": "coding",
    "code": "coding",
    "coding": "coding",
    "ds4-eval": "reasoning",
    "reasoning": "reasoning",
    "longctx": "long_context",
    "long-context": "long_context",
    "long_context": "long_context",
    "forge": "tool_use",
    "tool-use": "tool_use",
    "tool_use": "tool_use",
    "agent_loop": "agent_loop",
    "agent-loop": "agent_loop",
    "agentloop": "agent_loop",
    "adapter": "agent_loop",
    "math": "math",
}

OVERRIDE_REASON_LOCAL_FREE = (
    "empirical multi-benchmark Quality lifted power above the legacy static local_free<=6 cap"
)

PARTIAL_COVERAGE_NOTE = "partial axis coverage {present}/{total} core benchmark axes"

#: Weak core-axis guard (P4A-2): any present axis among these scoring below the
#: threshold caps final Power at 6, so high needle/recall scores cannot mask
#: broken code execution or tool use.
WEAK_CORE_AXIS_THRESHOLD = 60.0
WEAK_CORE_AXES: tuple[str, ...] = ("agent_loop", "coding", "tool_use")
WEAK_CORE_POWER_CAP = 6

# Concise cap-reason templates surfaced (when active) via
# ``power_provenance.override_reason``; joined with "; ".
CAP_REASON_SINGLE_AXIS = "single-axis coverage caps power at {cap}"
CAP_REASON_TWO_AXIS_NO_AGENT = "two-axis coverage without agent_loop caps power at {cap}"
CAP_REASON_ENDPOINT_ONLY = (
    "endpoint-only coverage without agent_loop repo-execution verification caps power at {cap}"
)
CAP_REASON_AGENT_LOOP_LE3 = "agent_loop coverage limited to <=3 axes caps power at {cap}"
CAP_REASON_AGENT_LOOP_MISSING_CORE = (
    "agent_loop coverage without coding+tool_use caps power at {cap}"
)
CAP_REASON_WEAK_CORE = "weak core axis guard ({detail}) caps power at {cap}"

#: Keys rejected anywhere inside a calibration patch beyond ``_CONTENT_KEYS``.
#: ``"reasoning"`` stays legal strictly as a benchmark-axis key under
#: ``power_provenance.benchmarks`` (see envelope.py's Slice R1A note).
_CALIBRATE_LEAK_KEYS = frozenset({"reasoning_content", "thinking"})

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_MANIFEST_FIELDS = {"manifest_version", "catalog_version", "patches"}
_MODEL_FIELDS = {
    "model",
    "power",
    "power_provenance",
    "benchmark_as_of",
    "swe_bench_verified",
    "live_code_bench",
}
_PROVENANCE_FIELDS = {
    "method",
    "benchmarks",
    "recency",
    "cost_input_per_m",
    "cost_output_per_m",
    "deployment_class",
    "override_reason",
}


def normalize_area(area: Any) -> str | None:
    """Map a raw area name to its canonical bucket; ``None`` when unknown."""
    if not isinstance(area, str):
        return None
    return _AREA_ALIASES.get(area.strip().lower())


def _is_skipped_row(record: Mapping[str, Any]) -> bool:
    if record.get("status") == "skipped_ctx_limit" or record.get("given") == "skipped_ctx_limit":
        return True
    graded = record.get("graded")
    return isinstance(graded, Mapping) and graded.get("status") == "skipped_ctx_limit"


def _row_passed_total(record: Mapping[str, Any]) -> tuple[int, int] | None:
    """Per-row pass contribution; ``None`` for skipped/unusable rows."""
    if _is_skipped_row(record):
        return None
    score = record.get("score")
    if isinstance(score, Mapping):
        try:
            passed = int(score.get("passed") or 0)
            total = int(score.get("total") or 0)
        except (TypeError, ValueError):
            return None
        return (passed, total) if total > 0 else None
    if "pass" in record:
        return (1 if record["pass"] else 0, 1)
    return None


def _meta(record: Mapping[str, Any]) -> Mapping[str, Any]:
    meta = record.get("metadata")
    return meta if isinstance(meta, Mapping) else {}


def group_key(record: Mapping[str, Any]) -> tuple[str, str, str, str] | None:
    """``(model, quant_or_backend, think_mode, thinking_style)`` for one row.

    ``think_mode`` is ``"on"``/``"off"`` for an explicit boolean ``think`` and
    ``"unknown"`` when absent. Both components participate in pooling, so
    ``think=True`` and ``think=False`` never merge into one group even when
    both rows share ``thinking_style="auto"`` (ADR-003 / CONTRACT-003).
    """
    model = record.get("model")
    if not isinstance(model, str) or not model.strip():
        return None
    meta = _meta(record)
    quant = record.get("quant") or meta.get("quant") or record.get("backend") or meta.get("backend")
    think = record.get("think")
    if not isinstance(think, bool):
        think = meta.get("think")
    think_mode = "on" if think is True else "off" if think is False else "unknown"
    style = record.get("thinking_style") or meta.get("thinking_style")
    thinking_style = str(style) if style else "default"
    return (
        model.strip(),
        str(quant) if quant else "default",
        think_mode,
        thinking_style,
    )


def load_rows(path: str) -> list[dict[str, Any]]:
    """Load scored rows from a CONTRACT-003 §2 envelope JSON, JSON array, or JSONL."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        if data.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"envelope schema_version must be {SCHEMA_VERSION!r}")
        records = data.get("records")
        if not isinstance(records, list):
            raise ValueError("envelope lacks a 'records' list")
        return [r for r in records if isinstance(r, Mapping)]
    if isinstance(data, list):
        return [r for r in data if isinstance(r, Mapping)]
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        if line.strip():
            row = json.loads(line)
            if isinstance(row, Mapping):
                rows.append(dict(row))
    return rows


def aggregate_results(
    rows: Sequence[Mapping[str, Any]],
) -> dict[tuple[str, str, str, str], dict[str, list[int]]]:
    """Sum ``(passed, total)`` per group × canonical area, excluding skipped rows.

    Raises ``ValueError`` when scored rows within one group × area carry two
    distinct non-null ``grader_version`` values: incompatible graders must never
    be pooled (ADR-003 / CONTRACT-003).
    """
    groups: dict[tuple[str, str, str, str], dict[str, list[int]]] = {}
    grader_versions: dict[tuple[str, str, str, str], dict[str, set[Any]]] = {}
    for record in rows:
        key = group_key(record)
        area = normalize_area(record.get("area"))
        if key is None or area is None:
            continue
        counts = _row_passed_total(record)
        if counts is None:
            continue
        meta = _meta(record)
        grader_version = record.get("grader_version")
        if grader_version is None:
            grader_version = meta.get("grader_version")
        # Grader-version clashes are enforced within each ``(group, area)`` only:
        # distinct areas naturally ship distinct grader versions (e.g. a
        # ``code-exec`` v3 grader alongside a ``longctx`` v1 grader), so two
        # different versions clash solely when they appear inside the same model
        # variant × area bucket.
        versions = grader_versions.setdefault(key, {}).setdefault(area, set())
        if grader_version is not None:
            if versions and grader_version not in versions:
                clash = sorted(str(v) for v in versions | {grader_version})
                raise ValueError(
                    f"refusing to pool incompatible grader versions {' vs '.join(clash)} "
                    f"for model {key[0]!r} area {area!r} (ADR-003 / CONTRACT-003)"
                )
            versions.add(grader_version)
        acc = groups.setdefault(key, {}).setdefault(area, [0, 0])
        acc[0] += counts[0]
        acc[1] += counts[1]
    return groups


def _as_fraction(value: float | Fraction) -> Fraction:
    if isinstance(value, Fraction):
        return value
    return Fraction(str(value))


def _percent_benchmarks_unrounded(areas: Mapping[str, Sequence[int]]) -> dict[str, float]:
    """Per-area percent benchmarks **before** 1-decimal display rounding."""
    exact = _percent_benchmarks_exact(areas)
    return {area: float(pct) for area, pct in exact.items()}


def _percent_benchmarks_exact(areas: Mapping[str, Sequence[int]]) -> dict[str, Fraction]:
    """Exact per-area pass percentages as :class:`fractions.Fraction`."""
    return {
        area: Fraction(passed * 100, total)
        for area, (passed, total) in sorted(areas.items())
        if total > 0
    }


def _composite_quality_exact(benchmarks: Mapping[str, Fraction]) -> Fraction:
    """Weighted composite Quality from exact per-area percentages."""
    if not benchmarks:
        return Fraction(0)
    weight_sum = sum(_as_fraction(AREA_WEIGHTS.get(a, 1.0)) for a in benchmarks)
    if weight_sum == 0:
        return Fraction(0)
    total = sum(pct * _as_fraction(AREA_WEIGHTS.get(a, 1.0)) for a, pct in benchmarks.items())
    return total / weight_sum


def _composite_quality_unrounded(benchmarks: Mapping[str, float]) -> float:
    """Weighted composite Quality from **unrounded** per-area percentages."""
    if not benchmarks:
        return 0.0
    exact = {a: _as_fraction(v) for a, v in benchmarks.items()}
    return float(_composite_quality_exact(exact))


def compute_quality(areas: Mapping[str, Sequence[int]]) -> tuple[float, dict[str, float]]:
    """Weighted composite Quality ``0.0–100.0`` plus per-area percent benchmarks.

    Display values are rounded to 1 decimal here; threshold-driven consumers
    (Power ladders, weak-axis guards) evaluate the unrounded values via
    :func:`summarize_group` / :func:`build_patch` instead.
    """
    raw = _percent_benchmarks_unrounded(areas)
    quality = _composite_quality_unrounded(raw)
    return round(quality, 1), {area: round(pct, 1) for area, pct in raw.items()}


#: Tiered non-linear Quality → raw Power ladder (P4A-2), highest tier first;
#: replaces the legacy linear ``floor(q / 10) + 1`` mapping. Top tiers are
#: progressively harder to reach: Power 10 requires >= 94% composite quality.
_POWER_LADDER: tuple[tuple[float, int], ...] = (
    (94.0, 10),
    (88.0, 9),
    (82.0, 8),
    (75.0, 7),
    (65.0, 6),
    (55.0, 5),
    (45.0, 4),
    (35.0, 3),
    (25.0, 2),
)


def quality_to_raw_power(quality: float | Fraction) -> int:
    """Deterministic tiered Quality ``0–100`` → raw Power ``1–10`` mapping.

    Non-linear Phase 4A ladder (no local_free cap applied here; see
    :func:`coverage_power_cap` and :func:`compute_power` for the ceilings that
    gate the final Power).
    """
    q = _as_fraction(quality)
    q_clamped = max(Fraction(0), min(Fraction(100), q))
    for threshold, power in _POWER_LADDER:
        if q_clamped >= _as_fraction(threshold):
            return power
    return 1


# Backwards-compatible alias; the canonical name is ``quality_to_raw_power``.
quality_to_power = quality_to_raw_power


def coverage_power_cap(present_axes: Sequence[str] | Mapping[str, Any]) -> int:
    """Axis-coverage ceiling on Power for the axes present in one run.

    Single-axis runs never exceed Power 5. Without ``agent_loop`` repo-execution
    verification, two axes cap at 6 and endpoint-only multi-axis runs (>= 3 axes)
    cap at 7 — lifting strong endpoint models above the legacy ``local_free <= 6``
    while Power 8–10 strictly require ``agent_loop``. With ``agent_loop``, runs of
    <= 3 axes cap at 8; >= 4 axes cap at 10 when both ``coding`` and ``tool_use``
    are verified, otherwise 9.

    Only canonical :data:`CORE_AXES` count toward coverage; unknown or custom
    benchmark areas present in the input are ignored so they can never inflate
    the coverage count or lift a run into a higher cap.
    """
    # Mapping input iterates its keys; intersect with CORE_AXES so unknown/custom
    # benchmark areas never inflate coverage counts.
    axes = set(present_axes) & set(CORE_AXES)
    n = len(axes)
    if n <= 1:
        return 5
    if "agent_loop" in axes:
        if n <= 3:
            return 8
        return 10 if {"coding", "tool_use"} <= axes else 9
    return 6 if n == 2 else 7


_WEAK_CORE_AXIS_THRESHOLD_EXACT = Fraction(60, 1)


def _rational_decimal_digits(numerator: int, denominator: int, max_digits: int) -> str:
    """Expand a fractional remainder to decimal digits via exact ``divmod``."""
    digits: list[str] = []
    rem = numerator
    for _ in range(max_digits):
        rem *= 10
        digit, rem = divmod(rem, denominator)
        digits.append(str(digit))
        if rem == 0:
            break
    return "".join(digits).rstrip("0")


def _format_weak_axis_pct(pct: float | Fraction) -> str:
    """Display a sub-60% axis score without rounding up to ``60``."""
    frac = _as_fraction(pct)
    whole, rem = divmod(frac.numerator, frac.denominator)
    if rem == 0:
        return str(whole)
    digits = _rational_decimal_digits(rem, frac.denominator, 20)
    return f"{whole}.{digits}" if digits else str(whole)


def _weak_core_axis_failures(
    benchmarks: Mapping[str, float | Fraction],
) -> list[tuple[str, Fraction]]:
    """Present weak core axes (``coding``/``tool_use``/``agent_loop``) below 60%."""
    threshold = _WEAK_CORE_AXIS_THRESHOLD_EXACT
    return sorted(
        (area, _as_fraction(pct))
        for area, pct in benchmarks.items()
        if area in WEAK_CORE_AXES and _as_fraction(pct) < threshold
    )


def _coverage_cap_reason(axes: set[str], cap: int) -> str:
    n = len(axes)
    if n <= 1:
        return CAP_REASON_SINGLE_AXIS.format(cap=cap)
    if "agent_loop" in axes:
        if n <= 3:
            return CAP_REASON_AGENT_LOOP_LE3.format(cap=cap)
        return CAP_REASON_AGENT_LOOP_MISSING_CORE.format(cap=cap)
    if n == 2:
        return CAP_REASON_TWO_AXIS_NO_AGENT.format(cap=cap)
    return CAP_REASON_ENDPOINT_ONLY.format(cap=cap)


def compute_power(
    quality: float | Fraction, benchmarks: Mapping[str, float | Fraction]
) -> tuple[int, int, int, tuple[str, ...]]:
    """Return ``(power, raw_power, power_cap, cap_reasons)`` for one calibration.

    ``power = min(raw_power, power_cap)`` where ``power_cap`` folds in the
    axis-coverage ceiling (:func:`coverage_power_cap`) and the weak core-axis
    guard (any present ``coding``/``tool_use``/``agent_loop`` axis below
    :data:`WEAK_CORE_AXIS_THRESHOLD` pins Power at <= 6). The coverage reason is
    listed only when it actually binds (cap below the raw tier); the weak-axis
    reason is listed whenever the guard trips.
    """
    raw_power = quality_to_raw_power(quality)
    cov_cap = coverage_power_cap(benchmarks)
    weak = _weak_core_axis_failures(benchmarks)
    weak_cap = WEAK_CORE_POWER_CAP if weak else 10
    reasons: list[str] = []
    if cov_cap < raw_power:
        reasons.append(_coverage_cap_reason(set(benchmarks) & set(CORE_AXES), cov_cap))
    if weak:
        detail = ", ".join(
            f"{area} {_format_weak_axis_pct(pct)}% < {WEAK_CORE_AXIS_THRESHOLD:.0f}%"
            for area, pct in weak
        )
        reasons.append(CAP_REASON_WEAK_CORE.format(detail=detail, cap=WEAK_CORE_POWER_CAP))
    cap = min(cov_cap, weak_cap)
    return min(raw_power, cap), raw_power, cap, tuple(reasons)


@dataclass(frozen=True)
class CalibrationSummary:
    """Per-group calibration result including partial-axis-coverage context.

    ``raw_power`` / ``power_cap`` / ``cap_reasons`` are Python-side diagnostics
    (Phase 4A polish P4A-2) and are deliberately **not** part of the manifest v5
    patch schema emitted by :func:`build_patch`.
    """

    quality: float
    benchmarks: dict[str, float] = field(default_factory=dict)
    axes_present: int = 0
    axes_total: int = len(CORE_AXES)
    #: Uncapped tiered ladder result before coverage/weak-axis ceilings.
    raw_power: int = 1
    #: Effective ceiling folded onto ``raw_power`` (10 when uncapped).
    power_cap: int = 10
    #: Active cap reasons; never emitted into manifest v5 patches.
    cap_reasons: tuple[str, ...] = ()
    #: Unrounded composite Quality behind :attr:`quality`; thresholds are
    #: evaluated on this value, never on the 1-decimal display rounding.
    quality_raw: Fraction = field(default_factory=lambda: Fraction(0))
    #: Unrounded per-area percentages behind :attr:`benchmarks`; never emitted
    #: into manifest v5 patches (display rounding applies at emission only).
    benchmarks_raw: dict[str, Fraction] = field(default_factory=dict)

    @property
    def axis_coverage(self) -> float:
        """Fraction of core benchmark axes present (``0.0``..``1.0``)."""
        if self.axes_total <= 0:
            return 0.0
        return self.axes_present / self.axes_total

    @property
    def full_coverage(self) -> bool:
        return self.axes_present >= self.axes_total

    def missing_axes(self) -> tuple[str, ...]:
        return tuple(a for a in CORE_AXES if a not in self.benchmarks)


def summarize_group(areas: Mapping[str, Sequence[int]]) -> CalibrationSummary:
    """Quality/benchmarks plus explicit ``axis_coverage`` for one calibration group.

    Power thresholds (tiered ladder, weak core-axis guard) evaluate the
    **unrounded** percentages and composite Quality; 1-decimal rounding is
    applied only to the emitted display fields ``quality``/``benchmarks``.
    """
    benchmarks_exact = _percent_benchmarks_exact(areas)
    quality_exact = _composite_quality_exact(benchmarks_exact)
    benchmarks_raw = dict(benchmarks_exact)
    quality_raw = quality_exact
    quality = round(float(quality_exact), 1)
    benchmarks = {area: round(float(pct), 1) for area, pct in benchmarks_exact.items()}
    present = sum(1 for area in benchmarks if area in AREA_WEIGHTS)
    _power, raw_power, power_cap, cap_reasons = compute_power(quality_exact, benchmarks_exact)
    return CalibrationSummary(
        quality=quality,
        benchmarks=benchmarks,
        axes_present=present,
        axes_total=len(CORE_AXES),
        raw_power=raw_power,
        power_cap=power_cap,
        cap_reasons=cap_reasons,
        quality_raw=quality_raw,
        benchmarks_raw=benchmarks_raw,
    )


def _check_date(value: Any, field: str) -> None:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        raise ValueError(f"{field}: expected YYYY-MM-DD date string, got {value!r}")
    datetime.strptime(value, "%Y-%m-%d")  # rejects impossible dates like 2026-13-40


def build_patch(
    model: str,
    *,
    quality: float,
    benchmarks: Mapping[str, float],
    catalog_version: str,
    deployment_class: str = "hosted",
    cost_input_per_m: float | None = None,
    cost_output_per_m: float | None = None,
    benchmark_as_of: str | None = None,
    swe_bench_verified: float | None = None,
    live_code_bench: bool | None = None,
    axes_present: int | None = None,
    quality_raw: float | Fraction | None = None,
    benchmarks_raw: Mapping[str, float | Fraction] | None = None,
) -> dict[str, Any]:
    """Build one manifest v5 per-model patch entry (calibration data only).

    Final Power applies the tiered ladder ceiling chain
    (``min(raw_power, power_cap)`` via :func:`compute_power`); active cap reasons
    surface concisely inside ``power_provenance.override_reason`` alongside the
    ``local_free`` cap-lift explanation and the partial-coverage note. Only the
    seven strict provenance fields and six strict model fields are emitted — the
    dataclass-level ``raw_power``/``power_cap``/``cap_reasons`` diagnostics never
    enter the patch. ``axes_present`` (number of core benchmark axes covered by
    this run) records explicit partial-coverage context when fewer than all
    :data:`CORE_AXES` are present; the v5 field allowlist itself stays strict.
    When ``quality_raw``/``benchmarks_raw`` are supplied (from
    :func:`summarize_group`), Power thresholds evaluate those **unrounded**
    values; the emitted ``power_provenance.benchmarks`` display values stay
    1-decimal rounded regardless.
    """
    if cost_input_per_m is None and deployment_class == "local_free":
        cost_input_per_m = 0.0
    if cost_output_per_m is None and deployment_class == "local_free":
        cost_output_per_m = 0.0
    eval_quality = quality if quality_raw is None else quality_raw
    eval_benchmarks = benchmarks if benchmarks_raw is None else benchmarks_raw
    eval_quality_exact = _as_fraction(eval_quality)
    eval_benchmarks_exact = {a: _as_fraction(v) for a, v in eval_benchmarks.items()}
    power, _raw_power, _power_cap, cap_reasons = compute_power(
        eval_quality_exact, eval_benchmarks_exact
    )
    display_benchmarks = {area: round(float(v), 1) for area, v in benchmarks.items()}
    reason_parts: list[str] = list(cap_reasons)
    if deployment_class == "local_free" and power >= 7:
        reason_parts.append(OVERRIDE_REASON_LOCAL_FREE)
    if axes_present is not None and axes_present < len(CORE_AXES):
        reason_parts.append(
            PARTIAL_COVERAGE_NOTE.format(present=axes_present, total=len(CORE_AXES))
        )
    override_reason = "; ".join(reason_parts) if reason_parts else None
    patch: dict[str, Any] = {
        "model": model,
        "power": power,
        "power_provenance": {
            "method": METHOD,
            "benchmarks": dict(sorted(display_benchmarks.items())),
            "recency": catalog_version,
            "cost_input_per_m": cost_input_per_m,
            "cost_output_per_m": cost_output_per_m,
            "deployment_class": deployment_class,
            "override_reason": override_reason,
        },
        "benchmark_as_of": benchmark_as_of or catalog_version,
    }
    if swe_bench_verified is not None:
        patch["swe_bench_verified"] = swe_bench_verified
    if live_code_bench is not None:
        patch["live_code_bench"] = live_code_bench
    return patch


def build_manifest(patches: Sequence[Mapping[str, Any]], *, catalog_version: str) -> dict[str, Any]:
    return {"manifest_version": 5, "catalog_version": catalog_version, "patches": list(patches)}


def _reject_content_leaks(value: Any, path: tuple[str, ...] = ()) -> None:
    forbidden = _CONTENT_KEYS | _CALIBRATE_LEAK_KEYS
    if isinstance(value, Mapping):
        for k, v in value.items():
            if k in forbidden:
                raise ValueError(f"patch contains forbidden content field {k!r}")
            if k == "reasoning" and path != ("power_provenance", "benchmarks"):
                raise ValueError(
                    "patch field 'reasoning' is permitted only as a benchmark axis key "
                    "under power_provenance.benchmarks"
                )
            _reject_content_leaks(v, path + (str(k),))
    elif isinstance(value, list):
        for item in value:
            _reject_content_leaks(item, path)


def validate_calibration_patch(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Strict manifest v5 validator; raises ``ValueError`` on any violation."""
    if not isinstance(manifest, Mapping):
        raise ValueError("manifest must be a mapping")
    extra_top = set(manifest) - _MANIFEST_FIELDS
    if extra_top:
        raise ValueError(f"disallowed top-level fields: {sorted(extra_top)}")
    if manifest.get("manifest_version") != 5:
        raise ValueError(f"manifest_version must be 5, got {manifest.get('manifest_version')!r}")
    _check_date(manifest.get("catalog_version"), "catalog_version")
    patches = manifest.get("patches")
    if not isinstance(patches, list):
        raise ValueError("patches must be a list")
    seen: set[str] = set()
    for patch in patches:
        if not isinstance(patch, Mapping):
            raise ValueError("each patch must be a mapping")
        extra = set(patch) - _MODEL_FIELDS
        if extra:
            raise ValueError(f"disallowed per-model fields: {sorted(extra)}")
        missing = {"model", "power", "power_provenance", "benchmark_as_of"} - set(patch)
        if missing:
            raise ValueError(f"patch missing required fields: {sorted(missing)}")
        model = patch["model"]
        if not isinstance(model, str) or not model.strip():
            raise ValueError("patch model must be a non-empty string")
        if model in seen:
            raise ValueError(f"duplicate patch for model {model!r}")
        seen.add(model)
        power = patch["power"]
        if isinstance(power, bool) or not isinstance(power, int) or not 1 <= power <= 10:
            raise ValueError(f"power must be an int in 1..10, got {power!r}")
        _check_date(patch["benchmark_as_of"], "benchmark_as_of")
        prov = patch["power_provenance"]
        if not isinstance(prov, Mapping):
            raise ValueError("power_provenance must be a mapping")
        extra_p = set(prov) - _PROVENANCE_FIELDS
        if extra_p:
            raise ValueError(f"disallowed provenance fields: {sorted(extra_p)}")
        missing_p = _PROVENANCE_FIELDS - set(prov)
        if missing_p:
            raise ValueError(f"power_provenance missing fields: {sorted(missing_p)}")
        if not isinstance(prov["method"], str) or not prov["method"]:
            raise ValueError("provenance method must be a non-empty string")
        benchmarks = prov["benchmarks"]
        if not isinstance(benchmarks, Mapping) or not benchmarks:
            raise ValueError("provenance benchmarks must be a non-empty mapping")
        for name, val in benchmarks.items():
            if (
                not isinstance(name, str)
                or isinstance(val, bool)
                or not isinstance(val, (int, float))
            ):
                raise ValueError(f"benchmark {name!r} must map to a number")
            if not math.isfinite(float(val)) or not 0.0 <= float(val) <= 100.0:
                raise ValueError(f"benchmark {name!r} out of range [0.0, 100.0]")
        _check_date(prov["recency"], "provenance recency")
        for cost_field in ("cost_input_per_m", "cost_output_per_m"):
            cost = prov[cost_field]
            if cost is not None and (
                isinstance(cost, bool) or not isinstance(cost, (int, float)) or float(cost) < 0.0
            ):
                raise ValueError(f"{cost_field} must be null or a non-negative number")
        if not isinstance(prov["deployment_class"], str) or not prov["deployment_class"]:
            raise ValueError("provenance deployment_class must be a non-empty string")
        reason = prov["override_reason"]
        if reason is not None and not isinstance(reason, str):
            raise ValueError("override_reason must be null or a string")
        for opt in ("swe_bench_verified", "live_code_bench"):
            if opt in patch and patch[opt] is None:
                raise ValueError(f"{opt} must be omitted when unset, not null")
        _reject_content_leaks(patch)
    return dict(manifest)


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value) if isinstance(value, float) else str(value)
    return json.dumps(str(value), ensure_ascii=False)


_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _yaml_key(key: str) -> str:
    return key if _IDENT_RE.match(key) else json.dumps(key)


def _emit_yaml(value: Any, indent: int, out: list[str]) -> None:
    pad = "  " * indent
    if isinstance(value, Mapping):
        for key, val in value.items():
            if isinstance(val, Mapping):
                if val:
                    out.append(f"{pad}{_yaml_key(str(key))}:")
                    _emit_yaml(val, indent + 1, out)
                else:
                    out.append(f"{pad}{_yaml_key(str(key))}: {{}}")
            elif isinstance(val, list):
                if val:
                    out.append(f"{pad}{_yaml_key(str(key))}:")
                    _emit_yaml(val, indent + 1, out)
                else:
                    out.append(f"{pad}{_yaml_key(str(key))}: []")
            else:
                out.append(f"{pad}{_yaml_key(str(key))}: {_yaml_scalar(val)}")
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, Mapping) and item:
                buf: list[str] = []
                _emit_yaml(item, indent + 1, buf)
                out.append(pad + "- " + buf[0].strip())
                out.extend(buf[1:])
            elif isinstance(item, list) and item:
                buf = []
                _emit_yaml(item, indent + 1, buf)
                out.append(pad + "- " + buf[0].strip())
                out.extend(buf[1:])
            elif isinstance(item, Mapping):
                out.append(f"{pad}- {{}}")
            elif isinstance(item, list):
                out.append(f"{pad}- []")
            else:
                out.append(f"{pad}- {_yaml_scalar(item)}")


def format_patch_yaml(manifest: Mapping[str, Any]) -> str:
    """Deterministic stdlib YAML rendering of a validated manifest v5 document."""
    lines: list[str] = []
    _emit_yaml(manifest, 0, lines)
    return "\n".join(lines) + "\n"


def format_patch_json(manifest: Mapping[str, Any]) -> str:
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fizbench-calibrate",
        description="Export fizeau models.yaml manifest v5 calibration patches.",
    )
    parser.add_argument(
        "--input", required=True, help="CONTRACT-003 §2 envelope JSON or result JSONL"
    )
    parser.add_argument("--output", required=True, help="destination path for the manifest")
    parser.add_argument("--format", choices=["yaml", "json"], default="yaml", dest="fmt")
    parser.add_argument("--catalog-version", required=True, help="catalog date YYYY-MM-DD")
    parser.add_argument("--deployment-class", default="hosted")
    parser.add_argument(
        "--as-of", default=None, help="benchmark_as_of date (defaults to catalog version)"
    )
    parser.add_argument("--cost-input-per-m", type=float, default=None)
    parser.add_argument("--cost-output-per-m", type=float, default=None)
    parser.add_argument(
        "--thinking-mode",
        default=None,
        metavar="MODE",
        help=(
            "keep only rows whose think mode matches ('on', 'off', 'unknown', or a "
            "thinking_style value); disambiguates same-model variants"
        ),
    )
    parser.add_argument(
        "--quant",
        default=None,
        metavar="QUANT_OR_BACKEND",
        help="keep only rows whose quant/backend matches; disambiguates same-model variants",
    )
    parser.add_argument(
        "--require-full-axes",
        action="store_true",
        help=(
            "refuse (exit 2) when any calibration group covers fewer than all core "
            "benchmark axes instead of exporting partial coverage"
        ),
    )
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    _check_date(args.catalog_version, "catalog-version")
    rows = load_rows(args.input)
    if args.thinking_mode is not None or args.quant is not None:
        kept = []
        for record in rows:
            key = group_key(record)
            if key is None:
                continue
            _model, quant_tok, think_tok, style_tok = key
            if args.thinking_mode is not None and args.thinking_mode not in (think_tok, style_tok):
                continue
            if args.quant is not None and quant_tok != args.quant:
                continue
            kept.append(record)
        rows = kept
    try:
        groups = aggregate_results(rows)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    by_model: dict[str, list[tuple[str, str, str, str]]] = {}
    for key in groups:
        by_model.setdefault(key[0], []).append(key)
    ambiguous = {model: keys for model, keys in by_model.items() if len(keys) > 1}
    if ambiguous:
        lines = [
            "error: model maps to multiple distinct calibration variants; refusing to "
            "emit duplicate model patches"
        ]
        for model in sorted(ambiguous):
            lines.append(f"  model {model!r} has {len(ambiguous[model])} variants:")
            for key in sorted(ambiguous[model]):
                _m, quant, think_mode, thinking_style = key
                lines.append(
                    f"    quant={quant} --thinking-mode={think_mode} "
                    f"thinking_style={thinking_style}"
                )
        lines.append(
            "re-run with --thinking-mode <on|off> and/or --quant <quant_or_backend> "
            "to select exactly one variant per model"
        )
        print("\n".join(lines), file=sys.stderr)
        return 2
    summaries: dict[tuple[str, str, str, str], CalibrationSummary] = {}
    for key, areas in sorted(groups.items()):
        summaries[key] = summarize_group(areas)
    if args.require_full_axes:
        partial = [(key, s) for key, s in sorted(summaries.items()) if not s.full_coverage]
        if partial:
            lines = ["error: --require-full-axes set but these groups have partial axis coverage:"]
            for key, s in partial:
                missing = ", ".join(s.missing_axes())
                lines.append(
                    f"  model {key[0]!r}: {s.axes_present}/{s.axes_total} core axes present"
                    + (f" (missing: {missing})" if missing else "")
                )
            lines.append("no manifest written; add the missing benchmark areas or drop the flag")
            print("\n".join(lines), file=sys.stderr)
            return 2
    patches = []
    for key in sorted(groups):
        summary = summaries[key]
        patches.append(
            build_patch(
                key[0],
                quality=summary.quality,
                benchmarks=summary.benchmarks,
                catalog_version=args.catalog_version,
                deployment_class=args.deployment_class,
                cost_input_per_m=args.cost_input_per_m,
                cost_output_per_m=args.cost_output_per_m,
                benchmark_as_of=args.as_of,
                axes_present=summary.axes_present,
                quality_raw=summary.quality_raw,
                benchmarks_raw=summary.benchmarks_raw,
            )
        )
    manifest = build_manifest(patches, catalog_version=args.catalog_version)
    validate_calibration_patch(manifest)
    text = format_patch_yaml(manifest) if args.fmt == "yaml" else format_patch_json(manifest)
    with open(args.output, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(f"wrote {len(patches)} calibration patch(es) to {args.output} ({args.fmt})")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
