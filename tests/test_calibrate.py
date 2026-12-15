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
    CORE_AXES,
    METHOD,
    OVERRIDE_REASON_LOCAL_FREE,
    PARTIAL_COVERAGE_NOTE,
    _reject_content_leaks,
    aggregate_results,
    build_manifest,
    build_patch,
    compute_quality,
    format_patch_json,
    format_patch_yaml,
    group_key,
    load_rows,
    quality_to_power,
    summarize_group,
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
    areas = groups[("free-x", "default", "unknown", "default")]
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
    areas = aggregate_results(rows)[("free-x", "default", "unknown", "default")]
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
        lambda m: m["patches"][0].update(reasoning_content="chain-of-thought trace"),
        lambda m: m["patches"][0].update(thinking="private deliberation"),
        lambda m: m["patches"][0]["power_provenance"].update(thinking="private deliberation"),
        lambda m: m["patches"][0].update(reasoning="axis name outside benchmarks"),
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
    # Partial coverage (2 of 6 core axes) is recorded explicitly, v5-valid.
    assert patch["power_provenance"]["override_reason"] == PARTIAL_COVERAGE_NOTE.format(
        present=2, total=len(CORE_AXES)
    )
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


# ── R1B: think-mode pooling (P1-3) ──────────────────────────────────────────


def test_think_true_and_false_with_same_style_never_pool():
    rows = [
        {
            "area": "reasoning",
            "model": "free-x",
            "pass": True,
            "think": True,
            "thinking_style": "auto",
        },
        {
            "area": "reasoning",
            "model": "free-x",
            "pass": False,
            "think": False,
            "thinking_style": "auto",
        },
    ]
    groups = aggregate_results(rows)
    assert set(groups) == {
        ("free-x", "default", "on", "auto"),
        ("free-x", "default", "off", "auto"),
    }
    assert groups[("free-x", "default", "on", "auto")]["reasoning"] == [1, 1]
    assert groups[("free-x", "default", "off", "auto")]["reasoning"] == [0, 1]


def test_group_key_absent_think_is_unknown():
    key = group_key({"model": "m", "area": "math", "pass": True})
    assert key == ("m", "default", "unknown", "default")


# ── R1B: grader-version pooling refusal (P1-3) ──────────────────────────────


def test_conflicting_grader_versions_refuse_pooling():
    rows = [
        {**_row("reasoning", True), "grader_version": "reasoning=1"},
        {**_row("reasoning", False), "grader_version": "reasoning=2"},
    ]
    with pytest.raises(ValueError, match="grader"):
        aggregate_results(rows)


def test_matching_or_missing_grader_versions_pool_normally():
    same = [
        {**_row("reasoning", True), "grader_version": "reasoning=1"},
        {**_row("reasoning", False), "grader_version": "reasoning=1"},
    ]
    groups = aggregate_results(same)
    assert groups[("free-x", "default", "unknown", "default")]["reasoning"] == [1, 2]
    # Distinct areas may carry their own grader versions; nulls never clash.
    across = [
        {**_row("reasoning", True), "grader_version": "reasoning=1"},
        {**_row("math", True), "grader_version": "math=3"},
    ]
    assert len(aggregate_results(across)) == 1


# ── R1B: CLI multi-variant disambiguation (P1-3) ────────────────────────────


def _think_variant_rows(tmp_path):
    inp = tmp_path / "variants.jsonl"
    lines = [
        json.dumps(
            {
                "area": "reasoning",
                "model": "free-x",
                "pass": True,
                "think": True,
                "thinking_style": "auto",
                "quant": "q4",
            }
        ),
        json.dumps(
            {
                "area": "reasoning",
                "model": "free-x",
                "pass": False,
                "think": False,
                "thinking_style": "auto",
                "quant": "q4",
            }
        ),
    ]
    inp.write_text("\n".join(lines) + "\n")
    return inp


