"""Phase 3: multi-axis empirical Quality / Power calibration and ``fizeau``
manifest v5 catalog patch export (FEAT-008 Phase 3, CONTRACT-003 §3).

Aggregates scored results across areas (``code-exec``/``code``, ``longctx``,
``forge``, ``agent_loop``/adapter rows, ``reasoning``, ``math``, …) per
``(model, quant_or_backend, thinking_mode)`` group into a transparent weighted
composite Quality score (``0.0–100.0``) with a per-area ``benchmarks`` map, then
maps it deterministically to an integer Power (``1–10``) with **no** static
``local_free <= 6`` cap — empirical evidence may lift a local model past the
legacy ceiling (documented via ``override_reason``). Rows whose status is
``skipped_ctx_limit`` are excluded from every denominator.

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
from datetime import datetime
from typing import Any

from fizbench.envelope import _CONTENT_KEYS, SCHEMA_VERSION

__all__ = [
    "AREA_WEIGHTS",
    "OVERRIDE_REASON_LOCAL_FREE",
    "load_rows",
    "normalize_area",
    "aggregate_results",
    "compute_quality",
    "quality_to_power",
    "build_patch",
    "build_manifest",
    "validate_calibration_patch",
    "format_patch_json",
    "format_patch_yaml",
    "main",
]

METHOD = "fizbench-calibrate/v1"

#: Transparent composite weights per canonical area (default 1.0).
AREA_WEIGHTS: dict[str, float] = {
    "reasoning": 1.0,
    "coding": 1.2,
    "long_context": 0.9,
    "tool_use": 1.0,
    "agent_loop": 1.2,
    "math": 0.9,
}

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


def group_key(record: Mapping[str, Any]) -> tuple[str, str, str] | None:
    """``(model, quant_or_backend, thinking_mode)`` for one result row."""
    model = record.get("model")
    if not isinstance(model, str) or not model.strip():
        return None
    meta = _meta(record)
    quant = record.get("quant") or meta.get("quant") or record.get("backend") or meta.get("backend")
    thinking = record.get("thinking_style") or meta.get("thinking_style")
    if thinking is None:
        think = record.get("think", meta.get("think"))
        thinking = ("think" if think else "no-think") if isinstance(think, bool) else None
    return (
        model.strip(),
        str(quant) if quant else "default",
        str(thinking) if thinking else "default",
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
) -> dict[tuple[str, str, str], dict[str, list[int]]]:
    """Sum ``(passed, total)`` per group × canonical area, excluding skipped rows."""
    groups: dict[tuple[str, str, str], dict[str, list[int]]] = {}
    for record in rows:
        key = group_key(record)
        area = normalize_area(record.get("area"))
        if key is None or area is None:
            continue
        counts = _row_passed_total(record)
        if counts is None:
            continue
        acc = groups.setdefault(key, {}).setdefault(area, [0, 0])
        acc[0] += counts[0]
        acc[1] += counts[1]
    return groups


def compute_quality(areas: Mapping[str, Sequence[int]]) -> tuple[float, dict[str, float]]:
    """Weighted composite Quality ``0.0–100.0`` plus per-area percent benchmarks."""
    benchmarks = {
        area: round(100.0 * passed / total, 1)
        for area, (passed, total) in sorted(areas.items())
        if total > 0
    }
    if not benchmarks:
        return 0.0, benchmarks
    weight_sum = sum(AREA_WEIGHTS.get(a, 1.0) for a in benchmarks)
    quality = sum(benchmarks[a] * AREA_WEIGHTS.get(a, 1.0) for a in benchmarks) / weight_sum
    return round(quality, 1), benchmarks


def quality_to_power(quality: float) -> int:
    """Deterministic Quality ``0–100`` → Power ``1–10`` mapping, no local_free cap."""
    q = max(0.0, min(100.0, float(quality)))
    return max(1, min(10, int(q // 10) + 1))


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
) -> dict[str, Any]:
    """Build one manifest v5 per-model patch entry (calibration data only)."""
    if cost_input_per_m is None and deployment_class == "local_free":
        cost_input_per_m = 0.0
    if cost_output_per_m is None and deployment_class == "local_free":
        cost_output_per_m = 0.0
    power = quality_to_power(quality)
    override_reason = (
        OVERRIDE_REASON_LOCAL_FREE if deployment_class == "local_free" and power >= 7 else None
    )
    patch: dict[str, Any] = {
        "model": model,
        "power": power,
        "power_provenance": {
            "method": METHOD,
            "benchmarks": dict(sorted(benchmarks.items())),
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


def _reject_content_leaks(value: Any) -> None:
    if isinstance(value, Mapping):
        for k, v in value.items():
            if k in _CONTENT_KEYS:
                raise ValueError(f"patch contains forbidden content field {k!r}")
            _reject_content_leaks(v)
    elif isinstance(value, list):
        for item in value:
            _reject_content_leaks(item)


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
            if isinstance(val, (Mapping, list)) and val:
                out.append(f"{pad}{_yaml_key(str(key))}:")
                _emit_yaml(val, indent + 1, out)
            else:
                out.append(f"{pad}{_yaml_key(str(key))}: {_yaml_scalar(val)}")
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (Mapping, list)) and item:
                buf: list[str] = []
                _emit_yaml(item, indent + 1, buf)
                out.append(pad + "- " + buf[0].strip())
                out.extend(buf[1:])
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
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    _check_date(args.catalog_version, "catalog-version")
    rows = load_rows(args.input)
    groups = aggregate_results(rows)
    patches = []
    for (model, _quant, _mode), areas in sorted(groups.items()):
        quality, benchmarks = compute_quality(areas)
        patches.append(
            build_patch(
                model,
                quality=quality,
                benchmarks=benchmarks,
                catalog_version=args.catalog_version,
                deployment_class=args.deployment_class,
                cost_input_per_m=args.cost_input_per_m,
                cost_output_per_m=args.cost_output_per_m,
                benchmark_as_of=args.as_of,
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
