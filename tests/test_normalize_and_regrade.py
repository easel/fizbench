from __future__ import annotations

import json
from typing import Any

import pytest

from fizbench import schema
from fizbench.areas import ds4_eval
from fizbench.normalize import _normalize_pass_rate, normalize_result
from fizbench.regrade import _format_markdown, regrade_result
from fizbench.schema import CanonicalResult


def _fake_choice_row_legacy(*, case_id: str, output: str, ok: bool) -> dict[str, Any]:
    return {
        "id": case_id,
        "source": "GPQA Diamond",
        "kind": "choice",
        "prompt": "...",
        "output": output,
        "reasoning_content": "",
        "ok": ok,
        "graded_pass": ok,
        "strict_pass": ok,
        "format_pass": True,
        "semantic_hint": ok,
        "semantic_pass": False,
        "given": "B" if ok else "A",
        "correct": ["B"],
        "status": "passed" if ok else "failed",
        "wall_s": 1.5,
        "completion_tokens": 200,
        "thinking_tokens": 50,
        "http_status": 200,
    }


def _fake_choice_row_current(*, case_id: str, content: str, passed: bool) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "source": "GPQA Diamond",
        "kind": "choice",
        "content": content,
        "reasoning_content": "",
        "pass": passed,
        "graded": {
            "pass": passed,
            "given": "B" if passed else "A",
            "correct": "B",
            "status": "passed" if passed else "failed",
            "format_pass": True,
            "semantic_hint": passed,
        },
        "wall_seconds": 1.5,
        "completion_tokens": 200,
        "reasoning_tokens": 50,
        "http_status": 200,
    }


def _real_ds4_case_id(kind: str = "choice") -> str:
    for c in ds4_eval.DS4_EVAL_CASES:
        if c.get("kind") == kind:
            return str(c["id"])
    raise RuntimeError(f"no ds4 case of kind={kind!r} in fixture")


def test_schema_version_is_pinned():
    assert isinstance(schema.SCHEMA_VERSION, int)
    assert CanonicalResult().schema_version == schema.SCHEMA_VERSION


def test_schema_version_is_v2_or_higher():
    assert schema.SCHEMA_VERSION >= 2


def test_host_info_dataclass_defaults():
    from fizbench.schema import GpuInfo, HostInfo

    h = HostInfo()
    assert h.os_pretty is None
    assert h.kernel is None
    assert h.wsl_version is None
    assert h.docker_version is None
    assert h.nvidia_driver is None
    assert h.nvidia_ctk_version is None
    assert h.cpu_model is None
    assert h.nproc is None
    assert h.ram_gb is None
    assert h.gpus == []
    assert h.cuda_visible_devices is None
    assert h.source is None
    assert h.collector is None
    assert h.collected_at is None
    g = GpuInfo()
    assert g.index is None
    assert g.name is None
    assert g.vram_gb is None


def test_canonical_result_with_host_none_loads_cleanly():
    canon = schema.from_dict({"area": "ds4-eval", "rows": []})
    assert canon.host is None
    canon2 = schema.from_dict({"area": "ds4-eval", "host": None, "rows": []})
    assert canon2.host is None


def test_each_area_module_exports_grader_version():
    from fizbench.areas import (
        agent,
        agent_recorded,
        gsm8k,
        hellaswag,
        humaneval,
        longctx,
        smoke,
        truthfulqa_mc1,
    )

    for mod in (
        ds4_eval,
        smoke,
        gsm8k,
        hellaswag,
        truthfulqa_mc1,
        humaneval,
        longctx,
        agent,
        agent_recorded,
    ):
        assert isinstance(getattr(mod, "GRADER_VERSION", None), int)