def test_cli_two_think_variants_exit_cleanly_with_code_2(tmp_path):
    inp = _think_variant_rows(tmp_path)
    out = tmp_path / "models.yaml"
    proc = _run_cli("--input", str(inp), "--output", str(out), "--catalog-version", "2026-12-14")
    assert proc.returncode == 2
    assert "Traceback" not in proc.stderr
    assert "free-x" in proc.stderr
    assert "--thinking-mode" in proc.stderr and "--quant" in proc.stderr
    assert not out.exists()


def test_cli_filtered_by_thinking_mode_succeeds(tmp_path):
    inp = _think_variant_rows(tmp_path)
    out = tmp_path / "models.yaml"
    proc = _run_cli(
        "--input",
        str(inp),
        "--output",
        str(out),
        "--catalog-version",
        "2026-12-14",
        "--thinking-mode",
        "on",
    )
    assert proc.returncode == 0, proc.stderr
    text = out.read_text()
    assert 'model: "free-x"' in text
    assert text.count("- model:") <= 1

    out_off = tmp_path / "off.yaml"
    proc = _run_cli(
        "--input",
        str(inp),
        "--output",
        str(out_off),
        "--catalog-version",
        "2026-12-14",
        "--thinking-mode",
        "off",
    )
    assert proc.returncode == 0, proc.stderr


def test_cli_filtered_by_quant_succeeds(tmp_path):
    inp = tmp_path / "quants.jsonl"
    lines = [
        json.dumps({"area": "reasoning", "model": "free-x", "pass": True, "quant": "q4"}),
        json.dumps({"area": "reasoning", "model": "free-x", "pass": True, "quant": "q8"}),
    ]
    inp.write_text("\n".join(lines) + "\n")
    unfiltered = _run_cli(
        "--input", str(inp), "--output", str(tmp_path / "a.yaml"), "--catalog-version", "2026-12-14"
    )
    assert unfiltered.returncode == 2
    assert "--quant" in unfiltered.stderr
    out = tmp_path / "q4.yaml"
    proc = _run_cli(
        "--input",
        str(inp),
        "--output",
        str(out),
        "--catalog-version",
        "2026-12-14",
        "--quant",
        "q4",
    )
    assert proc.returncode == 0, proc.stderr
    assert 'model: "free-x"' in out.read_text()


# ── R1B: valid YAML for empty lists/dicts (P1-6) ────────────────────────────


def test_empty_patch_list_serializes_as_yaml_sequence():
    manifest = build_manifest([], catalog_version="2026-12-14")
    validate_calibration_patch(manifest)
    text = format_patch_yaml(manifest)
    assert "patches: []\n" in text
    assert '"[]"' not in text


def test_nested_empty_containers_serialize_unquoted():
    manifest = {
        "manifest_version": 5,
        "catalog_version": "2026-12-14",
        "patches": [{"model": "free-x", "power_provenance": {}, "empty_list": []}],
    }
    text = format_patch_yaml(manifest)
    assert "power_provenance: {}" in text
    assert "empty_list: []" in text
    assert '"{}"' not in text and '"[]" ' not in text


# ── R1B: axis coverage on partial runs (P2-5) ───────────────────────────────


def test_axis_coverage_computed_on_partial_run():
    summary = summarize_group({"reasoning": [9, 10], "coding": [8, 10]})
    assert summary.axes_present == 2
    assert summary.axes_total == len(CORE_AXES) == 6
    assert abs(summary.axis_coverage - 2 / 6) < 1e-9
    assert not summary.full_coverage
    assert set(summary.missing_axes()) == set(CORE_AXES) - {"reasoning", "coding"}


def test_partial_coverage_recorded_in_override_reason_still_v5_valid():
    patch = build_patch(
        "hosted-y",
        quality=82.0,
        benchmarks={"reasoning": 90.0, "coding": 75.0},
        catalog_version="2026-12-14",
        axes_present=2,
    )
    prov = patch["power_provenance"]
    assert prov["override_reason"] == PARTIAL_COVERAGE_NOTE.format(present=2, total=len(CORE_AXES))
    validate_calibration_patch(build_manifest([patch], catalog_version="2026-12-14"))


