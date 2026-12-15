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
    _MODEL_FIELDS,
    _PROVENANCE_FIELDS,
    CAP_REASON_AGENT_LOOP_LE3,
    CAP_REASON_AGENT_LOOP_MISSING_CORE,
    CAP_REASON_ENDPOINT_ONLY,
    CAP_REASON_SINGLE_AXIS,
    CAP_REASON_TWO_AXIS_NO_AGENT,
    CAP_REASON_WEAK_CORE,
    CORE_AXES,
    METHOD,
    OVERRIDE_REASON_LOCAL_FREE,
    PARTIAL_COVERAGE_NOTE,
    _reject_content_leaks,
    aggregate_results,
    build_manifest,
    build_patch,
    compute_power,
    compute_quality,
    coverage_power_cap,
    format_patch_json,
    format_patch_yaml,
    group_key,
    load_rows,
    quality_to_power,
    quality_to_raw_power,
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
    # P4A-2 difficulty weights: reasoning 1.25, coding 1.5.
    expected = round((75.0 * 1.25 + 100.0 * 1.5) / (1.25 + 1.5), 1)
    assert quality == expected


@pytest.mark.parametrize(
    "quality,power",
    [
        (100.0, 10),
        (94.0, 10),
        (93.9, 9),
        (88.0, 9),
        (87.9, 8),
        (82.0, 8),
        (81.9, 7),
        (75.0, 7),
        (74.9, 6),
        (65.0, 6),
        (64.9, 5),
        (55.0, 5),
        (54.9, 4),
        (45.0, 4),
        (44.9, 3),
        (35.0, 3),
        (34.9, 2),
        (25.0, 2),
        (24.9, 1),
        (0.0, 1),
    ],
)
def test_quality_to_raw_power_tiered_ladder(quality, power):
    # Tiered non-linear ladder replaces the legacy linear floor(q/10)+1 mapping.
    assert quality_to_raw_power(quality) == power


def test_quality_to_power_alias_matches_raw_ladder():
    assert quality_to_power(90.0) == quality_to_raw_power(90.0) == 9


@pytest.mark.parametrize(
    "axes,cap",
    [
        (("reasoning",), 5),  # single axis never exceeds Power 5
        (("agent_loop",), 5),  # ...even when the lone axis is agent_loop
        (("coding", "long_context"), 6),
        (("coding", "agent_loop"), 8),  # agent_loop within <= 3 axes
        (("coding", "reasoning", "tool_use"), 7),  # endpoint-only multi-axis lift
        (("agent_loop", "coding", "tool_use", "reasoning"), 10),
        (("coding", "reasoning", "tool_use", "long_context", "agent_loop"), 10),
        (("agent_loop", "coding", "reasoning", "long_context"), 9),  # tool_use missing
        (("agent_loop", "coding", "tool_use", "math"), 10),  # extra area changes nothing
        (("reasoning", "long_context", "math"), 7),
    ],
)
def test_coverage_power_cap_table(axes, cap):
    assert coverage_power_cap(axes) == cap
    # Mapping form (axis -> score) behaves identically.
    assert coverage_power_cap({a: 90.0 for a in axes}) == cap


def test_coverage_power_cap_ignores_non_core_axes():
    # Regression (item 152 review P1): unknown/custom benchmark areas must not
    # inflate the coverage count or lift a run into a higher cap.
    # One core axis + two custom areas stays single-axis capped at 5.
    assert coverage_power_cap({"coding": 95.0, "custom_a": 95.0, "custom_b": 95.0}) == 5
    assert coverage_power_cap(["coding", "custom_a", "custom_b"]) == 5
    # Zero core axes stays capped at 5.
    assert coverage_power_cap({"custom_only": 95.0}) == 5
    assert coverage_power_cap(["custom_only"]) == 5
    # Three core axes with agent_loop stay capped at 8 even with a custom area.
    mixed = {"agent_loop": 95.0, "coding": 95.0, "tool_use": 95.0, "custom_x": 95.0}
    assert coverage_power_cap(mixed) == 8
    assert coverage_power_cap(list(mixed)) == 8
    # ...and it flows through compute_power: raw 10 is held to the coverage cap,
    # with the reason text describing the true core-axis count (<=3 axes).
    power, _raw, cap, reasons = compute_power(95.0, mixed)
    assert cap == 8 and power == 8
    assert CAP_REASON_AGENT_LOOP_LE3.format(cap=8) in reasons