def test_legacy_schema_normalizes():
    raw = {
        "area": "ds4-eval",
        "suite": "ds4-eval",
        "lucebench_version": "0.2.4",
        "thinking_enabled": False,
        "pass_rate": 0.5,
        "strict_pass_rate": 0.5,
        "rows": [
            _fake_choice_row_legacy(case_id="A", output="Answer: B", ok=True),
            _fake_choice_row_legacy(case_id="B", output="Answer: A", ok=False),
        ],
    }
    canon = normalize_result(raw)
    assert canon.area == "ds4-eval"
    assert canon.n == 2
    assert canon.rows[0].case_id == "A"
    assert canon.rows[0].content == "Answer: B"
    assert canon.rows[0].wall_seconds == 1.5
    assert canon.rows[0].reasoning_tokens == 50
    assert canon.rows[0].graded["pass"] is True
    assert canon.rows[0].graded["strict_pass"] is True
    assert canon.rows[1].graded["pass"] is False
    assert canon.strict_pass_rate == pytest.approx(0.5)


def test_current_schema_normalizes():
    raw = {
        "area": "ds4-eval",
        "lucebench_version": "0.2.7",
        "think": True,
        "pass_rate": 50.0,
        "rows": [
            _fake_choice_row_current(case_id="X", content="Answer: B", passed=True),
            _fake_choice_row_current(case_id="Y", content="Answer: A", passed=False),
        ],
    }
    canon = normalize_result(raw)
    assert canon.area == "ds4-eval"
    assert canon.mode == "think"
    assert canon.rows[0].case_id == "X"
    assert canon.rows[0].content == "Answer: B"
    assert canon.strict_pass_rate == pytest.approx(0.5)
    assert canon.metrics["pass_rate_unit"] == "normalized_from_legacy_percent"
    assert canon.metrics["declared_strict_pass_rate"] == pytest.approx(0.5)


def test_pass_rate_unit_detection():
    assert _normalize_pass_rate(0.5761) == (pytest.approx(0.5761), "fraction")
    assert _normalize_pass_rate(0.0) == (0.0, "fraction")
    assert _normalize_pass_rate(1.0) == (1.0, "fraction")
    frac, tag = _normalize_pass_rate(77.17)
    assert frac == pytest.approx(0.7717)
    assert tag == "normalized_from_legacy_percent"
    assert _normalize_pass_rate(None) == (0.0, "missing")
    assert _normalize_pass_rate(-1) == (0.0, "missing")
    assert _normalize_pass_rate(150.0)[1] == "clamped"


def test_normalizer_drops_dead_semantic_pass_rate():
    raw = {
        "area": "ds4-eval",
        "rows": [_fake_choice_row_legacy(case_id="A", output="Answer: B", ok=True)],
        "semantic_pass_rate": 0.0,
        "semantic_passed": 0,
    }
    canon = normalize_result(raw)
    assert "semantic_pass_rate" not in canon.metrics
    assert "semantic_passed" not in canon.metrics

    raw_with_judge = {
        "area": "ds4-eval",
        "rows": [_fake_choice_row_legacy(case_id="A", output="Answer: B", ok=True)],
        "metrics": {"semantic_judge": {"gpt5-grader": {"pass_rate": 0.8}}},
        "semantic_pass_rate": 0.0,
    }
    canon2 = normalize_result(raw_with_judge)
    assert canon2.metrics["semantic_judge"]["gpt5-grader"]["pass_rate"] == 0.8


def test_thinking_control_inferred_from_rows_when_no_flag():
    raw = {
        "area": "ds4-eval",
        "think": False,
        "rows": [
            {
                **_fake_choice_row_current(case_id="A", content="X", passed=True),
                "reasoning_tokens": 0,
            },
            {
                **_fake_choice_row_current(case_id="B", content="Y", passed=False),
                "reasoning_tokens": 200,
            },
        ],
    }
    canon = normalize_result(raw)
    assert canon.mode == "nothink"
    assert canon.thinking_control_honored is False
    assert canon.contradicting_rows == 1


def test_normalize_picks_up_explicit_host_block():
    raw = {
        "area": "ds4-eval",
        "host": {
            "os_pretty": "Ubuntu 22.04.3 LTS",
            "wsl_version": "wsl2",
            "gpus": [
                {
                    "index": 0,
                    "name": "NVIDIA RTX 5090",
                    "sm": "12.0",
                    "vram_gb": 24,
                    "power_limit_w": 175,
                }
            ],
            "source": "props",
            "collected_at": "2026-05-28T20:31:42Z",
        },
        "rows": [_fake_choice_row_current(case_id="A", content="B", passed=True)],
    }
    canon = normalize_result(raw)
    assert canon.host is not None
    assert canon.host.source == "props"
    assert canon.host.wsl_version == "wsl2"
    assert len(canon.host.gpus) == 1
    assert canon.host.gpus[0].name == "NVIDIA RTX 5090"


