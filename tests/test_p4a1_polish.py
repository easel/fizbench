"""Polish slice P4A-1 (item 152): URL normalization e2e, unified think flags,
forge exports wiring, residual fixes R1-R3, and code-exec extraction pins.

Sections
    A. ``--url`` shapes never double up ``/v1/v1`` end-to-end (CLI e2e).
    B. forge honors explicit ``--think`` / thinking style + ``max_cases``.
    C. forge CLI wires ``--max-cases`` / ``--results-csv`` / ``--results-envelope``;
       exports feed ``calibrate.aggregate_results`` under area alias ``tool_use``.
    D. R1: infra-failed rows export ``accepted_at_first_review="na"``.
    E. R2: scope warnings list only the flags a dispatch path actually drops.
    F. R3: ``--json-out`` help describes the summary object, not "a JSON array".
    G. ``_orchestrate._run_forge_area_to_dir`` accepts an explicit ``think``.
    H. Item 2: prose / truncated completions stay ``syntax_error`` — genuine
       model output, not an extraction bug (Phase 4A qwen4-35b-a3b rows).
"""

from __future__ import annotations

import csv
import inspect
import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from fizbench.areas.code_exec import grade_code_exec
from fizbench.areas.forge import run_forge_area
from fizbench.calibrate import aggregate_results, load_rows
from fizbench.cli import (
    _FORGE_IGNORED_FLAGS,
    _PARALLEL_IGNORED_FLAGS,
    _phase2_export,
    _warn_phase2_scope,
)
from fizbench.envelope import SCHEMA_VERSION


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "fizbench.cli", *args],
        capture_output=True,
        text=True,
        timeout=90,
    )


# ---------------------------------------------------------------------------
# A. URL normalization end-to-end (all five operator-pasted shapes)
# ---------------------------------------------------------------------------


def test_cli_url_shapes_do_not_double_v1(mock_openai_server, tmp_path) -> None:
    url, captured, _set_response = mock_openai_server
    out = tmp_path / "run.json"
    # ``url + "/v1/"`` is one of the five shapes; preflight + runner must both
    # normalize before appending their own suffixes.
    proc = _run_cli(
        "--areas",
        "smoke",
        "--url",
        url + "/v1/",
        "--model",
        "mock-model",
        "--questions",
        "2",
        "--timeout",
        "10",
        "--json-out",
        str(out),
    )
    assert proc.returncode in (0, 1), proc.stderr
    paths = [rec["path"] for rec in captured]
    assert paths, "expected chat/completions traffic against the mock server"
    assert all(p == "/v1/chat/completions" for p in paths), paths
    assert all("/v1/v1" not in p for p in paths), paths


# ---------------------------------------------------------------------------
# B. forge think / thinking-style metadata + max_cases (direct runner call)
# ---------------------------------------------------------------------------


def test_forge_runner_records_think_metadata_and_slices_max_cases(
    mock_openai_server,
) -> None:
    url, captured, _set_response = mock_openai_server
    rows, summary = run_forge_area(
        url,
        model="mock-model",
        max_tokens=128,
        timeout_s=10,
        auth_header="",
        transport="auto",
        think=True,
        thinking_style="openai",
        max_cases=2,
    )
    assert len(rows) == 2
    assert summary["n_scenarios"] == 2
    assert summary["think"] is True
    assert summary["thinking_style"] == "openai"
    assert summary["transport"] == "openai"
    for r in rows:
        assert r["think"] is True
        assert r["thinking_style"] == "openai"
        assert r["transport"] == "openai"
    # The resolved style lands on the wire: openai style + think -> high effort.
    chat_posts = [rec for rec in captured if rec["path"] == "/v1/chat/completions"]
    assert chat_posts
    assert all(rec["body"].get("reasoning_effort") == "high" for rec in chat_posts)

    rows_off, summary_off = run_forge_area(
        url,
        model="mock-model",
        max_tokens=128,
        timeout_s=10,
        auth_header="",
        transport="auto",
        think=False,
        thinking_style="openai",
        max_cases=1,
    )
    assert len(rows_off) == 1
    assert summary_off["think"] is False
    assert rows_off[0]["think"] is False
    off_posts = [rec for rec in captured if rec["path"] == "/v1/chat/completions"][
        len(chat_posts) :
    ]
    assert off_posts
    assert all(rec["body"].get("reasoning_effort") == "none" for rec in off_posts)


