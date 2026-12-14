"""Phase 3 unit tests: multi-axis Quality/Power calibration, skipped-row
exclusion, local_free override, manifest v5 strict validation, JSON/YAML
formatting, and the ``python -m fizbench.calibrate`` CLI end-to-end (item 152).
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from fizbench.calibrate import (
    METHOD,
    OVERRIDE_REASON_LOCAL_FREE,
    aggregate_results,
    build_manifest,
    build_patch,
    compute_quality,
    format_patch_json,
    format_patch_yaml,
    load_rows,
    quality_to_power,
    validate_calibration_patch,
)


def _row(area: str, passed: bool, model: str = "free-x") -> dict[str, object]:
    return {"area": area, "model": model, "pass": passed}


# ── Multi-axis scoring + skipped_ctx_limit exclusion ────────────────────────


def test_aggregate_excludes_skipped_ctx_limit_rows():
    rows = [
        _row("longctx", True),
        {"area": "longctx", "model": "free-x", "pass": False, "status": "skipped_ctx_limit"},
        {
            "area": "longctx",
            "model": "free-x",
            "graded": {"status": "skipped_ctx_limit"},
        },
        _row("reasoning", True),
        _row("code-exec", True),
    ]
    groups = aggregate_results(rows)
    areas = groups[("free-x", "default", "default")]
    # Skipped rows dropped: long_context is 1/1, never 1/2 or 1/3.
    assert areas["long_context"] == [1, 1]
    assert sum(t for _, t in areas.values()) == 3


def test_compute_quality_weighted_composite():
    quality, benchmarks = compute_quality({"reasoning": [3, 4], "coding": [2, 2]})
    assert benchmarks == {"coding": 100.0, "reasoning": 75.0}
    expected = round((75.0 * 1.0 + 100.0 * 1.2) / (1.0 + 1.2), 1)
    assert quality == expected


def test_quality_to_power_no_local_free_cap():
    assert quality_to_power(100.0) == 10
    assert quality_to_power(70.0) == 8
    assert quality_to_power(65.0) == 7  # would be capped at 6 under legacy static rules
    assert quality_to_power(0.0) == 1


# ── local_free override provenance ──────────────────────────────────────────


def _strong_local_free_patch() -> dict[str, object]:
    rows = [_row(area, True) for area in ("reasoning", "code-exec", "forge", "agent_loop")]
    rows += [_row("math", False), _row("reasoning", False)]
    areas = aggregate_results(rows)[("free-x", "default", "default")]
    quality, benchmarks = compute_quality(areas)
    assert quality >= 65.0, quality
    patch = build_patch(
        "free-x",
        quality=quality,
        benchmarks=benchmarks,
        catalog_version="2026-12-14",
        deployment_class="local_free",
    )
    return patch


def test_high_scoring_local_free_earns_power_ge7_with_override_and_zero_costs():
    patch = _strong_local_free_patch()
    assert patch["power"] >= 7
    prov = patch["power_provenance"]
    assert prov["override_reason"] == OVERRIDE_REASON_LOCAL_FREE
    assert prov["cost_input_per_m"] == 0.0
    assert prov["cost_output_per_m"] == 0.0
    assert prov["method"] == METHOD
    validate_calibration_patch(build_manifest([patch], catalog_version="2026-12-14"))


def test_hosted_model_without_costs_renders_null():
    patch = build_patch(
        "hosted-y",
        quality=42.0,
        benchmarks={"reasoning": 42.0},
        catalog_version="2026-12-14",
    )
    prov = patch["power_provenance"]
    assert prov["cost_input_per_m"] is None
    assert prov["override_reason"] is None


# ── Manifest v5 strict validation ───────────────────────────────────────────


def _valid_manifest() -> dict[str, object]:
    patch = _strong_local_free_patch()
    return build_manifest([patch], catalog_version="2026-12-14")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda m: m.update(manifest_version=4),
        lambda m: m.update(catalog_version="2026-13-40"),
        lambda m: m.update(catalog_version="not-a-date"),
        lambda m: m["patches"][0].update(power=0),
        lambda m: m["patches"][0].update(power=11),
        lambda m: m["patches"][0].update(power="7"),
        lambda m: m["patches"][0].update(power=True),
        lambda m: m["patches"][0].update(session="leaked transcript"),
        lambda m: m["patches"][0].update(bogus_field=1),
        lambda m: m["patches"][0]["power_provenance"].update(transcript=[{"role": "user"}]),
        lambda m: m["patches"][0]["power_provenance"].update(extra_cost=1.0),
        lambda m: m.update(top_level_extra=True),
    ],
)
def test_validate_calibration_patch_rejects_bad_manifests(mutate):
    manifest = _valid_manifest()
    mutate(manifest)
    with pytest.raises(ValueError):
        validate_calibration_patch(manifest)


def test_validate_accepts_strong_manifest():
    validate_calibration_patch(_valid_manifest())


# ── Formatters + CLI end-to-end ─────────────────────────────────────────────


def test_formatters_round_trip_structurally():
    manifest = _valid_manifest()
    parsed_json = json.loads(format_patch_json(manifest))
    assert parsed_json == manifest
    yaml_text = format_patch_yaml(manifest)
    assert yaml_text.startswith('manifest_version: 5\ncatalog_version: "2026-12-14"\n')
    assert f"power: {manifest['patches'][0]['power']}\n" in yaml_text
    # Deterministic: repeated formatting is byte-identical.
    assert format_patch_yaml(manifest) == yaml_text


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "fizbench.calibrate", *args],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_cli_end_to_end_from_phase2b_envelope(tmp_path):
    records = [
        {
            "schema_version": "result-schema/v1",
            "run_id": "run-1",
            "harness": "fizbench",
            "timestamp": "2026-12-14T17:00:00Z",
            "records": [
                {
                    "area": "reasoning",
                    "model": "free-x",
                    "score": {"passed": 9, "total": 10, "pass_rate": 0.9},
                    "metadata": {"quant": "q4", "thinking_style": "medium"},
                },
                {
                    "area": "code-exec",
                    "model": "free-x",
                    "score": {"passed": 8, "total": 10, "pass_rate": 0.8},
                    "metadata": {"quant": "q4", "thinking_style": "medium"},
                },
                {
                    "area": "longctx",
                    "model": "free-x",
                    "pass": False,
                    "status": "skipped_ctx_limit",
                    "metadata": {"quant": "q4", "thinking_style": "medium"},
                },
            ],
        }
    ]
    inp = tmp_path / "envelope.json"
    inp.write_text(json.dumps(records[0]))
    out_yaml = tmp_path / "models.yaml"
    proc = _run_cli(
        "--input",
        str(inp),
        "--output",
        str(out_yaml),
        "--format",
        "yaml",
        "--catalog-version",
        "2026-12-14",
        "--deployment-class",
        "local_free",
    )
    assert proc.returncode == 0, proc.stderr
    text = out_yaml.read_text()
    assert "manifest_version: 5" in text
    assert 'model: "free-x"' in text
    assert "override_reason" in text
    assert "cost_input_per_m: 0.0" in text
    assert "cost_output_per_m: 0.0" in text
    assert "skipped" not in text.lower()

    out_json = tmp_path / "patch.json"
    proc = _run_cli(
        "--input",
        str(inp),
        "--output",
        str(out_json),
        "--format",
        "json",
        "--catalog-version",
        "2026-12-14",
    )
    assert proc.returncode == 0, proc.stderr
    manifest = json.loads(out_json.read_text())
    validate_calibration_patch(manifest)
    patch = manifest["patches"][0]
    assert patch["model"] == "free-x"
    assert 1 <= patch["power"] <= 10
    assert patch["power_provenance"]["benchmarks"] == {"coding": 80.0, "reasoning": 90.0}
    assert patch["power_provenance"]["override_reason"] is None
    assert patch["benchmark_as_of"] == "2026-12-14"


def test_load_rows_accepts_jsonl_and_rejects_bad_schema(tmp_path):
    lines = [json.dumps(_row("reasoning", True)), json.dumps(_row("math", False))]
    p = tmp_path / "rows.jsonl"
    p.write_text("\n".join(lines) + "\n")
    rows = load_rows(str(p))
    assert len(rows) == 2
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema_version": "wrong/v9", "records": []}))
    with pytest.raises(ValueError):
        load_rows(str(bad))