def test_normalize_historical_result_gets_unknown_host():
    raw = {
        "area": "ds4-eval",
        "rows": [_fake_choice_row_legacy(case_id="A", output="Answer: B", ok=True)],
    }
    canon = normalize_result(raw)
    assert canon.host is not None
    assert canon.host.source == "unknown"
    assert canon.host.os_pretty is None
    assert canon.host.gpus == []


def test_normalize_extracts_host_from_props_helper():
    from fizbench.normalize import extract_host_from_props

    props = {
        "host": {
            "os_pretty": "Ubuntu 22.04.3 LTS",
            "kernel": "6.6.87.2-microsoft-standard-WSL2",
            "wsl_version": "wsl2",
            "nvidia_driver": "596.36",
            "nvidia_ctk_version": "1.16.2",
            "gpus": [{"index": 0, "name": "NVIDIA RTX 5090", "vram_gb": 24}],
            "source": "lucebox.sh",
        }
    }
    h = extract_host_from_props(props)
    assert h is not None
    assert h.wsl_version == "wsl2"
    assert h.nvidia_ctk_version == "1.16.2"
    assert h.gpus[0].vram_gb == 24
    assert h.source == "props"
    assert h.collector == "lucebox.sh"
    assert extract_host_from_props(None) is None
    assert extract_host_from_props({}) is None
    assert extract_host_from_props({"host": None}) is None


def test_semantic_hint_does_not_contribute_to_strict_pass():
    raw = {
        "area": "ds4-eval",
        "rows": [
            {
                **_fake_choice_row_current(case_id="A", content="A", passed=False),
                "graded": {
                    "pass": False,
                    "given": "A",
                    "correct": "B",
                    "status": "failed",
                    "format_pass": True,
                    "semantic_hint": True,
                },
            },
        ],
    }
    canon = normalize_result(raw)
    assert canon.strict_pass_rate == 0.0
    assert canon.semantic_hint_rate == 1.0


def test_regrade_matches_when_grader_version_same(monkeypatch):
    case_id = _real_ds4_case_id("choice")
    case = next(c for c in ds4_eval.DS4_EVAL_CASES if c["id"] == case_id)
    expected = case["answer"]
    raw = {
        "area": "ds4-eval",
        "rows": [
            {
                "case_id": case_id,
                "source": case["source"],
                "kind": "choice",
                "content": f"Some reasoning... Answer: {expected}",
                "reasoning_content": "",
                "graded": {
                    "pass": True,
                    "given": expected,
                    "correct": expected,
                    "format_pass": True,
                    "semantic_hint": True,
                    "status": "passed",
                },
                "wall_seconds": 1.0,
                "completion_tokens": 10,
            }
        ],
    }
    canon = normalize_result(raw)
    regraded = regrade_result(canon)
    assert regraded.grader_version == f"ds4-eval={ds4_eval.GRADER_VERSION}"
    assert regraded.strict_pass_rate == canon.strict_pass_rate == 1.0
    assert regraded.metrics["regrade_status"] == "ok"