def test_partial_coverage_joins_local_free_cap_lift_reason():
    rows = [_row(area, True) for area in ("reasoning", "code-exec", "forge", "agent_loop")]
    rows += [_row("math", False), _row("reasoning", False)]
    areas = aggregate_results(rows)[("free-x", "default", "unknown", "default")]
    summary = summarize_group(areas)
    assert summary.axes_present == 5 and summary.quality >= 65.0
    rebuilt = build_patch(
        "free-x",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        deployment_class="local_free",
        axes_present=summary.axes_present,
    )
    reason = rebuilt["power_provenance"]["override_reason"]
    assert reason.startswith(OVERRIDE_REASON_LOCAL_FREE)
    assert (
        "; " in reason and PARTIAL_COVERAGE_NOTE.format(present=5, total=len(CORE_AXES)) in reason
    )
    validate_calibration_patch(build_manifest([rebuilt], catalog_version="2026-12-14"))


def test_full_coverage_adds_no_partial_note():
    patch = build_patch(
        "hosted-y",
        quality=50.0,
        benchmarks={a: 50.0 for a in CORE_AXES},
        catalog_version="2026-12-14",
        axes_present=len(CORE_AXES),
    )
    assert patch["power_provenance"]["override_reason"] is None


def test_cli_require_full_axes_refuses_partial_runs(tmp_path):
    records = [
        {
            "schema_version": "result-schema/v1",
            "records": [
                {"area": "reasoning", "model": "free-x", "score": {"passed": 9, "total": 10}},
                {"area": "code-exec", "model": "free-x", "score": {"passed": 8, "total": 10}},
            ],
        }
    ]
    inp = tmp_path / "partial.json"
    inp.write_text(json.dumps(records[0]))
    out = tmp_path / "models.yaml"
    proc = _run_cli(
        "--input",
        str(inp),
        "--output",
        str(out),
        "--catalog-version",
        "2026-12-14",
        "--require-full-axes",
    )
    assert proc.returncode == 2
    assert "Traceback" not in proc.stderr
    assert "partial" in proc.stderr.lower()
    assert not out.exists()

    full = tmp_path / "full.json"
    full_records = [
        {"area": area, "model": "free-x", "score": {"passed": 5, "total": 10}}
        for area in ("reasoning", "code-exec", "longctx", "forge", "agent_loop", "math")
    ]
    full.write_text(json.dumps({"schema_version": "result-schema/v1", "records": full_records}))
    out_full = tmp_path / "full.yaml"
    proc = _run_cli(
        "--input",
        str(full),
        "--output",
        str(out_full),
        "--catalog-version",
        "2026-12-14",
        "--require-full-axes",
    )
    assert proc.returncode == 0, proc.stderr
    assert out_full.exists()


# ── R1B: content-leak tightening ────────────────────────────────────────────


@pytest.mark.parametrize(
    "payload",
    [
        {"reasoning_content": "raw trace"},
        {"thinking": "private deliberation"},
        {"nested": [{"reasoning_content": "trace"}]},
        {"power_provenance": {"benchmarks": {"thinking": 1.0}}},
        {"reasoning": "axis name outside benchmarks"},
        {"content": "prompt echo"},
    ],
)
def test_reject_content_leaks_blocks_reasoning_traces(payload):
    with pytest.raises(ValueError):
        _reject_content_leaks(payload)


def test_reject_content_leaks_allows_reasoning_axis_under_benchmarks():
    _reject_content_leaks({"power_provenance": {"benchmarks": {"reasoning": 90.0, "math": 80.0}}})


def test_validate_accepts_reasoning_benchmark_axis_key():
    manifest = _valid_manifest()
    benchmarks = manifest["patches"][0]["power_provenance"]["benchmarks"]
    assert "reasoning" in benchmarks  # the strong local_free patch scores reasoning
    validate_calibration_patch(manifest)
