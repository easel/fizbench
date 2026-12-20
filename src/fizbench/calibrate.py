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
strict-validated JSON or deterministic stdlib YAML form, and (item 152,
``easel/fizeau`` v0.18.0) opt-in ``[]modelcatalog.CalibrationRecord`` exports
via :func:`build_calibration_records` / :func:`validate_calibration_records`
and the ``--records-out`` CLI flags. Stdlib-only.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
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
    "build_calibration_records",
    "validate_calibration_patch",
    "validate_calibration_records",
    "format_patch_json",
    "format_patch_yaml",
    "format_records_json",
    "format_records_yaml",
    "main",
]

METHOD = "fizbench-calibrate/v1"

#: Exact ``method`` literal required by ``easel/fizeau`` v0.18.0
#: ``internal/modelcatalog.ApplyCalibration`` validation.
CALIBRATION_RECORD_METHOD = "empirical_calibration"

#: Strict field allowlist for one ``easel/fizeau`` v0.18.0
#: ``internal/modelcatalog/calibration.go`` ``CalibrationRecord``; mirrors the
#: Go struct tags exactly (``quant_label``/``speed_tokens_per_sec`` are
#: ``omitempty``).
_CALIBRATION_RECORD_FIELDS = frozenset(
    {
        "model_id",
        "quant_label",
        "quality",
        "n_graded",
        "speed_tokens_per_sec",
        "suite",
        "captured_at",
        "method",
    }
)
_CALIBRATION_RECORD_REQUIRED = _CALIBRATION_RECORD_FIELDS - {"quant_label", "speed_tokens_per_sec"}

#: Quant tokens meaning "no measured quantization": ``group_key`` synthesizes
#: ``"default"`` when neither ``quant`` nor ``backend`` is present, so these
#: omit ``quant_label`` rather than fabricating one (Go ``omitempty``).
_QUANT_LABEL_OMIT = frozenset({"", "unknown", "default"})

#: Strict Go ``time.Parse(time.RFC3339, ...)`` grammar: exactly ``T`` as the
#: date/time separator, mandatory ``HH:MM:SS``, optional 1–9 fractional digits,
#: and an explicit ``Z`` or ``±HH:MM`` zone (Go rejects naive timestamps).
#: Nothing is stripped or padded: leading/trailing whitespace, space
#: separators, lowercase ``t``/``z``, missing seconds, and >9 fractional digits
#: are all rejected, matching ``easel/fizeau``'s ``time.Time`` contract.
#: ASCII-only ``[0-9]`` digit classes with ``re.ASCII`` reject non-ASCII
#: Unicode decimal digits (e.g. ``٢٠٢٦``), and ``\A...\Z`` anchors combined
#: with ``fullmatch`` reject trailing newlines that ``$`` would otherwise
#: allow, matching Go ``time.Parse(time.RFC3339, ...)`` exactly.
_RFC3339_STRICT_RE = re.compile(
    r"\A([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]{1,9}))?(Z|([+-])([0-9]{2}):([0-9]{2}))\Z",
    re.ASCII,
)

#: Substrings rejected anywhere inside exported record keys/values so no secret
#: material or prompt/output content can ride along into ``fizeau`` catalogs.
_SENSITIVE_SUBSTRINGS = (
    "api_key",
    "apikey",
    "secret",
    "password",
    "bearer",
    "private_key",
)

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
    "gsm8k": "math",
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


# ── easel/fizeau v0.18.0 CalibrationRecord export (item 152) ────────────────
#