def test_compute_power_custom_areas_do_not_lift_cap():
    # A strong single-core-area run plus junk areas keeps the single-axis cap 5
    # and names it in the reason string.
    benchmarks = {"coding": 95.0, "custom_a": 95.0, "custom_b": 95.0}
    power, raw_power, cap, reasons = compute_power(95.0, benchmarks)
    assert raw_power == 10
    assert cap == 5 and power == 5
    assert CAP_REASON_SINGLE_AXIS.format(cap=5) in reasons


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
    # Two-axis coverage without agent_loop caps at Power 6; partial coverage
    # (2 of 6 core axes) is still recorded explicitly, v5-valid.
    assert patch["power"] == 6
    assert patch["power_provenance"]["override_reason"] == "; ".join(
        [
            CAP_REASON_TWO_AXIS_NO_AGENT.format(cap=6),
            PARTIAL_COVERAGE_NOTE.format(present=2, total=len(CORE_AXES)),
        ]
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
    # Raw tier says 8, but two-axis coverage without agent_loop caps at 6.
    assert patch["power"] == 6
    assert prov["override_reason"] == "; ".join(
        [
            CAP_REASON_TWO_AXIS_NO_AGENT.format(cap=6),
            PARTIAL_COVERAGE_NOTE.format(present=2, total=len(CORE_AXES)),
        ]
    )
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
        quality=80.0,
        benchmarks={a: 80.0 for a in CORE_AXES},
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


# ── P4A-2: Phase 4A empirical regressions, guards, frontier unlock ─────────


def _scored_row(area: str, passed: int, total: int, model: str = "m") -> dict[str, object]:
    return {"area": area, "model": model, "score": {"passed": passed, "total": total}}


def _single_group_summary(rows: list[dict[str, object]]):
    areas = aggregate_results(rows)[("m", "default", "unknown", "default")]
    return summarize_group(areas)


def test_phase4a_single_axis_reasoning_80_caps_at_power_5():
    summary = _single_group_summary([_scored_row("ds4-eval", 4, 5)])
    assert summary.benchmarks == {"reasoning": 80.0}
    assert summary.raw_power == 7
    assert summary.power_cap == 5
    assert summary.cap_reasons == (CAP_REASON_SINGLE_AXIS.format(cap=5),)
    patch = build_patch(
        "m",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        axes_present=summary.axes_present,
    )
    # Legacy linear mapping said 9; a single axis never exceeds Power 5.
    assert patch["power"] == 5


def test_phase4a_two_axis_coding_longctx_caps_at_power_6():
    summary = _single_group_summary([_scored_row("code-exec", 5, 6), _scored_row("longctx", 4, 4)])
    assert summary.benchmarks == {"coding": 83.3, "long_context": 100.0}
    assert summary.raw_power == 9
    assert summary.power_cap == 6
    patch = build_patch(
        "m",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        axes_present=summary.axes_present,
    )
    # Legacy linear mapping said 10; two axes without agent_loop cap at 6.
    assert patch["power"] == 6


def test_phase4a_endpoint_only_four_axes_lift_local_free_to_power_7():
    summary = _single_group_summary(
        [
            _scored_row("code-exec", 19, 20),  # coding 95.0
            _scored_row("ds4-eval", 19, 20),  # reasoning 95.0
            _scored_row("forge", 19, 20),  # tool_use 95.0
            _scored_row("longctx", 8, 8),  # long_context 100.0
        ]
    )
    assert summary.axes_present == 4
    assert summary.raw_power == 10
    assert summary.power_cap == 7
    patch = build_patch(
        "m",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        deployment_class="local_free",
        axes_present=summary.axes_present,
    )
    # Endpoint-only evidence lifts above legacy local_free <= 6 but never to 8-10.
    assert patch["power"] == 7
    reason = patch["power_provenance"]["override_reason"]
    assert CAP_REASON_ENDPOINT_ONLY.format(cap=7) in reason
    assert OVERRIDE_REASON_LOCAL_FREE in reason
    assert PARTIAL_COVERAGE_NOTE.format(present=4, total=len(CORE_AXES)) in reason
    validate_calibration_patch(build_manifest([patch], catalog_version="2026-12-14"))


def test_weak_core_axis_guard_blocks_high_recall_masking_broken_coding():
    summary = _single_group_summary(
        [
            _scored_row("code-exec", 3, 8),  # coding 37.5% -> weak core axis
            _scored_row("longctx", 4, 4),  # long_context 100%
            _scored_row("ds4-eval", 9, 10),  # reasoning 90%
            _scored_row("forge", 17, 20),  # tool_use 85%
        ]
    )
    assert summary.benchmarks == {
        "coding": 37.5,
        "long_context": 100.0,
        "reasoning": 90.0,
        "tool_use": 85.0,
    }
    assert summary.raw_power == 6
    assert summary.power_cap == 6  # weak-axis guard binds under coverage cap 7
    expected_weak_reason = CAP_REASON_WEAK_CORE.format(detail="coding 37.5% < 60%", cap=6)
    assert expected_weak_reason in summary.cap_reasons
    patch = build_patch(
        "m",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        axes_present=summary.axes_present,
    )
    # High needle/recall scores cannot mask broken code execution: capped <= 6.
    assert patch["power"] <= 6
    assert expected_weak_reason in patch["power_provenance"]["override_reason"]


def test_frontier_agent_loop_with_core_axes_unlocks_power_10():
    rows = [_scored_row(a, 47, 50) for a in ("agent_loop", "code-exec", "forge", "ds4-eval")]
    summary = _single_group_summary(rows)
    assert all(v == 94.0 for v in summary.benchmarks.values())
    assert summary.raw_power == 10
    assert summary.power_cap == 10
    assert summary.cap_reasons == ()
    patch = build_patch(
        "frontier-x",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        axes_present=summary.axes_present,
    )
    assert patch["power"] == 10
    # Only the honest partial-coverage note remains (4 of 6 core axes).
    assert patch["power_provenance"]["override_reason"] == PARTIAL_COVERAGE_NOTE.format(
        present=4, total=len(CORE_AXES)
    )


def test_frontier_band_88_to_93_unlocks_power_9():
    rows = [_scored_row(a, 45, 50) for a in ("agent_loop", "code-exec", "forge", "ds4-eval")]
    summary = _single_group_summary(rows)
    assert summary.raw_power == 9
    assert summary.power_cap == 10
    patch = build_patch(
        "frontier-x",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        axes_present=summary.axes_present,
    )
    assert patch["power"] == 9


def test_frontier_without_tool_use_caps_at_power_9():
    rows = [_scored_row(a, 47, 50) for a in ("agent_loop", "code-exec", "ds4-eval", "longctx")]
    summary = _single_group_summary(rows)
    assert summary.axes_present == 4
    assert summary.raw_power == 10
    assert summary.power_cap == 9  # agent_loop present, tool_use missing
    patch = build_patch(
        "frontier-x",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        axes_present=summary.axes_present,
    )
    assert patch["power"] == 9
    assert (
        CAP_REASON_AGENT_LOOP_MISSING_CORE.format(cap=9)
        in patch["power_provenance"]["override_reason"]
    )


def test_emitted_patches_have_zero_schema_additions_and_no_leaks():
    rows = [
        _scored_row("agent_loop", 47, 50),
        _scored_row("code-exec", 19, 20),
        _scored_row("forge", 19, 20),
        _scored_row("ds4-eval", 19, 20),
        _scored_row("longctx", 8, 8),
        _scored_row("math", 9, 10),
    ]
    summary = _single_group_summary(rows)
    patch = build_patch(
        "schema-x",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        axes_present=summary.axes_present,
    )
    manifest = build_manifest([patch], catalog_version="2026-12-14")
    validated = validate_calibration_patch(manifest)
    # The dataclass carries diagnostics that must never reach emitted documents.
    assert isinstance(summary.raw_power, int)
    assert isinstance(summary.power_cap, int)
    assert isinstance(summary.cap_reasons, tuple)
    assert set(validated) == {"manifest_version", "catalog_version", "patches"}
    emitted = validated["patches"][0]
    assert set(emitted) <= _MODEL_FIELDS
    assert set(emitted["power_provenance"]) == _PROVENANCE_FIELDS
    json_text = format_patch_json(validated)
    yaml_text = format_patch_yaml(validated)
    for diagnostic in ("raw_power", "power_cap", "cap_reasons"):
        assert diagnostic not in json_text
        assert diagnostic not in yaml_text
    # Content-leak checks stay intact on the emitted document shape.
    leaked = json.loads(json_text)
    leaked["patches"][0]["power_provenance"]["reasoning_content"] = "trace"
    with pytest.raises(ValueError):
        validate_calibration_patch(leaked)


# ── Slice S2 (Finding #5): thresholds evaluate unrounded percentages ────────


def test_weak_axis_guard_trips_on_unrounded_below_sixty_despite_display_rounding():
    # coding 59.96% displays as 60.0 but must still trip the weak-axis guard.
    summary = _single_group_summary(
        [
            _scored_row("code-exec", 5996, 10000),  # coding 59.96%
            _scored_row("agent_loop", 1000, 1000),
            _scored_row("forge", 1000, 1000),
            _scored_row("ds4-eval", 1000, 1000),
        ]
    )
    assert summary.benchmarks["coding"] == 60.0  # display rounding hides the dip
    assert summary.power_cap == 6
    expected_weak_reason = CAP_REASON_WEAK_CORE.format(detail="coding 59.96% < 60%", cap=6)
    assert expected_weak_reason in summary.cap_reasons
    patch = build_patch(
        "m",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        axes_present=summary.axes_present,
        quality_raw=summary.quality_raw,
        benchmarks_raw=summary.benchmarks_raw,
    )
    assert patch["power"] == 6
    assert expected_weak_reason in patch["power_provenance"]["override_reason"]
    # Display emission stays rounded even though thresholds saw 59.96.
    assert patch["power_provenance"]["benchmarks"]["coding"] == 60.0


def test_weak_axis_guard_does_not_trip_at_exactly_sixty():
    summary = _single_group_summary(
        [
            _scored_row("code-exec", 6000, 10000),  # coding 60.00%
            _scored_row("agent_loop", 1000, 1000),
            _scored_row("forge", 1000, 1000),
            _scored_row("ds4-eval", 1000, 1000),
        ]
    )
    assert summary.benchmarks["coding"] == 60.0
    assert not any("weak core axis" in reason for reason in summary.cap_reasons)
    assert summary.power_cap == 10


def test_composite_quality_tier_uses_unrounded_value_not_display_rounding():
    # Weighted composite 93.96% displays as 94.0 but must stay raw tier 9.
    summary = summarize_group({"reasoning": [9396, 10000]})
    assert summary.quality == 94.0  # display rounding crosses the tier boundary
    assert quality_to_raw_power(round(summary.quality, 1)) == 10  # what rounding would give
    assert summary.raw_power == 9  # unrounded 93.96 keeps tier 9
    assert quality_to_raw_power(93.96) == 9


def test_exact_boundary_fixture_emits_power_ten_not_nine():
    # 966/1000 agent_loop, 951/1000 coding, 935/1000 tool_use, 824/1000 math
    # → exact weighted Quality 94 → Power 10 (not float-undershoot tier 9).
    areas = {
        "agent_loop": [966, 1000],
        "coding": [951, 1000],
        "tool_use": [935, 1000],
        "math": [824, 1000],
    }
    summary = summarize_group(areas)
    assert summary.raw_power == 10
    patch = build_patch(
        "boundary-x",
        quality=summary.quality,
        benchmarks=summary.benchmarks,
        catalog_version="2026-12-14",
        axes_present=summary.axes_present,
        quality_raw=summary.quality_raw,
        benchmarks_raw=summary.benchmarks_raw,
    )
    assert patch["power"] == 10


def test_weak_axis_reason_never_renders_sixty_when_below_threshold():
    from fractions import Fraction

    from fizbench.calibrate import _format_weak_axis_pct, _weak_core_axis_failures

    pct = Fraction(60 * 10**16 - 1, 10**16)
    formatted = _format_weak_axis_pct(pct)
    assert formatted != "60"
    assert formatted.startswith("59.")
    assert "60% < 60%" not in ", ".join(
        f"{area} {_format_weak_axis_pct(val)}% < 60%"
        for area, val in _weak_core_axis_failures({"coding": pct})
    )


def test_build_patch_rounds_display_benchmarks_while_thresholds_use_raw():
    patch = build_patch(
        "m",
        quality=90.0,
        benchmarks={"coding": 59.96, "agent_loop": 100.0, "tool_use": 100.0},
        catalog_version="2026-12-14",
        axes_present=3,
        quality_raw=90.0,
        benchmarks_raw={"coding": 59.96, "agent_loop": 100.0, "tool_use": 100.0},
    )
    assert patch["power_provenance"]["benchmarks"]["coding"] == 60.0
    assert patch["power"] == 6
    assert "coding 59.96% < 60%" in patch["power_provenance"]["override_reason"]


def _envelope_for_axes(model: str, axes: dict[str, tuple[int, int]]) -> dict:
    return {
        "schema_version": "result-schema/v1",
        "run_id": "run-exact",
        "harness": "fizbench",
        "timestamp": "2026-12-14T17:00:00Z",
        "records": [
            {
                "area": area,
                "model": model,
                "score": {
                    "passed": passed,
                    "total": total,
                    "pass_rate": passed / total,
                },
                "metadata": {"quant": "q4", "thinking_style": "medium"},
            }
            for area, (passed, total) in axes.items()
        ],
    }


def test_cli_exact_fraction_four_axes_one_pass_below_94_emits_power_nine(tmp_path):
    """10**18 denominator: composite ~93.999…% must cap Power at 9, not float-overshoot 10."""
    denom = 10**18
    one_below_94 = 94 * 10**16 - 1
    envelope = _envelope_for_axes(
        "precision-x",
        {
            "agent_loop": (one_below_94, denom),
            "coding": (one_below_94, denom),
            "tool_use": (one_below_94, denom),
            "reasoning": (one_below_94, denom),
        },
    )
    inp = tmp_path / "exact-94.json"
    out_yaml = tmp_path / "models.yaml"
    inp.write_text(json.dumps(envelope))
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
        "hosted",
    )
    assert proc.returncode == 0, proc.stderr
    text = out_yaml.read_text()
    assert "power: 9" in text
    assert "power: 10" not in text


def test_cli_exact_fraction_coding_one_pass_below_60_emits_power_six(tmp_path):
    """10**18 denominator: coding 60·10**16−1 passes must weak-cap Power at 6 with <60% reason."""
    denom = 10**18
    coding_one_below = 60 * 10**16 - 1
    envelope = _envelope_for_axes(
        "weak-coding-x",
        {
            "coding": (coding_one_below, denom),
            "agent_loop": (denom, denom),
            "tool_use": (denom, denom),
            "reasoning": (denom, denom),
        },
    )
    inp = tmp_path / "weak-coding.json"
    out_yaml = tmp_path / "models.yaml"
    inp.write_text(json.dumps(envelope))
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
        "hosted",
    )
    assert proc.returncode == 0, proc.stderr
    text = out_yaml.read_text()
    assert "power: 6" in text
    assert "power: 9" not in text
    assert "60% < 60%" not in text
    assert "60.00% < 60%" not in text
    assert "< 60" in text
