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
    I. Item 152 sol S1 / F3 — grading misses on completed HTTP 200 round-trips
       export as rejected/test_or_ci_failure; genuine transport failures stay
       failed/na.
    J. Item 152 sol S1 / F1 — the Anthropic recorder transmits thinking params
       (distinct think=True/False kwargs, budget_tokens, off omits) and
       zero-scenario summaries keep transport/think/thinking_style/wall_seconds.
    K. Item 152 sol S1 / F2+F4 — thinking parity across single-area CLI and
       sweeps (--reasoning-effort reaches the wire everywhere; resolved style
       rides exports); sweep warnings stop claiming --profile is ignored.
"""

from __future__ import annotations

import csv
import inspect
import io
import json
import socket
import subprocess
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from fizbench.areas.code_exec import grade_code_exec
from fizbench.areas.forge import run_forge_area
from fizbench.calibrate import aggregate_results, load_rows
from fizbench.cli import (
    _FORGE_IGNORED_FLAGS,
    _PARALLEL_IGNORED_FLAGS,
    _PHASE2_SCOPE_FLAGS,
    _SWEEP_IGNORED_FLAGS,
    _classify_phase2_failure,
    _phase2_export,
    _resolved_thinking_style,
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
    # answers HTTP 200 with plain prose and never issues tool calls, so every
    # scenario row is a model-side grading miss on a completed round-trip —
    # rejected at review, never an infra failure (item 152 sol S1 / F3).
    with csv_path.open(newline="") as fh:
        csv_rows = list(csv.DictReader(fh))
    assert len(csv_rows) == len(rows)
    for row in csv_rows:
        assert row["job_kind"] == "work"
        assert row["review_rounds"] == "0"
        assert row["outcome"] == "rejected"
        assert row["accepted_at_first_review"] == "no"
        assert row["failure_reason"] == "test_or_ci_failure"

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
    msg = _capture_warning(ns, "agent_recorded", ignored=_PHASE2_SCOPE_FLAGS)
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


def test_warn_phase2_scope_sweep_does_not_claim_profile_ignored() -> None:
    # Item 152 sol S1 / F4: --profile resolves BEFORE dispatch (the sweep
    # consumes questions / longctx_tier), so the sweep warning must not list
    # it as ignored — only budgets, resume checkpoints and the single-file
    # Phase-2B exports genuinely drop on that path.
    ns = SimpleNamespace(
        profile="quick",
        max_wall_seconds=5,
        max_cases=2,
        max_total_tokens=9,
        resume="ckpt.jsonl",
        results_csv=Path("a.csv"),
        results_envelope=Path("a.json"),
    )
    msg = _capture_warning(ns, "multi-area sweeps", ignored=_SWEEP_IGNORED_FLAGS)
    for flag in (
        "--max-wall-seconds",
        "--max-cases",
        "--max-total-tokens",
        "--resume",
        "--results-csv",
        "--results-envelope",
    ):
        assert flag in msg
    assert "--profile" not in msg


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


def test_code_exec_comment_only_candidate_is_syntax_error_not_format_pass() -> None:
    """Item 152 sol S2 / Finding #6: prose-after-comment injection must not
    trim down to a comment-only fragment that parses but carries zero code."""
    prompt = 'def three() -> int:\n    """Return three."""\n'
    test_code = "def check(candidate):\n    assert candidate() == 3\n"
    res = grade_code_exec(
        prompt,
        "    # comment\n    I would return three.",
        test_code=test_code,
        entry_point="three",
        kind="code-exec",
    )
    assert res["status"] == "syntax_error"
    assert res["given"] == "syntax_error"
    assert res["pass"] is False
    assert res["format_pass"] is False
    assert res["exec_wall_ms"] == 0.0  # never reached execution

    # Positive control: a valid ``return 3`` continuation still passes.
    ok = grade_code_exec(
        prompt,
        "    return 3",
        test_code=test_code,
        entry_point="three",
        kind="code-exec",
    )
    assert ok["status"] == "passed"
    assert ok["pass"] is True
    assert ok["format_pass"] is True


# ---------------------------------------------------------------------------
# I. Item 152 sol S1 / F3 — grading misses vs infrastructure failures
# ---------------------------------------------------------------------------


def test_classify_phase2_failure_splits_grading_misses_from_infra() -> None:
    # Model-side grading misses on completed HTTP 200 round-trips -> rejected
    # (the row reached review and review failed it), never infra "failed".
    for err, status in [
        ("MissingExpectedToolCalls: ['get_weather']", 200),
        ("FinalAnswerMissingTicketId: no TICKET- id found", 200),
        ("MaxTurnsExceeded: 6 turns without a final answer", 200),
        ("ToolArgParseError: invalid JSON arguments", 200),
        ("VerificationFailed: expected tool 'ping' never called", 200),
    ]:
        assert _classify_phase2_failure({"error": err, "http_status": status}) == (
            "rejected",
            "test_or_ci_failure",
        ), err

    # Grading-marker strings stay model-side even when no status was recorded.
    assert _classify_phase2_failure(
        {"error": "MaxTurnsExceeded: 6 turns", "http_status": None}
    ) == ("rejected", "test_or_ci_failure")

    # Genuine infrastructure failures stay failed/na with mapped reasons.
    assert _classify_phase2_failure(
        {"error": "TimeoutError: The read operation timed out", "http_status": None}
    ) == ("failed", "other")
    assert _classify_phase2_failure(
        {"error": "ConnectionRefusedError: [Errno 61] Connection refused", "http_status": None}
    ) == ("failed", "other")
    assert _classify_phase2_failure(
        {"error": "ContextBudgetExceeded: prompt too long", "http_status": 200}
    ) == ("failed", "context_out")
    assert _classify_phase2_failure(
        {"error": "BackendError: 502 bad gateway", "http_status": 502}
    ) == ("failed", "no_slot_or_router_error")
    assert _classify_phase2_failure({"error": "rate limit exceeded", "http_status": 429}) == (
        "failed",
        "no_slot_or_router_error",
    )


def test_phase2_export_transport_timeout_failures_stay_failed_na(tmp_path) -> None:
    """Companion export-level pin: transport/timeout rows keep failed + na."""
    args = SimpleNamespace(
        name=None,
        url="http://host:18440",
        model="mock-model",
        results_csv=tmp_path / "r.csv",
        results_envelope=None,
        thinking_style="auto",
    )
    rows = [
        # Never completed an HTTP round-trip -> infra failure; review never saw it.
        {
            "pass": False,
            "error": "TimeoutError: The read operation timed out",
            "wall_seconds": 1.0,
        },
        {
            "pass": False,
            "error": "URLError: <urlopen error connection refused>",
            "wall_seconds": 1.0,
        },
        # Completed 200 but graded wrong -> model-side rejection at review.
        {
            "pass": False,
            "error": "MissingExpectedToolCalls: ['lookup_ticket']",
            "http_status": 200,
            "wall_seconds": 1.0,
        },
    ]
    _phase2_export(args, area="forge", rows=rows, think=False)
    with (tmp_path / "r.csv").open(newline="") as fh:
        csv_rows = list(csv.DictReader(fh))
    assert [
        (r["outcome"], r["accepted_at_first_review"], r["failure_reason"]) for r in csv_rows
    ] == [
        ("failed", "na", "other"),
        ("failed", "na", "other"),
        ("rejected", "no", "test_or_ci_failure"),
    ]


def test_resolved_thinking_style_helper_prefers_row_carried_value() -> None:
    # Item 152 sol S1 / F2: exports record the resolved wire style every row
    # actually carried, not the raw --thinking-style request (often "auto").
    assert (
        _resolved_thinking_style([{"thinking_style": "qwen"}, {"thinking_style": "openai"}], "auto")
        == "mixed"
    )
    assert _resolved_thinking_style([], "auto") == "auto"
    assert _resolved_thinking_style([{"thinking_style": ""}, {}], "openai") == "openai"
    assert (
        _resolved_thinking_style(
            [{"thinking_style": "openai"}, {"thinking_style": "openai"}], "auto"
        )
        == "openai"
    )


def test_phase2_export_metadata_records_resolved_style(tmp_path) -> None:
    args = SimpleNamespace(
        name=None,
        url="http://host:18440",
        model="mock-model",
        results_csv=None,
        results_envelope=tmp_path / "r.envelope.json",
        thinking_style="auto",
    )
    rows = [{"pass": True, "wall_seconds": 1.0, "thinking_style": "qwen"}]
    _phase2_export(args, area="smoke", rows=rows, think=True)
    envelope = json.loads((tmp_path / "r.envelope.json").read_text())
    assert envelope["records"][0]["metadata"]["thinking_style"] == "qwen"


# ---------------------------------------------------------------------------
# J. Item 152 sol S1 / F1 — Anthropic recorder transmits thinking params
# ---------------------------------------------------------------------------


def test_forge_anthropic_recorder_sends_thinking_params(monkeypatch) -> None:
    """SDK-double pin: think=True/False produce distinct ``thinking`` kwargs,
    budget_tokens rides when set, ``off`` omits the parameter entirely, and a
    zero-scenario filter still emits transport/think/thinking_style/wall_seconds.
    """
    captured: list[dict] = []

    class FakeAPIError(Exception):
        def __init__(self, message: str, response=None, body=None) -> None:
            super().__init__(message)
            self.status_code = getattr(response, "status_code", 0) if response else 0

    class FakeResponse:
        def __init__(self) -> None:
            self.usage = types.SimpleNamespace(
                input_tokens=3,
                output_tokens=2,
                cache_read_input_tokens=0,
                reasoning_tokens=0,
            )
            self.content = [types.SimpleNamespace(type="text", text="ok")]
            self.stop_reason = "end_turn"

    async def fake_create(**kwargs):
        captured.append(kwargs)
        return FakeResponse()

    class FakeAnthropicClient:
        def __init__(self, api_key, base_url, model, max_tokens, timeout):
            self.max_tokens = max_tokens
            self._client = types.SimpleNamespace(messages=types.SimpleNamespace(create=fake_create))

        def _build_kwargs(self, messages, tools, passthrough, inbound_anthropic_body):
            return {"model": "claude-test", "messages": messages, "max_tokens": self.max_tokens}

    class FakeTextResponse:
        def __init__(self, content: str, thinking_blocks=None) -> None:
            self.content = content
            self.thinking_blocks = thinking_blocks

    class FakeToolCall:
        def __init__(self, **fields: object) -> None:
            for key, val in fields.items():
                setattr(self, key, val)

    class FakeBackendError(Exception):
        pass

    class FakeRunResult:
        error_type = None

    class FakeEvalConfig:
        pass

    class FakeScenario:
        def __init__(self, name: str) -> None:
            self.name = name
            self.tags = ["t"]

    async def fake_run_scenario(client, sc, cfg):
        await client.send([{"role": "user", "content": sc.name}])
        return FakeRunResult()

    fake_anthropic = types.ModuleType("anthropic")
    fake_anthropic.APIError = FakeAPIError  # type: ignore[attr-defined]
    fake_forge_clients = types.ModuleType("forge_eval._forge.clients.anthropic")
    fake_forge_clients.AnthropicClient = FakeAnthropicClient  # type: ignore[attr-defined]
    fake_forge_workflow = types.ModuleType("forge_eval._forge.core.workflow")
    fake_forge_workflow.TextResponse = FakeTextResponse  # type: ignore[attr-defined]
    fake_forge_workflow.ToolCall = FakeToolCall  # type: ignore[attr-defined]
    fake_forge_errors = types.ModuleType("forge_eval._forge.errors")
    fake_forge_errors.BackendError = FakeBackendError  # type: ignore[attr-defined]
    fake_eval_runner = types.ModuleType("forge_eval.eval_runner")
    fake_eval_runner.ALL_SCENARIOS = [FakeScenario("sc_one")]  # type: ignore[attr-defined]
    fake_eval_runner.EvalConfig = FakeEvalConfig  # type: ignore[attr-defined]
    fake_eval_runner.RunResult = FakeRunResult  # type: ignore[attr-defined]
    fake_eval_runner.run_scenario = fake_run_scenario  # type: ignore[attr-defined]

    for mod_name, mod_obj in (
        ("anthropic", fake_anthropic),
        ("forge_eval", types.ModuleType("forge_eval")),
        ("forge_eval._forge", types.ModuleType("forge_eval._forge")),
        ("forge_eval._forge.clients", types.ModuleType("forge_eval._forge.clients")),
        ("forge_eval._forge.clients.anthropic", fake_forge_clients),
        ("forge_eval._forge.core", types.ModuleType("forge_eval._forge.core")),
        ("forge_eval._forge.core.workflow", fake_forge_workflow),
        ("forge_eval._forge.errors", fake_forge_errors),
        ("forge_eval.eval_runner", fake_eval_runner),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod_obj)

    common = dict(
        url="https://api.anthropic.com",
        model="claude-test",
        max_tokens=4096,
        timeout_s=10,
        auth_header="",
        transport="anthropic",
    )

    # think=True -> enabled block with valid default budget; think=False -> disabled.
    captured.clear()
    _rows_on, summary_on = run_forge_area(**common, think=True, max_cases=1)
    assert summary_on["n_pass"] == 1
    assert summary_on["thinking_style"] == "anthropic"
    assert _rows_on[0]["thinking_style"] == "anthropic"
    budget = captured[-1]["thinking"]["budget_tokens"]
    assert 1024 <= budget < 4096
    assert captured[-1]["thinking"]["type"] == "enabled"

    captured.clear()
    run_forge_area(**common, think=False, max_cases=1)
    assert captured[-1]["thinking"] == {"type": "disabled"}

    # --thinking-budget-tokens rides inside the enabled block when valid.
    captured.clear()
    run_forge_area(**common, think=True, thinking_budget_tokens=2048, max_cases=1)
    assert captured[-1]["thinking"] == {"type": "enabled", "budget_tokens": 2048}

    # Resolved "off" omits every thinking parameter.
    captured.clear()
    run_forge_area(**common, think=True, thinking_style="off", max_cases=1)
    assert captured
    assert all("thinking" not in kw for kw in captured)

    # Zero-scenario filter still emits the full summary contract.
    _rows_empty, empty_summary = run_forge_area(
        **common, think=True, names=["no-such-scenario"], max_cases=1
    )
    assert empty_summary["n_scenarios"] == 0
    assert empty_summary["transport"] == "anthropic"
    assert empty_summary["think"] is True
    assert empty_summary["thinking_style"] == "anthropic"
    assert empty_summary["wall_seconds"] == 0.0


# ---------------------------------------------------------------------------
# K. Item 152 sol S1 / F2 — thinking parity across CLI paths (e2e)
# ---------------------------------------------------------------------------


def test_cli_single_area_forge_threads_reasoning_effort(mock_openai_server) -> None:
    url, captured, _set_response = mock_openai_server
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
        "1",
        "--think",
        "--thinking-style",
        "openai",
        "--reasoning-effort",
        "medium",
    )
    assert proc.returncode in (0, 1), proc.stderr
    posts = [rec for rec in captured if rec["path"] == "/v1/chat/completions"]
    assert posts
    # Pre-fix the forge stdlib path dropped --reasoning-effort and always sent
    # the apply_thinking_style default ("high"); now it must ride the wire.
    assert all(rec["body"].get("reasoning_effort") == "medium" for rec in posts)


def test_cli_sweep_forge_entry_threads_reasoning_effort(mock_openai_server, tmp_path) -> None:
    url, captured, _set_response = mock_openai_server
    out_dir = tmp_path / "sweep"
    proc = _run_cli(
        "--areas",
        "smoke,forge",
        "--url",
        url,
        "--model",
        "mock-model",
        "--timeout",
        "15",
        "--questions",
        "2",
        "--think",
        "--thinking-style",
        "openai",
        "--reasoning-effort",
        "medium",
        "--out-dir",
        str(out_dir),
    )
    assert proc.returncode in (0, 1), proc.stderr
    assert "=== area=forge" in proc.stdout
    assert list(out_dir.rglob("forge.json")), "sweep must write the forge native JSON"
    posts = [rec for rec in captured if rec["path"] == "/v1/chat/completions"]
    assert posts
    # Both areas' wire traffic carries the explicit effort: the sweep entry
    # threads it into run_forge_area exactly like single-area dispatch.
    assert all(rec["body"].get("reasoning_effort") == "medium" for rec in posts)


# ---------------------------------------------------------------------------
# L. Item 152 sol R2 — Anthropic budget validation + wire style + multiturn
# ---------------------------------------------------------------------------


def test_resolve_anthropic_thinking_budget_validation() -> None:
    from fizbench._thinking import resolve_anthropic_thinking_budget

    default = resolve_anthropic_thinking_budget(4096, None, think=True)
    assert 1024 <= default < 4096

    with pytest.raises(ValueError, match="max_tokens > 1024"):
        resolve_anthropic_thinking_budget(1024, None, think=True)

    with pytest.raises(ValueError, match="budget_tokens >= 1024"):
        resolve_anthropic_thinking_budget(4096, 512, think=True)

    with pytest.raises(ValueError, match="budget_tokens < max_tokens"):
        resolve_anthropic_thinking_budget(4096, 4096, think=True)


def test_forge_anthropic_native_wire_style_not_qwen_label(monkeypatch) -> None:
    captured: list[dict] = []

    class FakeResponse:
        def __init__(self) -> None:
            self.usage = types.SimpleNamespace(input_tokens=1, output_tokens=1)
            self.content = [types.SimpleNamespace(type="text", text="ok")]
            self.stop_reason = "end_turn"

    async def fake_create(**kwargs):
        captured.append(kwargs)
        return FakeResponse()

    class FakeAnthropicClient:
        def __init__(self, api_key, base_url, model, max_tokens, timeout):
            self.max_tokens = max_tokens
            self._client = types.SimpleNamespace(messages=types.SimpleNamespace(create=fake_create))

        def _build_kwargs(self, messages, tools, passthrough, inbound_anthropic_body):
            return {"model": "claude-test", "messages": messages, "max_tokens": self.max_tokens}

    _install_forge_anthropic_doubles(monkeypatch, FakeAnthropicClient)

    common = dict(
        url="https://api.anthropic.com",
        model="claude-test",
        max_tokens=4096,
        timeout_s=10,
        auth_header="",
        transport="anthropic",
        think=True,
        max_cases=1,
    )
    for style in ("qwen", "auto", "openai"):
        rows, summary = run_forge_area(**common, thinking_style=style)
        assert summary["thinking_style"] == "anthropic"
        assert rows[0]["thinking_style"] == "anthropic"


_FORGE_EVAL_ROOT = Path(__file__).resolve().parents[1] / "src/fizbench/fixtures/forge_eval"
if str(_FORGE_EVAL_ROOT) not in sys.path:
    sys.path.insert(0, str(_FORGE_EVAL_ROOT))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _start_error_chat_server(*, status: int, body: str) -> tuple[str, HTTPServer, threading.Thread]:
    port = _free_port()
    body_bytes = body.encode()

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body_bytes)))
            self.end_headers()
            self.wfile.write(body_bytes)

    server = HTTPServer(("127.0.0.1", port), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return f"http://127.0.0.1:{port}", server, thread


def _assistant_tool_blocks(converted: list[dict], index: int) -> list[dict]:
    """Return content blocks for the ``index``-th assistant tool-turn message."""
    seen = 0
    for msg in converted:
        if msg.get("role") != "assistant":
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        if any(isinstance(b, dict) and b.get("type") == "tool_use" for b in content):
            if seen == index:
                return content
            seen += 1
    raise AssertionError(f"assistant tool-turn index {index} not found")


def _thinking_block_types(blocks: list[dict]) -> list[str]:
    return [b["type"] for b in blocks if isinstance(b, dict) and "type" in b]


def _install_vendored_converter_deps(monkeypatch) -> None:
    """Stub optional forge_eval imports so the vendored Anthropic converter loads offline."""
    if "pydantic" not in sys.modules:
        pydantic_mod = types.ModuleType("pydantic")

        class _BaseModel:
            model_config: dict = {}

            def __init__(self, **data: object) -> None:
                self.__dict__.update(data)

            @classmethod
            def model_validate(cls, data):  # noqa: ANN001
                return cls(**data) if isinstance(data, dict) else data

        def _field(default=None, **kwargs):  # noqa: ANN001
            return default

        def _create_model(name: str, **field_defs):  # noqa: ANN001
            return type(name, (_BaseModel,), {})

        pydantic_mod.BaseModel = _BaseModel
        pydantic_mod.Field = _field
        pydantic_mod.ConfigDict = dict
        pydantic_mod.create_model = _create_model
        monkeypatch.setitem(sys.modules, "pydantic", pydantic_mod)

    if "anthropic" not in sys.modules:
        anthropic_mod = types.ModuleType("anthropic")

        class _APIError(Exception):
            pass

        anthropic_mod.APIError = _APIError
        anthropic_mod.AsyncAnthropic = type(
            "AsyncAnthropic",
            (),
            {"__init__": lambda self, **kwargs: None},
        )
        monkeypatch.setitem(sys.modules, "anthropic", anthropic_mod)


def _vendored_anthropic_convert_messages(messages: list[dict]):
    """Delegate to the vendored Anthropic client's message converter."""
    from _forge.clients.anthropic import AnthropicClient  # type: ignore[import-not-found]

    return AnthropicClient._convert_messages(messages)