def _parse_rfc3339_utc(value: Any) -> datetime | None:
    """Parse a strict Go ``time.RFC3339`` timestamp into UTC; ``None`` invalid.

    Only the exact ``YYYY-MM-DDTHH:MM:SS`` grammar with 1–9 optional fractional
    digits and an explicit ``Z``/``±HH:MM`` zone is accepted — no stripping or
    padding, no space separator, no lowercase ``t``/``z``, no missing seconds,
    no trailing newline, and no non-ASCII Unicode decimal digits.
    Calendar components (month/day incl. leap years), clock ranges, and offset
    bounds (``0 <= off_h <= 23``, ``0 <= off_m <= 59``) are validated manually
    so behavior is identical on Python 3.10–3.13+ without relying on
    ``datetime.fromisoformat`` leniency.
    """
    if not isinstance(value, str):
        return None
    match = _RFC3339_STRICT_RE.fullmatch(value)
    if match is None:
        return None
    year, month, day, hour, minute, second = (int(part) for part in match.groups()[:6])
    frac = match.group(7)
    zone_text = match.group(8)
    try:
        moment = datetime(
            year,
            month,
            day,
            hour,
            minute,
            second,
            int(frac[:6].ljust(6, "0")) if frac else 0,
        )
    except ValueError:
        return None  # invalid calendar date or clock component (month, leap day, ...)
    if zone_text == "Z":
        offset = timedelta(0)
    else:
        off_h = int(zone_text[1:3])
        off_m = int(zone_text[4:6])
        if not 0 <= off_h <= 23 or not 0 <= off_m <= 59:
            return None
        delta = timedelta(hours=off_h, minutes=off_m)
        offset = -delta if zone_text[0] == "-" else delta
    return moment.replace(tzinfo=timezone(offset)).astimezone(timezone.utc)


def _format_utc_z(moment: datetime) -> str:
    """Render a datetime as RFC 3339 UTC ``YYYY-MM-DDTHH:MM:SSZ`` (Go-parseable)."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _numeric_positive(value: Any) -> float | None:
    """Finite ``> 0`` number (never ``bool``); ``None`` otherwise."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    num = float(value)
    return num if math.isfinite(num) and num > 0 else None


def _row_completion_tokens(record: Mapping[str, Any]) -> float | None:
    """Measured completion/output token count for one row; ``None`` unmeasured."""
    tokens = record.get("tokens")
    candidates: list[Any] = []
    if isinstance(tokens, Mapping):
        candidates.extend([tokens.get("completion_tokens"), tokens.get("output_tokens")])
    candidates.extend([record.get("completion_tokens"), record.get("output_tokens")])
    for value in candidates:
        num = _numeric_positive(value)
        if num is not None:
            return num
    return None


def _row_wall_seconds(timing: Mapping[str, Any]) -> float | None:
    """Wall-clock latency in seconds from ``wall_seconds``/``latency_s``/``wall_ms``."""
    for key in ("wall_seconds", "latency_s"):
        wall = _numeric_positive(timing.get(key))
        if wall is not None:
            return wall
    wall_ms = _numeric_positive(timing.get("wall_ms"))
    return wall_ms / 1000.0 if wall_ms is not None else None


def _row_speed_evidence(record: Mapping[str, Any]) -> dict[str, Any] | None:
    """Provenance-tagged decode-throughput evidence for one row; ``None`` when
    unmeasured.

    Kinds: ``"decode"`` (``decode_ms > 0`` plus measured completion tokens),
    ``"server_decode"`` (server-reported ``decode_tokens_per_sec > 0``), or
    ``"wall"`` (wall-clock latency plus measured completion tokens) — strictly
    derived from measured timing plus output-token fields present on the input
    envelope, never fabricated.
    """
    timing = record.get("timing")
    timing = timing if isinstance(timing, Mapping) else {}
    tokens = _row_completion_tokens(record)
    decode_ms = _numeric_positive(timing.get("decode_ms"))
    if tokens is not None and decode_ms is not None:
        return {"kind": "decode", "tokens": tokens, "seconds": decode_ms / 1000.0}
    server_tps = _numeric_positive(timing.get("decode_tokens_per_sec"))
    if server_tps is not None:
        return {"kind": "server_decode", "tokens_per_sec": server_tps}
    wall_s = _row_wall_seconds(timing)
    if tokens is not None and wall_s is not None:
        return {"kind": "wall", "tokens": tokens, "seconds": wall_s}
    return None