# ---------------------------------------------------------------------------
# C. forge CLI wiring: --max-cases, --results-csv, --results-envelope
# ---------------------------------------------------------------------------


def test_forge_cli_exports_csv_and_envelope(mock_openai_server, tmp_path) -> None:
    url, _captured, _set_response = mock_openai_server
    native = tmp_path / "forge.json"
    csv_path = tmp_path / "results.csv"
    env_path = tmp_path / "results.envelope.json"
    proc = _run_cli(
        "--area",
        "forge",
        "--url",
        url,
        "--model",
        "mock-model",
        "--timeout",
        "15",
        "--max-cases",
        "2",
        "--think",
        "--thinking-style",
        "openai",
        "--json-out",
        str(native),
        "--results-csv",
        str(csv_path),
        "--results-envelope",
        str(env_path),
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "think=True" in proc.stdout

    data = json.loads(native.read_text())
    assert data["area"] == "forge"
    assert data["think"] is True
    assert data["thinking_style"] == "openai"
    assert data["n_scenarios"] == 2  # --max-cases sliced deterministically
    rows = data["rows"]
    assert len(rows) == 2

    # CSV: canonical 12-field schema with consistent enums. The mock server
    # never issues tool calls, so every scenario row is expected to fail —
    # but the invariant checks below hold for either verdict.
    with csv_path.open(newline="") as fh:
        csv_rows = list(csv.DictReader(fh))
    assert len(csv_rows) == len(rows)
    for row in csv_rows:
        outcome = row["outcome"]
        afry = row["accepted_at_first_review"]
        assert row["job_kind"] == "work"
        assert row["review_rounds"] == "0"
        assert outcome in {"accepted", "rejected", "abandoned", "failed"}
        if outcome == "accepted":
            assert afry == "yes"
        elif outcome == "failed":
            assert afry == "na"  # R1: infra failure never reached review
        else:
            assert outcome == "rejected"
            assert afry == "no"

    # Envelope: CONTRACT-003 §2 records that calibrate can ingest directly.
    envelope = json.loads(env_path.read_text())
    assert envelope["schema_version"] == SCHEMA_VERSION
    records = envelope["records"]
    assert len(records) == len(rows)
    assert {rec["area"] for rec in records} == {"forge"}
    assert all(rec["metadata"]["think"] is True for rec in records)
    assert all(rec["metadata"]["thinking_style"] == "openai" for rec in records)

    groups = aggregate_results(load_rows(str(env_path)))
    keys = set(groups)
    assert ("mock-model", "default", "on", "openai") in keys
    areas = {area for per_area in groups.values() for area in per_area}
    assert areas == {"tool_use"}  # forge aliases onto tool_use in calibration
    total = sum(total for per_area in groups.values() for (_p, total) in per_area.values())
    assert total == len(records)


# ---------------------------------------------------------------------------
# D. R1 — accepted_at_first_review="na" exactly when outcome="failed"
# ---------------------------------------------------------------------------


def test_phase2_export_marks_infra_failures_na(tmp_path) -> None:
    args = SimpleNamespace(
        name=None,
        url="http://host:18440",
        model="mock-model",
        results_csv=tmp_path / "r.csv",
        results_envelope=tmp_path / "r.envelope.json",
        thinking_style="auto",
    )
    rows = [
        {"pass": True, "wall_seconds": 1.0},  # accepted / yes
        {"pass": False, "wall_seconds": 1.0},  # graded wrong / no
        # Infra-ish error -> outcome=failed -> "na" (never reached review).
        {"pass": False, "error": "connection reset by peer", "wall_seconds": 1.0},
        # Context exhaustion -> outcome=failed -> "na".
        {"pass": False, "error": "prompt too long for max_ctx", "wall_seconds": 1.0},
    ]
    _phase2_export(args, area="smoke", rows=rows, think=False)
    with (tmp_path / "r.csv").open(newline="") as fh:
        csv_rows = list(csv.DictReader(fh))
    outcomes = [(r["outcome"], r["accepted_at_first_review"]) for r in csv_rows]
    assert outcomes == [
        ("accepted", "yes"),
        ("rejected", "no"),
        ("failed", "na"),
        ("failed", "na"),
    ]
    envelope = json.loads((tmp_path / "r.envelope.json").read_text())
    assert len(envelope["records"]) == 4


# ---------------------------------------------------------------------------
# E. R2 — scope warnings mention only genuinely-ignored flags
# ---------------------------------------------------------------------------


def _capture_warning(ns: SimpleNamespace, where: str, **kwargs) -> str:
    buf = io.StringIO()
    old = sys.stderr
    sys.stderr = buf
    try:
        _warn_phase2_scope(ns, where, **kwargs)
    finally:
        sys.stderr = old
    return buf.getvalue()


def test_warn_phase2_scope_default_set_is_the_full_flag_list() -> None:
    ns = SimpleNamespace(
        profile="quick",
        max_wall_seconds=5,
        max_cases=2,
        max_total_tokens=9,
        resume="ckpt.jsonl",
        results_csv=Path("a.csv"),
        results_envelope=Path("a.json"),
    )
    msg = _capture_warning(ns, "multi-area sweeps")
    for flag in (
        "--profile",
        "--max-wall-seconds",
        "--max-cases",
        "--max-total-tokens",
        "--resume",
        "--results-csv",
        "--results-envelope",
    ):
        assert flag in msg


def test_warn_phase2_scope_forge_lists_only_budget_and_resume() -> None:
    ns = SimpleNamespace(
        profile="quick",
        max_wall_seconds=5,
        max_cases=2,
        max_total_tokens=9,
        resume="ckpt.jsonl",
        results_csv=Path("a.csv"),
        results_envelope=Path("a.json"),
    )
    msg = _capture_warning(ns, "forge", ignored=_FORGE_IGNORED_FLAGS)
    # Genuinely dropped by the forge path: mid-run budgets + resume only.
    assert "--max-wall-seconds" in msg
    assert "--max-total-tokens" in msg
    assert "--resume" in msg
    # These DO apply to forge (profile flows through case selection; exports
    # and --max-cases are wired) — they must not appear in the warning.
    assert "--profile" not in msg
    assert "--max-cases" not in msg
    assert "--results-csv" not in msg
    assert "--results-envelope" not in msg


def test_warn_phase2_scope_parallel_keeps_profile_and_exports() -> None:
    ns = SimpleNamespace(
        profile="quick",
        max_wall_seconds=5,
        max_cases=2,
        max_total_tokens=9,
        resume="ckpt.jsonl",
        results_csv=Path("a.csv"),
        results_envelope=Path("a.json"),
    )
    msg = _capture_warning(
        ns, "--parallel=2 runs (budget/resume ignored)", ignored=_PARALLEL_IGNORED_FLAGS
    )
    assert "--max-wall-seconds" in msg
    assert "--max-cases" in msg
    assert "--max-total-tokens" in msg
    assert "--resume" in msg
    assert "--profile" not in msg
    assert "--results-csv" not in msg
    assert "--results-envelope" not in msg


def test_warn_phase2_scope_silent_when_no_flags_set() -> None:
    msg = _capture_warning(SimpleNamespace(), "multi-area sweeps")
    assert msg == ""


# ---------------------------------------------------------------------------
# F. R3 — --json-out help describes the summary object
# ---------------------------------------------------------------------------


def test_json_out_help_describes_summary_object() -> None:
    proc = _run_cli("--help")
    assert proc.returncode == 0
    help_text = " ".join(proc.stdout.split())
    assert "JSON array" not in help_text
    assert "top-level summary" in help_text
    assert "'rows'" in help_text or '"rows"' in help_text


# ---------------------------------------------------------------------------
# G. orchestration sweep thread-through
# ---------------------------------------------------------------------------


def test_orchestrate_forge_runner_accepts_explicit_think() -> None:
    from fizbench._orchestrate import _run_forge_area_to_dir

    params = inspect.signature(_run_forge_area_to_dir).parameters
    assert "think" in params
    assert params["think"].default is None


# ---------------------------------------------------------------------------
# H. Item 2 — Phase 4A syntax_error rows are genuine model output
# ---------------------------------------------------------------------------
#
# Diagnosis (qwen4-35b-a3b code-exec, finish_reason=stop, reasoning_tokens=0):
#   - has_close_elements (ct=69), separate_paren_groups (ct=194),
#     intersperse (ct=407): pure prose narration / planning, no code body.
#   - parse_nested_parens: a truncated mid-function fragment starting at
#     column noise ("    in s:") with no recoverable prefix.
# These pins prove the extractor loses nothing here: prose never parses even
# after trailing-line trimming, and leading garbage is never skipped over.

_PROMPT = (
    "from typing import List\n\n"
    "def has_close_elements(numbers: List[float], threshold: float) -> bool:\n"
    '    """ Check if in given list of numbers, are any two numbers closer\n'
    "    to each other than given threshold.\n"
    '    """\n'
)
_TEST_CODE = (
    "def check(candidate):\n"
    "    assert candidate([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], 0.9) == False\n"
    "    assert candidate([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], 0.05) == False\n"
    "    assert candidate([1.0, 2.0, 3.0, 4.0, 5.0, 2.0], 0.9) == True\n"
)

# Verbatim flavor of the actual ct=69 completion from the Phase 4A artifact.
_PROSE_COMPLETION = (
    "OK, I'm working through the logic of this function. I need to check if "
    "any two numbers in a list are closer together than a given threshold "
    "value. The approach is straightforward: compare each pair of elements "
    "and return True if I find any pair with a difference smaller than the "
    "threshold, otherwise"
)

# Truncated continuation flavor of the actual parse_nested_parens completion.
_FRAGMENT_COMPLETION = (
    "    in s:\n"
    "            if c == '(':\n"
    "                depth += 1\n"
    "                max_depth = max(max_depth, depth)\n"
    "        return max_depth"
)


def test_code_exec_prose_completion_stays_syntax_error() -> None:
    res = grade_code_exec(
        _PROMPT,
        _PROSE_COMPLETION,
        test_code=_TEST_CODE,
        entry_point="has_close_elements",
        kind="code-exec",
    )
    assert res["status"] == "syntax_error"
    assert res["given"] == "syntax_error"
    assert res["pass"] is False
    assert res["format_pass"] is False
    assert res["exec_wall_ms"] == 0.0  # never reached execution


def test_code_exec_truncated_fragment_stays_syntax_error() -> None:
    res = grade_code_exec(
        _PROMPT,
        _FRAGMENT_COMPLETION,
        test_code=_TEST_CODE,
        entry_point="has_close_elements",
        kind="code-exec",
    )
    assert res["status"] == "syntax_error"
    assert res["pass"] is False
    assert res["format_pass"] is False


def test_code_exec_real_solution_still_parses_and_passes() -> None:
    """Positive control: extraction works — the failures above are model-side."""
    solution = (
        "def has_close_elements(numbers, threshold):\n"
        "    for i, x in enumerate(numbers):\n"
        "        for y in numbers[i + 1 :]:\n"
        "            if abs(x - y) < threshold:\n"
        "                return True\n"
        "    return False\n"
    )
    res = grade_code_exec(
        _PROMPT,
        solution,
        test_code=_TEST_CODE,
        entry_point="has_close_elements",
        kind="code-exec",
    )
    assert res["status"] == "passed"
    assert res["pass"] is True
    assert res["format_pass"] is True