def test_regrade_differs_when_grader_version_bumped(monkeypatch):
    case_id = _real_ds4_case_id("choice")
    case = next(c for c in ds4_eval.DS4_EVAL_CASES if c["id"] == case_id)
    expected = case["answer"]

    raw = {
        "area": "ds4-eval",
        "rows": [
            {
                "case_id": case_id,
                "source": case["source"],
                "kind": "choice",
                "content": f"Answer: {expected}",
                "reasoning_content": "",
                "graded": {
                    "pass": True,
                    "given": expected,
                    "correct": expected,
                    "format_pass": True,
                    "semantic_hint": True,
                    "status": "passed",
                },
                "wall_seconds": 1.0,
                "completion_tokens": 5,
            }
        ],
    }
    canon = normalize_result(raw)
    assert canon.strict_pass_rate == 1.0

    from fizbench import regrade as regrade_mod

    def always_fail(case, row):
        return {
            "pass": False,
            "given": "?",
            "correct": str(case.get("answer")),
            "status": "failed",
            "format_pass": False,
            "semantic_hint": False,
        }

    monkeypatch.setattr(ds4_eval, "GRADER_VERSION", 99)
    new_entry = (ds4_eval, always_fail, regrade_mod._AREAS["ds4-eval"][2])
    monkeypatch.setitem(regrade_mod._AREAS, "ds4-eval", new_entry)

    regraded = regrade_mod.regrade_result(canon)
    assert regraded.strict_pass_rate == 0.0
    assert regraded.grader_version == "ds4-eval=99"
    declared = regraded.metrics["declared_strict_pass_rate"]
    assert declared == 1.0


def test_report_refuses_mixed_grader_versions(tmp_path):
    a = CanonicalResult(
        area="ds4-eval",
        grader_version="ds4-eval=1",
        n=1,
        strict_pass_rate=0.5,
        rows=[],
    )
    b = CanonicalResult(
        area="ds4-eval",
        grader_version="ds4-eval=2",
        n=1,
        strict_pass_rate=0.7,
        rows=[],
    )
    md = _format_markdown(
        [
            (tmp_path / "a/result.json", a, a),
            (tmp_path / "b/result.json", b, b),
        ]
    )
    assert "[grader-version mismatch]" in md
    assert "## grader_version: `ds4-eval=1`" in md
    assert "## grader_version: `ds4-eval=2`" in md


def test_regrade_writes_canonical_json_next_to_source(tmp_path):
    case_id = _real_ds4_case_id("choice")
    case = next(c for c in ds4_eval.DS4_EVAL_CASES if c["id"] == case_id)
    src = tmp_path / "run-A" / "result.json"
    src.parent.mkdir(parents=True)
    src.write_text(
        json.dumps(
            {
                "area": "ds4-eval",
                "rows": [
                    {
                        "case_id": case_id,
                        "source": case["source"],
                        "kind": "choice",
                        "content": f"Answer: {case['answer']}",
                        "graded": {
                            "pass": True,
                            "format_pass": True,
                            "semantic_hint": True,
                        },
                    }
                ],
            }
        )
    )

    from fizbench.regrade import main as regrade_main

    rc = regrade_main([str(tmp_path / "run-A"), "--out", str(tmp_path / "report.md")])
    assert rc == 0
    regraded_path = tmp_path / "run-A" / "regraded.json"
    assert regraded_path.exists()
    payload = json.loads(regraded_path.read_text())
    assert payload["schema_version"] == schema.SCHEMA_VERSION
    assert payload["grader_version"] == f"ds4-eval={ds4_eval.GRADER_VERSION}"
    assert payload["strict_pass_rate"] == pytest.approx(1.0)

    assert (tmp_path / "report.md").exists()
    assert (tmp_path / "report.json").exists()


def test_regrade_skips_props_and_metadata_files(tmp_path):
    src = tmp_path / "run-A" / "result.json"
    src.parent.mkdir(parents=True)
    case_id = _real_ds4_case_id("choice")
    case = next(c for c in ds4_eval.DS4_EVAL_CASES if c["id"] == case_id)
    src.write_text(
        json.dumps(
            {
                "area": "ds4-eval",
                "rows": [
                    {
                        "case_id": case_id,
                        "kind": "choice",
                        "content": f"Answer: {case['answer']}",
                        "graded": {"pass": True, "format_pass": True},
                    }
                ],
            }
        )
    )
    (tmp_path / "run-A" / "props.json").write_text('{"arch": "qwen35"}')
    (tmp_path / "run-A" / "command.sh").write_text("# anything")

    from fizbench.regrade import main as regrade_main

    rc = regrade_main([str(tmp_path / "run-A"), "--out", str(tmp_path / "r.md"), "--no-per-input"])
    assert rc == 0
    md = (tmp_path / "r.md").read_text()
    assert md.count("## grader_version:") == 1
    assert "props" not in md.lower() or "props.json" not in md