def _single_provenance_speed(evidence: Sequence[Mapping[str, Any]]) -> float | None:
    """One consistent throughput across contributing rows; ``None`` when mixed.

    Decode-only provenance wins: token-weighted ``sum(tokens) / sum(decode_s)``
    when every contributing row carries ``decode_ms`` + completion tokens,
    else the arithmetic mean of ``decode_tokens_per_sec`` when every row
    carries it. Otherwise pure wall-clock provenance computes token-weighted
    ``sum(tokens) / sum(wall_s)``. Mixed decode-only and wall-clock rows (or
    incomplete decode coverage) never average into one record.
    """
    if not evidence:
        return None
    kinds = {str(row["kind"]) for row in evidence}
    if kinds <= {"decode", "server_decode"}:
        if kinds == {"decode"}:
            total_tokens = sum(float(row["tokens"]) for row in evidence)
            total_seconds = sum(float(row["seconds"]) for row in evidence)
            return total_tokens / total_seconds if total_seconds > 0 else None
        if kinds == {"server_decode"}:
            values = [float(row["tokens_per_sec"]) for row in evidence]
            return sum(values) / len(values)
        return None  # decode_ms rows and server-report-only rows disagree
    if kinds == {"wall"}:
        total_tokens = sum(float(row["tokens"]) for row in evidence)
        total_seconds = sum(float(row["seconds"]) for row in evidence)
        return total_tokens / total_seconds if total_seconds > 0 else None
    return None  # mixed decode-only and wall-clock provenance


def _normalize_zero(value: float) -> float:
    """``0.0`` for any zero-valued float so a signed ``-0.0`` never ships."""
    return 0.0 if value == 0 else value


def _record_suite(suite_prefix: str, axis: str, think_mode: str) -> str:
    """``f"{prefix}/{axis}"`` plus the ``:think-on``/``:think-off`` disambiguator."""
    suite = f"{suite_prefix}/{axis}"
    if think_mode in ("on", "off"):
        suite += f":think-{think_mode}"
    return suite


def _explicit_row_quant(record: Mapping[str, Any]) -> str | None:
    """Explicit ``quant`` metadata on one row (never ``backend``); stripped."""
    value = record.get("quant")
    if value is None:
        value = _meta(record).get("quant")
    if value is None:
        return None
    text = str(value).strip()
    return text if text.lower() not in _QUANT_LABEL_OMIT else None