def test_forge_anthropic_thinking_block_helpers_extract_signed_blocks() -> None:
    from fizbench.areas.forge import _anthropic_blocks_from_response

    class FakeThinkingBlock:
        def __init__(self, btype: str) -> None:
            self.type = btype
            self.thinking = "signed reasoning"
            self.signature = "sig_abc"
            self.data = "opaque"

    class FakeResponse:
        content = [
            FakeThinkingBlock("thinking"),
            FakeThinkingBlock("redacted_thinking"),
            types.SimpleNamespace(type="tool_use", id="toolu_x", name="ping", input={}),
        ]

    extracted = _anthropic_blocks_from_response(FakeResponse())
    assert extracted[0]["signature"] == "sig_abc"
    assert extracted[1]["type"] == "redacted_thinking"


@pytest.mark.parametrize(
    ("scenario", "blocks_by_turn", "messages", "compact_turn1"),
    [
        (
            "tool_then_tool",
            {
                ("toolu_2",): [
                    {"type": "thinking", "thinking": "turn2", "signature": "sig_b"},
                    {"type": "redacted_thinking", "data": "opaque_b"},
                ]
            },
            [
                {"role": "user", "content": "start"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "toolu_1",
                            "type": "function",
                            "function": {"name": "ping", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_1", "content": "pong"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "toolu_2",
                            "type": "function",
                            "function": {"name": "ping", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_2", "content": "pong"},
                {"role": "user", "content": "next"},
            ],
            False,
        ),
        (
            "text_then_tool",
            {
                ("toolu_2",): [
                    {"type": "thinking", "thinking": "blocks_b", "signature": "sig_b"},
                ]
            },
            [
                {"role": "user", "content": "start"},
                {"role": "assistant", "content": "text-only with thinking A"},
                {"role": "user", "content": "continue"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "toolu_2",
                            "type": "function",
                            "function": {"name": "ping", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_2", "content": "pong"},
                {"role": "user", "content": "next"},
            ],
            False,
        ),
        (
            "compaction_drops_turn1",
            {
                ("toolu_2",): [
                    {"type": "thinking", "thinking": "blocks_b", "signature": "sig_b"},
                ]
            },
            [
                {"role": "user", "content": "start"},
                {"role": "assistant", "content": "compacted away"},
                {"role": "user", "content": "continue"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "toolu_2",
                            "type": "function",
                            "function": {"name": "ping", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_2", "content": "pong"},
                {"role": "user", "content": "next"},
            ],
            True,
        ),
    ],
)
def test_forge_anthropic_three_turn_thinking_replay_by_tool_identity(
    monkeypatch,
    scenario: str,
    blocks_by_turn: dict[tuple[str, ...], list[dict[str, Any]]],
    messages: list[dict[str, Any]],
    compact_turn1: bool,
) -> None:
    """Signed thinking blocks replay only on the matching native tool_use turn."""
    from fizbench.areas.forge import _inject_anthropic_thinking_blocks

    _install_vendored_converter_deps(monkeypatch)
    replay_messages = messages
    if compact_turn1:
        replay_messages = messages[2:]

    patched = _inject_anthropic_thinking_blocks(replay_messages, blocks_by_turn)
    _, converted = _vendored_anthropic_convert_messages(patched)

    expected_b = blocks_by_turn[("toolu_2",)]
    if scenario == "tool_then_tool":
        turn1 = _assistant_tool_blocks(converted, 0)
        turn2 = _assistant_tool_blocks(converted, 1)
        assert "thinking" not in _thinking_block_types(turn1)
        assert turn2[: len(expected_b)] == expected_b
    else:
        only_tool_turn = _assistant_tool_blocks(converted, 0)
        assert only_tool_turn[: len(expected_b)] == expected_b
        assert "thinking" in _thinking_block_types(only_tool_turn)


def test_forge_anthropic_recording_client_three_send_replay(monkeypatch) -> None:
    """Recording client + vendored converter replay blocks on the correct tool turn."""
    from fizbench.areas.forge import (
        _anthropic_blocks_from_response,
        _inject_anthropic_thinking_blocks,
        _tool_use_ids_from_native_response,
    )

    _install_vendored_converter_deps(monkeypatch)
    from _forge.clients.anthropic import AnthropicClient  # type: ignore[import-not-found]

    blocks_by_turn: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    captured_turn3: list[dict[str, Any]] = []

    class Block:
        def __init__(self, **fields: object) -> None:
            for k, v in fields.items():
                setattr(self, k, v)

    async def fake_create(**kwargs):
        captured_turn3.append(kwargs)
        if len(captured_turn3) == 1:
            return types.SimpleNamespace(
                usage=types.SimpleNamespace(input_tokens=1, output_tokens=1),
                content=[Block(type="tool_use", id="toolu_1", name="ping", input={})],
                stop_reason="tool_use",
            )
        if len(captured_turn3) == 2:
            return types.SimpleNamespace(
                usage=types.SimpleNamespace(input_tokens=1, output_tokens=1),
                content=[
                    Block(type="thinking", thinking="turn2", signature="sig_b"),
                    Block(type="redacted_thinking", data="opaque_b"),
                    Block(type="tool_use", id="toolu_2", name="ping", input={}),
                ],
                stop_reason="tool_use",
            )
        return types.SimpleNamespace(
            usage=types.SimpleNamespace(input_tokens=1, output_tokens=1),
            content=[Block(type="text", text="done")],
            stop_reason="end_turn",
        )

    class ProbeClient(AnthropicClient):
        def __init__(self) -> None:
            self.model = "claude-test"
            self.max_tokens = 4096
            self._client = types.SimpleNamespace(messages=types.SimpleNamespace(create=fake_create))

        async def send(self, messages, tools=None, **kwargs):
            patched = _inject_anthropic_thinking_blocks(messages, blocks_by_turn)
            api_kwargs = self._build_kwargs(patched, tools)
            response = await self._client.messages.create(**api_kwargs)
            key = _tool_use_ids_from_native_response(response)
            if key is not None:
                blocks = _anthropic_blocks_from_response(response)
                if blocks:
                    blocks_by_turn[key] = blocks
            return response

    async def _run() -> None:
        client = ProbeClient()
        await client.send([{"role": "user", "content": "t1"}])
        await client.send(
            [
                {"role": "user", "content": "t1"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "toolu_1",
                            "type": "function",
                            "function": {"name": "ping", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_1", "content": "pong"},
                {"role": "user", "content": "t2"},
            ]
        )
        await client.send(
            [
                {"role": "user", "content": "t1"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "toolu_1",
                            "type": "function",
                            "function": {"name": "ping", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_1", "content": "pong"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "toolu_2",
                            "type": "function",
                            "function": {"name": "ping", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_2", "content": "pong"},
                {"role": "user", "content": "t3"},
            ]
        )

    import asyncio

    asyncio.run(_run())
    assert len(captured_turn3) == 3
    _, converted = _vendored_anthropic_convert_messages(captured_turn3[-1]["messages"])
    turn1 = _assistant_tool_blocks(converted, 0)
    turn2 = _assistant_tool_blocks(converted, 1)
    assert "thinking" not in _thinking_block_types(turn1)
    assert turn2[0]["signature"] == "sig_b"


def _install_forge_anthropic_doubles(monkeypatch, fake_client_cls) -> None:
    class FakeAPIError(Exception):
        pass

    class FakeTextResponse:
        def __init__(self, content: str, thinking_blocks=None) -> None:
            self.content = content
            self.thinking_blocks = thinking_blocks

    class FakeToolCall:
        def __init__(self, **fields: object) -> None:
            for key, val in fields.items():
                setattr(self, key, val)

    class FakeBackendError(Exception):
        pass

    class FakeRunResult:
        error_type = None

    class FakeEvalConfig:
        pass

    class FakeScenario:
        def __init__(self, name: str) -> None:
            self.name = name
            self.tags = ["t"]

    async def fake_run_scenario(client, sc, cfg):
        await client.send([{"role": "user", "content": sc.name}])
        return FakeRunResult()

    fake_anthropic = types.ModuleType("anthropic")
    fake_anthropic.APIError = FakeAPIError  # type: ignore[attr-defined]
    fake_forge_clients = types.ModuleType("forge_eval._forge.clients.anthropic")
    fake_forge_clients.AnthropicClient = fake_client_cls  # type: ignore[attr-defined]
    fake_forge_workflow = types.ModuleType("forge_eval._forge.core.workflow")
    fake_forge_workflow.TextResponse = FakeTextResponse  # type: ignore[attr-defined]
    fake_forge_workflow.ToolCall = FakeToolCall  # type: ignore[attr-defined]
    fake_forge_errors = types.ModuleType("forge_eval._forge.errors")
    fake_forge_errors.BackendError = FakeBackendError  # type: ignore[attr-defined]
    fake_eval_runner = types.ModuleType("forge_eval.eval_runner")
    fake_eval_runner.ALL_SCENARIOS = [FakeScenario("sc_one")]  # type: ignore[attr-defined]
    fake_eval_runner.EvalConfig = FakeEvalConfig  # type: ignore[attr-defined]
    fake_eval_runner.RunResult = FakeRunResult  # type: ignore[attr-defined]
    fake_eval_runner.run_scenario = fake_run_scenario  # type: ignore[attr-defined]

    for mod_name, mod_obj in (
        ("anthropic", fake_anthropic),
        ("forge_eval", types.ModuleType("forge_eval")),
        ("forge_eval._forge", types.ModuleType("forge_eval._forge")),
        ("forge_eval._forge.clients", types.ModuleType("forge_eval._forge.clients")),
        ("forge_eval._forge.clients.anthropic", fake_forge_clients),
        ("forge_eval._forge.core", types.ModuleType("forge_eval._forge.core")),
        ("forge_eval._forge.core.workflow", fake_forge_workflow),
        ("forge_eval._forge.errors", fake_forge_errors),
        ("forge_eval.eval_runner", fake_eval_runner),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod_obj)


# ---------------------------------------------------------------------------
# M. Item 152 sol R2 — failure_origin infra vs grading reproducers
# ---------------------------------------------------------------------------


def test_classify_phase2_failure_quota_tool_name_is_grading_not_infra() -> None:
    err = "ToolArgParseError: tool 'quota' arguments must decode to an object"
    row = {"error": err, "http_status": 200, "failure_origin": "grading"}
    assert _classify_phase2_failure(row) == ("rejected", "test_or_ci_failure")


def test_classify_phase2_failure_streaming_timeout_with_http_200_is_infra() -> None:
    row = {
        "error": "TimeoutError: timed out",
        "http_status": 200,
        "failure_origin": "infra",
    }
    assert _classify_phase2_failure(row) == ("failed", "other")


def test_classify_phase2_failure_http_401_stays_infra_even_with_grading_markers() -> None:
    row = {
        "error": "HTTP 401: MissingExpectedToolCalls in body",
        "http_status": 401,
    }
    assert _classify_phase2_failure(row) == ("failed", "other")


def test_forge_producer_http_401_with_grading_body_exports_failed_other(tmp_path) -> None:
    body = json.dumps({"error": "ToolArgParseError: tool arguments must decode to an object"})
    url, server, thread = _start_error_chat_server(status=401, body=body)
    try:
        rows, _ = run_forge_area(
            url=url,
            model="mock-model",
            max_tokens=256,
            timeout_s=5,
            auth_header="",
            transport="openai",
            max_cases=1,
        )
        assert rows
        assert rows[0]["http_status"] == 401
        assert rows[0].get("failure_origin") == "infra"
        args = SimpleNamespace(
            name=None,
            url=url,
            model="mock-model",
            results_csv=tmp_path / "forge.csv",
            results_envelope=None,
            thinking_style="auto",
        )
        _phase2_export(args, area="forge", rows=rows, think=False)
        with (tmp_path / "forge.csv").open(newline="") as fh:
            exported = next(csv.DictReader(fh))
        assert exported["outcome"] == "failed"
        assert exported["accepted_at_first_review"] == "na"
        assert exported["failure_reason"] == "other"
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_run_case_producer_http_401_with_grading_text_exports_failed_other(tmp_path) -> None:
    from fizbench.runner import run_case

    body = json.dumps({"error": "MissingExpectedToolCalls: ['lookup_ticket']"})
    url, server, thread = _start_error_chat_server(status=401, body=body)
    try:
        row = run_case(
            url,
            {"id": "case-1", "source": "test", "kind": "smoke", "prompt": "hi"},
            model="mock-model",
            timeout_s=5,
        )
        assert row.get("http_status") == 401
        assert row.get("failure_origin") == "infra"
        args = SimpleNamespace(
            name=None,
            url=url,
            model="mock-model",
            results_csv=tmp_path / "std.csv",
            results_envelope=None,
            thinking_style="auto",
        )
        failed = dict(row)
        failed["pass"] = False
        failed["error"] = row.get("error")
        _phase2_export(args, area="smoke", rows=[failed], think=False)
        with (tmp_path / "std.csv").open(newline="") as fh:
            exported = next(csv.DictReader(fh))
        assert exported["outcome"] == "failed"
        assert exported["accepted_at_first_review"] == "na"
        assert exported["failure_reason"] == "other"
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_run_case_producer_http_503_exports_failed_no_slot(tmp_path) -> None:
    from fizbench.runner import run_case

    url, server, thread = _start_error_chat_server(
        status=503, body=json.dumps({"error": "service unavailable"})
    )
    try:
        row = run_case(
            url,
            {"id": "case-1", "source": "test", "kind": "smoke", "prompt": "hi"},
            model="mock-model",
            timeout_s=5,
        )
        assert row.get("http_status") == 503
        args = SimpleNamespace(
            name=None,
            url=url,
            model="mock-model",
            results_csv=tmp_path / "std503.csv",
            results_envelope=None,
            thinking_style="auto",
        )
        failed = dict(row)
        failed["pass"] = False
        _phase2_export(args, area="smoke", rows=[failed], think=False)
        with (tmp_path / "std503.csv").open(newline="") as fh:
            exported = next(csv.DictReader(fh))
        assert exported["outcome"] == "failed"
        assert exported["accepted_at_first_review"] == "na"
        assert exported["failure_reason"] == "no_slot_or_router_error"
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_forge_producer_http_503_context_body_stays_no_slot(tmp_path) -> None:
    body = json.dumps({"error": "context length exceeded"})
    url, server, thread = _start_error_chat_server(status=503, body=body)
    try:
        rows, _ = run_forge_area(
            url=url,
            model="mock-model",
            max_tokens=256,
            timeout_s=5,
            auth_header="",
            transport="openai",
            max_cases=1,
        )
        assert rows[0]["http_status"] == 503
        assert _classify_phase2_failure(rows[0]) == ("failed", "no_slot_or_router_error")
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_phase2_export_preserves_per_row_think_on_envelope(tmp_path) -> None:
    args = SimpleNamespace(
        name=None,
        url="http://host:18440",
        model="mock-model",
        results_csv=None,
        results_envelope=tmp_path / "think.envelope.json",
        thinking_style="openai",
    )
    rows = [
        {"pass": True, "wall_seconds": 1.0, "think": False},
        {"pass": True, "wall_seconds": 1.0, "think": True},
    ]
    _phase2_export(args, area="smoke", rows=rows, think=False)
    records = json.loads((tmp_path / "think.envelope.json").read_text())["records"]
    assert records[0]["metadata"]["think"] is False
    assert records[1]["metadata"]["think"] is True


def test_classify_infra_failure_http_503_with_context_body_is_no_slot() -> None:
    from fizbench.cli import _classify_infra_failure

    row = {"error": "HTTP 503: context length exceeded", "http_status": 503}
    assert _classify_infra_failure(row) == ("failed", "no_slot_or_router_error")


def test_phase2_export_streaming_timeout_exports_failed_na(tmp_path) -> None:
    args = SimpleNamespace(
        name=None,
        url="http://host:18440",
        model="mock-model",
        results_csv=tmp_path / "r.csv",
        results_envelope=None,
        thinking_style="auto",
    )
    rows = [
        {
            "pass": False,
            "error": "TimeoutError: timed out",
            "http_status": 200,
            "wall_seconds": 2.0,
            "failure_origin": "infra",
        }
    ]
    _phase2_export(args, area="code-exec", rows=rows, think=True)
    with (tmp_path / "r.csv").open(newline="") as fh:
        row = next(csv.DictReader(fh))
    assert row["outcome"] == "failed"
    assert row["accepted_at_first_review"] == "na"
    assert row["failure_reason"] == "other"


# ---------------------------------------------------------------------------
# N. Item 152 sol R4 — workflow thinking replay, HTTP/stream, checkpoint
# ---------------------------------------------------------------------------

_FINDINGS_OK = "Revenue grew 23% YoY. Top product: Widget Pro. Weakest region: APAC."
_THINKING_A = [
    {"type": "thinking", "thinking": "text-only-a", "signature": "sig_a"},
    {"type": "redacted_thinking", "data": "opaque_a"},
]
_THINKING_B = [
    {"type": "thinking", "thinking": "tool-turn-b", "signature": "sig_b"},
    {"type": "redacted_thinking", "data": "opaque_b"},
]
_THINKING_RECOVERY = [
    {"type": "thinking", "thinking": "rejected-recovery", "signature": "sig_r"},
    {"type": "redacted_thinking", "data": "opaque_r"},
]


def _anthropic_ns_blocks(specs: list[dict[str, Any]]) -> list[types.SimpleNamespace]:
    return [types.SimpleNamespace(**block) for block in specs]


def _anthropic_tool_response(
    tool_id: str,
    name: str,
    tool_input: dict[str, Any],
    *,
    thinking: list[dict[str, Any]] | None = None,
) -> types.SimpleNamespace:
    content = _anthropic_ns_blocks(thinking or [])
    content.append(types.SimpleNamespace(type="tool_use", id=tool_id, name=name, input=tool_input))
    return types.SimpleNamespace(
        usage=types.SimpleNamespace(input_tokens=8, output_tokens=4),
        content=content,
        stop_reason="tool_use",
    )


def _anthropic_text_response(
    text: str,
    *,
    thinking: list[dict[str, Any]] | None = None,
) -> types.SimpleNamespace:
    content = _anthropic_ns_blocks(thinking or [])
    content.append(types.SimpleNamespace(type="text", text=text))
    return types.SimpleNamespace(
        usage=types.SimpleNamespace(input_tokens=5, output_tokens=2),
        content=content,
        stop_reason="end_turn",
    )


def _install_capture_anthropic_sdk(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    holder: dict[str, Any] = {"captured": [], "responses": [], "calls": 0}

    async def fake_create(**kwargs: Any) -> types.SimpleNamespace:
        holder["captured"].append(kwargs.get("messages", []))
        responses: list = holder["responses"]
        idx = holder["calls"]
        holder["calls"] = idx + 1
        if idx < len(responses):
            return responses[idx]()
        return _anthropic_text_response("done")

    class _Messages:
        @staticmethod
        async def create(**kwargs: Any) -> types.SimpleNamespace:
            return await fake_create(**kwargs)

    class _AsyncAnthropic:
        def __init__(self, **kwargs: Any) -> None:
            self.messages = _Messages()

    fake_mod = types.ModuleType("anthropic")

    class _APIError(Exception):
        status_code = 0

    fake_mod.APIError = _APIError  # type: ignore[attr-defined]
    fake_mod.AsyncAnthropic = _AsyncAnthropic  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "anthropic", fake_mod)
    try:
        import forge_eval._forge.clients.anthropic as _forge_anthropic  # type: ignore[import-not-found]

        monkeypatch.setattr(_forge_anthropic, "anthropic", fake_mod)
    except ImportError:
        pass
    return holder


def _assert_recovery_turn_replays_signed_thinking(
    messages: list[dict[str, Any]],
    tool_id: str,
    expected_thinking: list[dict[str, Any]],
) -> None:
    """Rejected assistant tool turn must replay provider ID and exact thinking blocks."""
    tool_turns = _assistant_tool_payload_turns(messages)
    rejected_turn = next(
        turn
        for turn in tool_turns
        if any(isinstance(b, dict) and b.get("id") == tool_id for b in turn)
    )
    replayed = [b for b in rejected_turn if b.get("type") in ("thinking", "redacted_thinking")]
    assert replayed[: len(expected_thinking)] == expected_thinking
    tool_result_ids = [
        block.get("tool_use_id")
        for msg in messages
        if msg.get("role") == "user" and isinstance(msg.get("content"), list)
        for block in msg["content"]
        if isinstance(block, dict) and block.get("type") == "tool_result"
    ]
    assert tool_id in tool_result_ids


def _assistant_tool_payload_turns(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    turns: list[list[dict[str, Any]]] = []
    for msg in messages:
        if msg.get("role") != "assistant":
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        if any(isinstance(b, dict) and b.get("type") == "tool_use" for b in content):
            turns.append(content)
    return turns


def _three_step_script_tool_then_tool() -> list:
    return [
        lambda: _anthropic_tool_response(
            "toolu_fetch", "fetch_sales_data", {"quarter": 4, "year": 2024}
        ),
        lambda: _anthropic_tool_response(
            "toolu_analyze",
            "analyze_sales",
            {},
            thinking=_THINKING_B,
        ),
        lambda: _anthropic_tool_response("toolu_report", "report", {"findings": _FINDINGS_OK}),
    ]


def _three_step_script_text_then_tool() -> list:
    return [
        lambda: _anthropic_text_response("Planning the workflow.", thinking=_THINKING_A),
        lambda: _anthropic_tool_response(
            "toolu_fetch",
            "fetch_sales_data",
            {"quarter": 4, "year": 2024},
            thinking=_THINKING_B,
        ),
        lambda: _anthropic_tool_response("toolu_analyze", "analyze_sales", {}),
        lambda: _anthropic_tool_response("toolu_report", "report", {"findings": _FINDINGS_OK}),
    ]


@pytest.mark.parametrize(
    ("scenario", "responses", "inspect_call", "compact_first_tool"),
    [
        ("tool_then_tool", _three_step_script_tool_then_tool, 2, False),
        ("text_then_tool", _three_step_script_text_then_tool, 2, False),
        ("compaction_drops_turn1", _three_step_script_tool_then_tool, 2, True),
    ],
)
def test_sequential_3step_anthropic_thinking_replay_e2e(
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    responses: object,
    inspect_call: int,
    compact_first_tool: bool,
) -> None:
    """Real ``run_forge_area`` + ``sequential_3step`` replays signed thinking on the tool turn."""
    pytest.importorskip("pydantic")
    holder = _install_capture_anthropic_sdk(monkeypatch)
    holder["responses"] = responses()

    if compact_first_tool:
        from forge_eval._forge.context.manager import (
            ContextManager,  # type: ignore[import-not-found]
        )
        from forge_eval._forge.core.messages import MessageRole  # type: ignore[import-not-found]

        original = ContextManager.maybe_compact

        def _compact_drop_first_tool(self, messages, step_index=0, step_hint=""):  # noqa: ANN001
            if holder["calls"] < 2:
                return original(self, messages, step_index=step_index, step_hint=step_hint)
            filtered: list = []
            dropped = False
            idx = 0
            while idx < len(messages):
                msg = messages[idx]
                if not dropped and msg.role == MessageRole.ASSISTANT and msg.tool_calls:
                    dropped = True
                    idx += 1
                    while idx < len(messages) and messages[idx].role == MessageRole.TOOL:
                        idx += 1
                    continue
                filtered.append(msg)
                idx += 1
            return filtered

        monkeypatch.setattr(ContextManager, "maybe_compact", _compact_drop_first_tool)

    _rows, summary = run_forge_area(
        url="https://api.anthropic.com",
        model="claude-test",
        max_tokens=4096,
        timeout_s=30,
        auth_header="",
        transport="anthropic",
        names=["sequential_3step"],
        max_cases=1,
        think=True,
    )
    assert summary["n_scenarios"] == 1
    assert holder["calls"] >= inspect_call + 1

    payload = holder["captured"][inspect_call]
    tool_turns = _assistant_tool_payload_turns(payload)
    assert tool_turns, "expected assistant tool turns in emitted Anthropic payload"
    assert any(
        b.get("id") == "toolu_fetch" or b.get("id") == "toolu_analyze"
        for turn in tool_turns
        for b in turn
        if b.get("type") == "tool_use"
    )
    assert not any(
        b.get("id", "").startswith("call_")
        for turn in tool_turns
        for b in turn
        if b.get("type") == "tool_use"
    )

    if scenario == "tool_then_tool":
        assert len(tool_turns) >= 2
        assert "thinking" not in [b.get("type") for b in tool_turns[0]]
        replayed = [b for b in tool_turns[1] if b.get("type") in ("thinking", "redacted_thinking")]
        assert replayed[: len(_THINKING_B)] == _THINKING_B
    elif scenario == "text_then_tool":
        fetch_turn = next(
            turn
            for turn in tool_turns
            if any(b.get("id") == "toolu_fetch" for b in turn if isinstance(b, dict))
        )
        replayed = [b for b in fetch_turn if b.get("type") in ("thinking", "redacted_thinking")]
        assert replayed[: len(_THINKING_B)] == _THINKING_B
        assert not any(b.get("signature") == "sig_a" for b in replayed)
    else:
        analyze_turn = next(
            turn
            for turn in tool_turns
            if any(b.get("id") == "toolu_analyze" for b in turn if isinstance(b, dict))
        )
        replayed = [b for b in analyze_turn if b.get("type") in ("thinking", "redacted_thinking")]
        assert replayed[: len(_THINKING_B)] == _THINKING_B
        assert not any(
            any(b.get("id") == "toolu_fetch" for b in turn if isinstance(b, dict))
            for turn in tool_turns
        )


def _run_sequential_3step_recovery_scenario(
    monkeypatch: pytest.MonkeyPatch,
    responses: list,
    *,
    prereq_on_analyze: bool = False,
) -> dict[str, Any]:
    pytest.importorskip("pydantic")
    if prereq_on_analyze:
        from forge_eval.scenarios import _plumbing  # type: ignore[import-not-found]

        monkeypatch.setattr(
            _plumbing._sequential_3step_tools["analyze_sales"],
            "prerequisites",
            ["fetch_sales_data"],
        )
    holder = _install_capture_anthropic_sdk(monkeypatch)
    holder["responses"] = responses
    run_forge_area(
        url="https://api.anthropic.com",
        model="claude-test",
        max_tokens=4096,
        timeout_s=30,
        auth_header="",
        transport="anthropic",
        names=["sequential_3step"],
        max_cases=1,
        think=True,
    )
    return holder


def _three_step_completion_after_recovery() -> list:
    return [
        lambda: _anthropic_tool_response(
            "toolu_fetch", "fetch_sales_data", {"quarter": 4, "year": 2024}
        ),
        lambda: _anthropic_tool_response("toolu_analyze", "analyze_sales", {}),
        lambda: _anthropic_tool_response("toolu_report", "report", {"findings": _FINDINGS_OK}),
    ]


def test_sequential_3step_premature_terminal_replays_signed_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Step enforcement on early ``report`` preserves provider ID + signed thinking."""
    responses = [
        lambda: _anthropic_tool_response(
            "toolu_report_early",
            "report",
            {"findings": "premature"},
            thinking=_THINKING_RECOVERY,
        ),
        *_three_step_completion_after_recovery(),
    ]
    holder = _run_sequential_3step_recovery_scenario(monkeypatch, responses)
    assert holder["calls"] >= 2
    _assert_recovery_turn_replays_signed_thinking(
        holder["captured"][1], "toolu_report_early", _THINKING_RECOVERY
    )


def test_sequential_3step_unknown_tool_replays_signed_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown-tool retry preserves provider ID + signed thinking on the rejected turn."""
    responses = [
        lambda: _anthropic_tool_response(
            "toolu_unknown",
            "not_a_real_tool",
            {},
            thinking=_THINKING_RECOVERY,
        ),
        *_three_step_completion_after_recovery(),
    ]
    holder = _run_sequential_3step_recovery_scenario(monkeypatch, responses)
    assert holder["calls"] >= 2
    _assert_recovery_turn_replays_signed_thinking(
        holder["captured"][1], "toolu_unknown", _THINKING_RECOVERY
    )


def test_sequential_3step_prerequisite_recovery_replays_signed_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prerequisite enforcement preserves provider ID + signed thinking on the rejected turn."""
    responses = [
        lambda: _anthropic_tool_response(
            "toolu_analyze_early",
            "analyze_sales",
            {},
            thinking=_THINKING_RECOVERY,
        ),
        *_three_step_completion_after_recovery(),
    ]
    holder = _run_sequential_3step_recovery_scenario(monkeypatch, responses, prereq_on_analyze=True)
    assert holder["calls"] >= 2
    _assert_recovery_turn_replays_signed_thinking(
        holder["captured"][1], "toolu_analyze_early", _THINKING_RECOVERY
    )


def test_forge_producer_http_501_context_body_exports_no_slot(tmp_path) -> None:
    body = json.dumps({"error": "context length exceeded"})
    url, server, thread = _start_error_chat_server(status=501, body=body)
    try:
        rows, _ = run_forge_area(
            url=url,
            model="mock-model",
            max_tokens=256,
            timeout_s=5,
            auth_header="",
            transport="openai",
            max_cases=1,
        )
        assert rows[0]["http_status"] == 501
        assert _classify_phase2_failure(rows[0]) == ("failed", "no_slot_or_router_error")
    finally:
        server.shutdown()
        thread.join(timeout=2)


def _streaming_urlopen_side_effect(exc: BaseException):
    import urllib.error

    class _Ctx:
        def __enter__(self):
            return self.resp

        def __exit__(self, *args: object) -> bool:
            return False

    class _Resp:
        status = 200

        def __init__(self) -> None:
            self._lines = [
                b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n',
            ]

        def __iter__(self):
            yield from self._lines
            raise exc

    def _open(req, timeout=None):  # noqa: ANN001
        if "/v1/chat/completions" in req.full_url:
            return _Ctx()
        raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, b"")

    _Ctx.resp = _Resp()
    return _open


def test_run_case_stream_incomplete_read_exports_failed_other(tmp_path, monkeypatch) -> None:
    import http.client
    import urllib.request

    from fizbench.runner import run_case

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _streaming_urlopen_side_effect(http.client.IncompleteRead(b"partial", 100)),
    )
    row = run_case(
        "http://127.0.0.1:9",
        {"id": "case-1", "source": "test", "kind": "smoke", "prompt": "hi"},
        model="mock-model",
        timeout_s=5,
        stream=True,
    )
    assert row.get("failure_origin") == "infra"
    args = SimpleNamespace(
        name=None,
        url="http://127.0.0.1:9",
        model="mock-model",
        results_csv=tmp_path / "incomplete.csv",
        results_envelope=None,
        thinking_style="auto",
    )
    failed = dict(row)
    failed["pass"] = False
    _phase2_export(args, area="smoke", rows=[failed], think=False)
    with (tmp_path / "incomplete.csv").open(newline="") as fh:
        exported = next(csv.DictReader(fh))
    assert exported["outcome"] == "failed"
    assert exported["accepted_at_first_review"] == "na"
    assert exported["failure_reason"] == "other"


def test_run_case_stream_connection_reset_exports_failed_other(tmp_path, monkeypatch) -> None:
    import urllib.request

    from fizbench.runner import run_case

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _streaming_urlopen_side_effect(ConnectionResetError("reset")),
    )
    row = run_case(
        "http://127.0.0.1:9",
        {"id": "case-1", "source": "test", "kind": "smoke", "prompt": "hi"},
        model="mock-model",
        timeout_s=5,
        stream=True,
    )
    assert row.get("failure_origin") == "infra"
    args = SimpleNamespace(
        name=None,
        url="http://127.0.0.1:9",
        model="mock-model",
        results_csv=tmp_path / "reset.csv",
        results_envelope=None,
        thinking_style="auto",
    )
    failed = dict(row)
    failed["pass"] = False
    _phase2_export(args, area="smoke", rows=[failed], think=False)
    with (tmp_path / "reset.csv").open(newline="") as fh:
        exported = next(csv.DictReader(fh))
    assert exported["outcome"] == "failed"
    assert exported["accepted_at_first_review"] == "na"
    assert exported["failure_reason"] == "other"


def test_http_error_body_marker_not_persisted_in_checkpoint(tmp_path) -> None:

    from fizbench.profiles import append_checkpoint_row
    from fizbench.runner import run_case

    marker = "CHECKPOINT-LEAK-MARKER-991122"
    body = json.dumps({"error": marker, "context": "overflow hint"})
    url, server, thread = _start_error_chat_server(status=400, body=body)
    try:
        row = run_case(
            url,
            {"id": "case-1", "source": "test", "kind": "smoke", "prompt": "hi"},
            model="mock-model",
            timeout_s=5,
        )
        assert marker not in str(row.get("error", ""))
        ckpt = tmp_path / "resume.jsonl"
        append_checkpoint_row(
            ckpt,
            {
                "area": "smoke",
                "case_id": "case-1",
                "model": "mock-model",
                "pass": False,
                "wall_seconds": row.get("wall_seconds"),
                "prompt_tokens": None,
                "completion_tokens": None,
                "cached_read_tokens": None,
                "reasoning_tokens": None,
                "record": {k: v for k, v in row.items() if not k.startswith("_")},
            },
        )
        text = ckpt.read_text()
        assert marker not in text
        args = SimpleNamespace(
            name=None,
            url=url,
            model="mock-model",
            results_csv=tmp_path / "leak.csv",
            results_envelope=tmp_path / "leak.envelope.json",
            thinking_style="auto",
        )
        failed = dict(row)
        failed["pass"] = False
        _phase2_export(args, area="smoke", rows=[failed], think=False)
        assert marker not in (tmp_path / "leak.csv").read_text()
        assert marker not in (tmp_path / "leak.envelope.json").read_text()
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_phase2_export_rejects_malformed_think_string(tmp_path) -> None:
    args = SimpleNamespace(
        name=None,
        url="http://host:18440",
        model="mock-model",
        results_csv=None,
        results_envelope=tmp_path / "think-bad.envelope.json",
        thinking_style="openai",
    )
    rows = [{"pass": True, "wall_seconds": 1.0, "think": "false"}]
    _phase2_export(args, area="smoke", rows=rows, think=True)
    records = json.loads((tmp_path / "think-bad.envelope.json").read_text())["records"]
    assert records[0]["metadata"]["think"] is True


def test_run_case_row_persists_think_for_checkpoint_resume(tmp_path) -> None:
    import urllib.request
    from unittest.mock import patch

    from fizbench.profiles import append_checkpoint_row, load_checkpoint_rows
    from fizbench.runner import run_case

    payload = {
        "id": "x",
        "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    }

    def fake_urlopen(req, timeout=None):  # noqa: ANN001

        body = json.dumps(payload).encode()
        resp = type("R", (), {"read": lambda self: body, "status": 200})()
        return type(
            "C",
            (),
            {"__enter__": lambda self: resp, "__exit__": lambda s, *a: False},
        )()

    with patch.object(urllib.request, "urlopen", fake_urlopen):
        row_off = run_case(
            "http://127.0.0.1:9",
            {"id": "c1", "source": "t", "kind": "smoke", "prompt": "hi"},
            think=False,
        )
    assert row_off.get("think") is False
    ckpt = tmp_path / "resume.jsonl"
    append_checkpoint_row(
        ckpt,
        {
            "area": "smoke",
            "case_id": "c1",
            "model": "m",
            "pass": True,
            "wall_seconds": row_off.get("wall_seconds"),
            "prompt_tokens": 1,
            "completion_tokens": 1,
            "cached_read_tokens": None,
            "reasoning_tokens": None,
            "record": {k: v for k, v in row_off.items() if not k.startswith("_")},
        },
    )
    restored = load_checkpoint_rows(ckpt).get(("smoke", "c1"))
    assert restored is not None
    assert restored.get("think") is False
