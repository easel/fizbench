"""v0.3 modernization tests: streaming, cache/reasoning telemetry, thinking-style, and CLI entrypoints."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import warnings
from pathlib import Path

import tomllib

import fizbench
from fizbench import report
from fizbench.normalize import normalize_result


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "fizbench.cli", *args],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_pyproject_metadata_stdlib_core_and_scripts():
    pyproject = tomllib.loads(Path("pyproject.toml").read_text())
    proj = pyproject["project"]
    assert proj["name"] == "fizbench"
    assert proj["version"] == "0.3.0"
    assert proj["dependencies"] == []
    assert fizbench.__version__ == "0.3.0"

    scripts = proj["scripts"]
    for name in (
        "fizbench",
        "fizbench-probe",
        "fizbench-report",
        "fizbench-regrade",
        "lucebench",
        "luce-bench",
        "lucebench-probe",
        "luce-bench-probe",
        "lucebench-report",
        "luce-bench-report",
    ):
        assert name in scripts


def test_lucebench_shim_warns_and_forwards():
    sys.modules.pop("lucebench", None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        mod = importlib.import_module("lucebench")
    assert any(issubclass(w.category, DeprecationWarning) for w in caught)
    assert mod.__version__ == fizbench.__version__
    from lucebench.runner import extract_token_details  # type: ignore[import-not-found]

    cached, reason = extract_token_details(
        {
            "prompt_tokens_details": {"cached_tokens": 12},
            "completion_tokens_details": {"reasoning_tokens": 34},
        }
    )
    assert cached == 12
    assert reason == 34


def test_cli_entrypoints_execute():
    bin_dir = Path(sys.executable).parent
    for script, flag in (
        ("fizbench", "--version"),
        ("fizbench-report", "--version"),
        ("fizbench-probe", "--help"),
        ("lucebench", "--version"),
        ("luce-bench", "--version"),
        ("luce-bench-report", "--version"),
        ("luce-bench-probe", "--help"),
    ):
        exe = bin_dir / script
        assert exe.is_file(), f"missing console script {exe}"
        proc = subprocess.run([str(exe), flag], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, f"{script} failed: {proc.stderr}"


def test_cli_non_streaming_default_and_stream_flag_capture_tokens(mock_openai_server, tmp_path):
    url, captured, set_response = mock_openai_server

    def rich_response(body: dict) -> dict:
        return {
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "model": body.get("model") or "mock-model",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "42\nAnswer: 42",
                        "reasoning_content": "step by step",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 25,
                "prompt_tokens_details": {"cached_tokens": 64},
                "completion_tokens_details": {"reasoning_tokens": 12},
            },
        }

    set_response(rich_response)

    # 1. Default invocation: non-streaming
    out_default = tmp_path / "default.json"
    res_default = _run_cli(
        "--area",
        "smoke",
        "--base-url",
        url,
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--json-out",
        str(out_default),
    )
    assert res_default.returncode == 0, res_default.stderr
    assert "[fizbench] v0.3.0" in res_default.stdout
    data_default = json.loads(out_default.read_text())
    assert data_default["stream"] is False
    assert data_default["cached_read_tokens_total"] == 64
    assert data_default["reasoning_tokens_total"] == 12
    assert data_default["rows"][0]["streaming"] is False
    assert data_default["rows"][0]["ttft_seconds"] is None
    assert data_default["rows"][0]["cached_read_tokens"] == 64
    assert data_default["rows"][0]["reasoning_tokens"] == 12

    posts_default = [c for c in captured if c["path"] == "/v1/chat/completions"]
    assert posts_default[-1]["body"]["stream"] is False

    # 2. --stream invocation: SSE TTFT + prefill/decode split + tokens
    out_stream = tmp_path / "stream.json"
    res_stream = _run_cli(
        "--area",
        "smoke",
        "--base-url",
        url,
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--stream",
        "--thinking-style",
        "openai",
        "--think",
        "--reasoning-effort",
        "medium",
        "--json-out",
        str(out_stream),
    )
    assert res_stream.returncode == 0, res_stream.stderr
    data_stream = json.loads(out_stream.read_text())
    assert data_stream["stream"] is True
    assert data_stream["thinking_style"] == "openai"
    assert isinstance(data_stream["ttft_median"], float)
    assert data_stream["cached_read_tokens_total"] == 64
    assert data_stream["reasoning_tokens_total"] == 12
    row_stream = data_stream["rows"][0]
    assert row_stream["streaming"] is True
    assert isinstance(row_stream["ttft_seconds"], float)
    assert isinstance(row_stream["prefill_ms"], float)
    assert isinstance(row_stream["decode_ms"], float)
    assert row_stream["timing_source"] == "stream_ttft"

    posts_stream = [c for c in captured if c["path"] == "/v1/chat/completions"]
    req_body = posts_stream[-1]["body"]
    assert req_body["stream"] is True
    assert req_body["reasoning_effort"] == "medium"
    assert "chat_template_kwargs" not in req_body
    assert "thinking" not in req_body


def test_report_and_normalize_surface_cached_and_reasoning_tokens(tmp_path):
    payload = {
        "fizbench_version": "0.3.0",
        "area": "smoke",
        "rows": [
            {
                "case_id": "c1",
                "content": "ok",
                "graded": {"pass": True},
                "wall_seconds": 0.4,
                "ttft_seconds": 0.05,
                "prompt_tokens": 100,
                "completion_tokens": 30,
                "cached_read_tokens": 75,
                "reasoning_tokens": 10,
            }
        ],
    }
    canon = normalize_result(payload)
    assert canon.fizbench_version == "0.3.0"
    assert canon.rows[0].cached_read_tokens == 75
    assert canon.rows[0].reasoning_tokens == 10

    stats = report._row_stats(canon)
    assert stats["cached_read_tokens_total"] == 75
    assert stats["reasoning_tokens_total"] == 10
    assert stats["ttft_median"] == 0.05

    md = report.fmt_summary_md("demo", {"smoke": stats})
    assert "50ms" in md
    assert "| 75 | 10 |" in md