def build_calibration_records(
    rows: Sequence[Mapping[str, Any]],
    *,
    suite_prefix: str = "fizbench",
    quant_label: str | None = None,
    captured_at: str | None = None,
) -> list[dict[str, Any]]:
    """Build the ``[]modelcatalog.CalibrationRecord`` export list (item 152).

    Emits one record per graded area (``f"{suite_prefix}/{area}"``) plus one
    composite record (``f"{suite_prefix}/composite"``) per calibration group;
    records whose resolved ``thinking_mode`` is ``"on"``/``"off"`` carry the
    ``:think-on``/``:think-off`` suite suffix so both variants never overwrite
    each other in ``fizeau``'s ``ApplyCalibration`` deduplication by
    ``(suite, quant_label)``. ``quality`` is the unrounded area pass rate /
    composite percentage divided by ``100.0`` (cleanly rounded to 6 decimals,
    with ``-0.0`` normalized to ``0.0``); ``speed_tokens_per_sec`` appears only
    when measured from timing plus output-token fields on the input rows using
    ONE consistent provenance per record (decode-only vs wall-clock speeds are
    never averaged together). Deterministically sorted by
    ``(model_id, suite, quant_label)``.

    ``quant_label`` derives strictly from explicit ``quant`` metadata on the
    input rows (missing/empty/``"unknown"``/``"default"`` placeholders omit it)
    or an explicit non-empty ``--quant-label`` override — NEVER from the row's
    ``backend``, and ``group_key`` grouping stays untouched. A group carrying
    more than one distinct explicit ``quant`` value raises ``ValueError``.

    Every emitted record must own a unique ``(model_id, suite, quant_label)``
    slot: when distinct groups would collapse onto the same slot (differing
    ``thinking_style``, differing backends/quants collapsed by a global
    ``--quant-label``, or unknown think mode), ``ValueError`` is raised with
    guidance to narrow via ``--thinking-mode`` / ``--quant`` instead of letting
    ``easel/fizeau`` silently deduplicate colliding entries.

    ``captured_at`` precedence: explicit strict Go RFC 3339 ``captured_at``
    argument (normalized to UTC ``Z``), else the latest valid timestamp among
    the group's input rows normalized to UTC ``Z``, else current UTC time.
    Raises ``ValueError`` for a ``suite_prefix`` that is empty or contains
    whitespace, ``:``, or ``#`` (which could spoof the ``:think-on`` /
    ``:think-off`` suffixes), for an empty/whitespace-only ``quant_label``
    override, for conflicting explicit quants inside one group, for slot
    collisions, or for an invalid explicit ``captured_at``.
    """
    prefix = suite_prefix if isinstance(suite_prefix, str) else ""
    if not prefix or any(char.isspace() for char in prefix) or ":" in prefix or "#" in prefix:
        raise ValueError(
            "suite_prefix must be a non-empty string without whitespace, ':', or '#' "
            f"(':'/'#' would spoof the :think-on/:think-off suite suffixes), got {suite_prefix!r}"
        )
    explicit_quant: str | None = None
    if quant_label is not None:
        explicit_quant = quant_label.strip()
        if not explicit_quant:
            raise ValueError(
                "quant_label override must be a non-empty string once stripped; omit it "
                "to derive quant_label from explicit row 'quant' metadata"
            )
    explicit_ts: str | None = None
    if captured_at is not None:
        moment = _parse_rfc3339_utc(captured_at)
        if moment is None:
            raise ValueError(
                f"captured_at must be a strict RFC 3339 (Go time.Time) timestamp "
                f"YYYY-MM-DDTHH:MM:SS[.fraction] with Z or +/-HH:MM offset, got {captured_at!r}"
            )
        explicit_ts = _format_utc_z(moment)
    now_ts = _format_utc_z(datetime.now(timezone.utc))
    groups = aggregate_results(rows)
    latest_dt: dict[tuple[str, str, str, str], datetime] = {}
    group_quants: dict[tuple[str, str, str, str], set[str]] = {}
    evidences: dict[tuple[tuple[str, str, str, str], str], list[dict[str, Any]]] = {}
    for record in rows:
        key = group_key(record)
        if key is None:
            continue
        moment = _parse_rfc3339_utc(record.get("timestamp"))
        if moment is not None and (key not in latest_dt or moment > latest_dt[key]):
            latest_dt[key] = moment
        row_quant = _explicit_row_quant(record)
        if row_quant is not None:
            group_quants.setdefault(key, set()).add(row_quant)
        # Timing evidence tracks only rows that actually contribute grading.
        if _row_passed_total(record) is None:
            continue
        area = normalize_area(record.get("area"))
        evidence = _row_speed_evidence(record)
        if area is None or evidence is None:
            continue
        evidences.setdefault((key, area), []).append(evidence)
        evidences.setdefault((key, "__composite__"), []).append(evidence)
    records: list[dict[str, Any]] = []
    slot_groups: dict[tuple[str, str, str], list[tuple[str, str, str, str]]] = {}
    for key in sorted(groups):
        model_id, _group_quant, think_mode, _style = key
        areas = groups[key]
        group_quant_values = group_quants.get(key) or set()
        if len(group_quant_values) > 1:
            raise ValueError(
                f"calibration group {(model_id, *key[1:])} mixes distinct explicit "
                f"quant values {sorted(group_quant_values)}; one group must carry a single "
                f"quant label (narrow with --quant <quant_or_backend>)"
            )
        # Strictly explicit quant metadata or the CLI override — never backend.
        quant = (
            explicit_quant if explicit_quant is not None else next(iter(group_quant_values), None)
        )
        captured = (
            explicit_ts
            if explicit_ts is not None
            else (_format_utc_z(latest_dt[key]) if key in latest_dt else now_ts)
        )
        total_graded = 0
        for area, counts in sorted(areas.items()):
            passed, total = counts
            if total <= 0:
                continue  # n_graded must be int > 0; skip unusable buckets
            total_graded += total
            pct_exact = Fraction(passed * 100, total)
            record: dict[str, Any] = {
                "model_id": model_id,
                "quality": _normalize_zero(round(float(pct_exact) / 100.0, 6)),
                "n_graded": total,
                "suite": _record_suite(prefix, area, think_mode),
                "captured_at": captured,
                "method": CALIBRATION_RECORD_METHOD,
            }
            if quant is not None:
                record["quant_label"] = quant
            speed = _single_provenance_speed(evidences.get((key, area), ()))
            if speed is not None:
                speed = _normalize_zero(round(speed, 2))
                if speed > 0:
                    record["speed_tokens_per_sec"] = speed
            slot = (model_id, record["suite"], quant or "")
            slot_groups.setdefault(slot, []).append(key)
            records.append(record)
        if total_graded > 0:
            summary = summarize_group(areas)
            composite: dict[str, Any] = {
                "model_id": model_id,
                "quality": _normalize_zero(round(float(summary.quality_raw) / 100.0, 6)),
                "n_graded": total_graded,
                "suite": _record_suite(prefix, "composite", think_mode),
                "captured_at": captured,
                "method": CALIBRATION_RECORD_METHOD,
            }
            if quant is not None:
                composite["quant_label"] = quant
            speed = _single_provenance_speed(evidences.get((key, "__composite__"), ()))
            if speed is not None:
                speed = _normalize_zero(round(speed, 2))
                if speed > 0:
                    composite["speed_tokens_per_sec"] = speed
            slot = (model_id, composite["suite"], quant or "")
            slot_groups.setdefault(slot, []).append(key)
            records.append(composite)
    collisions = {slot: keys for slot, keys in slot_groups.items() if len(keys) > 1}
    if collisions:
        lines = [
            "distinct calibration groups collapse onto duplicate "
            "(model_id, suite, quant_label) slots, which easel/fizeau ApplyCalibration "
            "would silently deduplicate per model by (suite, quant_label); refusing to "
            "emit records that overwrite each other:"
        ]
        for slot in sorted(collisions):
            claimed = ", ".join(
                f"quant={key[1]!r} thinking_mode={key[2]!r} thinking_style={key[3]!r}"
                for key in collisions[slot]
            )
            lines.append(
                f"  slot (model_id={slot[0]!r}, suite={slot[1]!r}, "
                f"quant_label={slot[2]!r}) claimed by groups: {claimed}"
            )
        lines.append(
            "narrow the input with --thinking-mode <on|off> and/or --quant "
            "<quant_or_backend> so exactly one group survives per model, or drop the "
            "global --quant-label override that collapses distinct groups onto one label"
        )
        raise ValueError("\n".join(lines))
    return sorted(
        records,
        key=lambda rec: (rec["model_id"], rec["suite"], rec.get("quant_label") or ""),
    )


def _record_leak_errors(value: Any, path: tuple[str, ...] = ()) -> list[str]:
    """Zero content-leak keys / sensitive substrings anywhere inside a record."""
    errors: list[str] = []
    forbidden = _CONTENT_KEYS | _CALIBRATE_LEAK_KEYS
    where = "/".join(path) if path else "record"
    if isinstance(value, Mapping):
        for key, val in value.items():
            key_text = key if isinstance(key, str) else str(key)
            at = f"{where}.{key_text}"
            if key_text in forbidden:
                errors.append(f"{at}: forbidden content field {key_text!r}")
            lowered = key_text.lower()
            hits = [s for s in _SENSITIVE_SUBSTRINGS if s in lowered]
            if hits:
                errors.append(f"{at}: sensitive substring(s) {hits} in field name")
            errors.extend(_record_leak_errors(val, path + (key_text,)))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            errors.extend(_record_leak_errors(item, path + (str(idx),)))
    elif isinstance(value, str):
        lowered = value.lower()
        hits = [s for s in _SENSITIVE_SUBSTRINGS if s in lowered]
        if hits:
            errors.append(f"{where}: sensitive substring(s) {hits} in value")
    return errors


def validate_calibration_records(records: Any) -> list[str]:
    """Strict ``[]CalibrationRecord`` validator; returns a list of error strings.

    An empty list means the export is safe for ``easel/fizeau`` v0.18.0
    ``ApplyCalibration``. Enforces the exact Go struct contract: required /
    optional field allowlist, trimmed non-empty ``model_id``/``suite``,
    ``method == "empirical_calibration"``, ``n_graded`` int > 0 (never bool),
    finite ``quality`` within ``[0.0, 1.0]`` (never bool), optional
    ``speed_tokens_per_sec`` finite ``>= 0`` (never bool), optional non-empty
    ``quant_label``, strict Go ``time.RFC3339`` ``captured_at`` (exact
    ``YYYY-MM-DDTHH:MM:SS[.fraction]`` grammar with an explicit ``Z``/``±HH:MM``
    zone — no stripping, padding, space separator, lowercase ``t``/``z``, or
    missing seconds), **no** duplicate ``(model_id, suite, quant_label)`` slot
    entries regardless of differing ``captured_at`` (``ApplyCalibration``
    deduplicates per model by ``(suite, quant_label)``, so a colliding entry
    would silently overwrite its twin), and zero content-leak keys or sensitive
    substrings.
    """
    if not isinstance(records, list) or not records:
        return ["records must be a non-empty list of CalibrationRecord mappings"]
    errors: list[str] = []
    seen_slot: dict[tuple[str, str, str], tuple[int, Mapping[str, Any]]] = {}
    for idx, record in enumerate(records):
        label = f"records[{idx}]"
        if not isinstance(record, Mapping):
            errors.append(f"{label}: must be a mapping, got {type(record).__name__}")
            continue
        extra = set(record) - _CALIBRATION_RECORD_FIELDS
        if extra:
            errors.append(f"{label}: disallowed fields {sorted(extra)}")
        missing = _CALIBRATION_RECORD_REQUIRED - set(record)
        if missing:
            errors.append(f"{label}: missing required fields {sorted(missing)}")
        for field_name in ("model_id", "suite"):
            value = record.get(field_name)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{label}: {field_name} must be a non-empty string")
        method = record.get("method")
        if method != CALIBRATION_RECORD_METHOD:
            errors.append(f"{label}: method must be {CALIBRATION_RECORD_METHOD!r}, got {method!r}")
        n_graded = record.get("n_graded")
        if isinstance(n_graded, bool) or not isinstance(n_graded, int) or n_graded <= 0:
            errors.append(f"{label}: n_graded must be an int > 0, got {n_graded!r}")
        quality = record.get("quality")
        if isinstance(quality, bool) or not isinstance(quality, (int, float)):
            errors.append(f"{label}: quality must be a number, got {quality!r}")
        elif not math.isfinite(float(quality)) or not 0.0 <= float(quality) <= 1.0:
            errors.append(f"{label}: quality must be finite and within [0.0, 1.0], got {quality!r}")
        if "speed_tokens_per_sec" in record:
            speed = record["speed_tokens_per_sec"]
            if (
                isinstance(speed, bool)
                or not isinstance(speed, (int, float))
                or not math.isfinite(float(speed))
                or float(speed) < 0.0
            ):
                errors.append(
                    f"{label}: speed_tokens_per_sec must be omitted unless a "
                    f"finite number >= 0, got {speed!r}"
                )
        if "quant_label" in record:
            quant = record["quant_label"]
            if not isinstance(quant, str) or not quant.strip():
                errors.append(f"{label}: quant_label must be a non-empty string when present")
        captured = record.get("captured_at")
        if _parse_rfc3339_utc(captured) is None:
            errors.append(
                f"{label}: captured_at must be a strict RFC 3339 (Go time.Time) "
                f"timestamp YYYY-MM-DDTHH:MM:SS[.fraction] with Z or +/-HH:MM offset "
                f"(no stripping, padding, space separator, lowercase t/z, or missing "
                f"seconds), got {captured!r}"
            )
        slot = (
            str(record.get("model_id")),
            str(record.get("suite")),
            str(record.get("quant_label") or ""),
        )
        if slot in seen_slot:
            prev_idx, prev_record = seen_slot[slot]
            if record == prev_record:
                errors.append(f"{label}: exact duplicate record shared with records[{prev_idx}]")
            else:
                errors.append(
                    f"{label}: colliding entry shares the same (model_id, suite, "
                    f"quant_label) slot {slot} with records[{prev_idx}]; "
                    f"easel/fizeau ApplyCalibration deduplicates per model by "
                    f"(suite, quant_label), so differing captured_at or fields cannot "
                    f"both ship"
                )
        else:
            seen_slot[slot] = (idx, record)
        errors.extend(_record_leak_errors(record))
    return errors


def format_records_json(records: Sequence[Mapping[str, Any]]) -> str:
    """Deterministic JSON rendering of a validated ``[]CalibrationRecord`` list."""
    return json.dumps(list(records), indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def format_records_yaml(records: Sequence[Mapping[str, Any]]) -> str:
    """Deterministic stdlib YAML sequence rendering of ``[]CalibrationRecord``."""
    items = list(records)
    if not items:
        return "[]\n"
    lines: list[str] = []
    _emit_yaml(items, 0, lines)
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fizbench-calibrate",
        description="Export fizeau models.yaml manifest v5 calibration patches.",
    )
    parser.add_argument(
        "--input", required=True, help="CONTRACT-003 §2 envelope JSON or result JSONL"
    )
    parser.add_argument(
        "--output",
        default=None,
        help="destination path for the manifest v5 patch document (required unless --records-out)",
    )
    parser.add_argument("--format", choices=["yaml", "json"], default="yaml", dest="fmt")
    parser.add_argument(
        "--catalog-version",
        default=None,
        help="catalog date YYYY-MM-DD (required with --output)",
    )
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
    parser.add_argument(
        "--records-out",
        default=None,
        metavar="PATH",
        help=(
            "write validated easel/fizeau v0.18.0 []CalibrationRecord JSON/YAML to PATH "
            "(format inferred from .yaml/.yml vs .json); exit 2 on validation errors"
        ),
    )
    parser.add_argument(
        "--records-format",
        choices=["json", "yaml"],
        default=None,
        dest="records_format",
        help="record export format (default: inferred from --records-out extension, else json)",
    )
    parser.add_argument(
        "--suite-prefix",
        default="fizbench",
        metavar="PREFIX",
        help=(
            "suite namespace prefix for CalibrationRecord suites (default: fizbench); "
            "must be non-empty and free of whitespace, ':' and '#' so it cannot spoof "
            "the :think-on/:think-off suffixes"
        ),
    )
    parser.add_argument(
        "--quant-label",
        default=None,
        metavar="LABEL",
        help=(
            "explicit non-empty quant_label override for every CalibrationRecord; "
            "otherwise quant_label derives strictly from explicit 'quant' metadata on "
            "the input rows (never from 'backend') and is omitted when absent"
        ),
    )
    parser.add_argument(
        "--captured-at",
        default=None,
        metavar="RFC3339",
        help=(
            "explicit RFC 3339 timestamp (normalized to UTC Z) for CalibrationRecord "
            "captured_at; otherwise the latest input timestamp, else current UTC time"
        ),
    )
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.output is None and args.records_out is None:
        parser.error("--output is required unless --records-out is provided")
    if args.output is not None and args.catalog_version is None:
        parser.error("--catalog-version is required with --output")
    if args.captured_at is not None and _parse_rfc3339_utc(args.captured_at) is None:
        print(
            f"error: --captured-at must be a strict RFC 3339 (Go time.Time) timestamp "
            f"YYYY-MM-DDTHH:MM:SS[.fraction] with Z or +/-HH:MM offset, got {args.captured_at!r}",
            file=sys.stderr,
        )
        return 2
    if args.quant_label is not None and not args.quant_label.strip():
        print(
            "error: --quant-label must be a non-empty string once stripped; omit the flag "
            "to derive quant_label from explicit row 'quant' metadata",
            file=sys.stderr,
        )
        return 2
    if args.output is not None:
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
    calibration_records: list[dict[str, Any]] = []
    records_text: str | None = None
    records_fmt: str | None = None
    if args.records_out is not None:
        try:
            calibration_records = build_calibration_records(
                rows,
                suite_prefix=args.suite_prefix,
                quant_label=args.quant_label,
                captured_at=args.captured_at,
            )
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        record_errors = validate_calibration_records(calibration_records)
        if record_errors:
            print(
                "error: generated CalibrationRecords failed strict validation; nothing written:",
                file=sys.stderr,
            )
            for err in record_errors:
                print(f"  {err}", file=sys.stderr)
            return 2
        if args.records_format is not None:
            records_fmt = args.records_format
        elif args.records_out.lower().endswith((".yaml", ".yml")):
            records_fmt = "yaml"
        else:
            records_fmt = "json"
        records_text = (
            format_records_yaml(calibration_records)
            if records_fmt == "yaml"
            else format_records_json(calibration_records)
        )
    if args.output is not None:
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
    if records_text is not None and args.records_out is not None:
        with open(args.records_out, "w", encoding="utf-8") as fh:
            fh.write(records_text)
        print(
            f"wrote {len(calibration_records)} CalibrationRecord(s) to "
            f"{args.records_out} ({records_fmt})"
        )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
