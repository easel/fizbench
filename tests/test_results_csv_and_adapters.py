"""Phase 2A: 12-field result-schema CSV exporter + harness-agnostic adapters."""

from __future__ import annotations

import os
import sys
import time

import pytest

from fizbench.adapters import (
    AdapterError,
    AgentRequest,
    SubprocessJsonlAdapter,
    TaskResult,
    parse_jsonl_lines,
    run_adapter_row,
    task_result_to_row,
)
from fizbench.results_csv import (
    CSV_FIELDS,
    LEADING_FIELDS,
    ResultRow,
    records_to_csv,
    row_to_cells,
    write_results_csv,
)

EXPECTED_HEADER = (
    "outcome,accepted_at_first_review,review_rounds,failure_reason,duration_min,"
    "input_tokens,cached_read_tokens,output_tokens,model,host,job_kind,pool_spent"
)


def test_header_exact_no_leading(tmp_path):
    out = tmp_path / "rows.csv"
    write_results_csv([ResultRow(outcome="accepted")], out)
    first_line = out.read_text(encoding="utf-8").splitlines()[0]
    assert first_line == EXPECTED_HEADER
    assert list(CSV_FIELDS) == EXPECTED_HEADER.split(",")


def test_header_exact_with_leading_dispatch_id_date():
    text = records_to_csv([], leading_fields=True)
    header = text.splitlines()[0]
    assert header == ",".join((*LEADING_FIELDS, *CSV_FIELDS))
    assert header.startswith("dispatch_id,date,outcome,")


def _cells(row) -> dict:
    return dict(zip(CSV_FIELDS, row_to_cells(row), strict=True))


def test_enum_values_enforced_unknown_becomes_empty():
    cells = _cells(
        ResultRow(
            outcome="accepted",
            accepted_at_first_review="yes",
            review_rounds=0,
            failure_reason="none",
            duration_min=1.5,
            input_tokens=10,
            cached_read_tokens=0,
            output_tokens=3,
            model="qwen4-35b-a3b",
            host="mac",
            job_kind="work",
            pool_spent=0.01,
        )
    )
    assert cells["outcome"] == "accepted" and cells["job_kind"] == "work"
    bad = _cells(
        ResultRow(
            outcome="Accepted!",
            accepted_at_first_review="maybe",
            failure_reason="oops",
            job_kind="Work",
            model="(pi) qwen4",
            host=None,
        )
    )
    assert bad["outcome"] == "" and bad["accepted_at_first_review"] == ""
    assert bad["failure_reason"] == "" and bad["job_kind"] == ""
    assert bad["model"] == "(pi) qwen4"  # free-text field passes through as-is


@pytest.mark.parametrize("non_canonical", ["timeout", "rate_limit"])
def test_failure_reason_rejects_non_canonical_values(non_canonical: str) -> None:
    """Boss Bot result-schema allows exactly seven ``failure_reason`` values."""
    cells = _cells(ResultRow(outcome="failed", failure_reason=non_canonical))
    assert cells["failure_reason"] == ""


def test_explicit_zero_vs_empty_unknown():
    cells = _cells(
        ResultRow(
            outcome="abandoned",
            review_rounds=0,
            input_tokens=0,
            cached_read_tokens=0,
            output_tokens=0,
            duration_min=0,
            pool_spent=0,
        )
    )
    for name in ("review_rounds", "input_tokens", "cached_read_tokens", "output_tokens"):
        assert cells[name] == "0", name
    assert cells["duration_min"] == "0" and cells["pool_spent"] == "0"
    missing = _cells(ResultRow(outcome="failed"))
    for name in (
        "input_tokens",
        "cached_read_tokens",
        "output_tokens",
        "duration_min",
        "pool_spent",
    ):
        assert missing[name] == "", name


def test_rfc4180_quoting_and_crlf():
    text = records_to_csv(
        [ResultRow(outcome="rejected", model='weird,"model",host', host="host-a")]
    )
    assert "\r\n" in text
    line = text.splitlines()[1]
    assert '"weird,""model"",host"' in line


def test_no_session_content_leakage():
    class Leaky(dict):
        def get(self, key, default=None):  # smuggle extra payload keys
            return super().get(key, default)

    source = {
        "outcome": "accepted",
        "model": "qwen4-35b-a3b",
        "host": "mac",
        "job_kind": "work",
        "prompt": "SECRET PROMPT BODY",
        "session_transcript": "SECRET OUTPUT CONTENT",
    }
    text = records_to_csv([Leaky(source)])
    assert "SECRET" not in text
    assert "prompt" not in text and "transcript" not in text


def _runner_script(body: str) -> list[str]:
    return [sys.executable, "-c", body]


GOOD_RUNNER = "\n".join(
    [
        "import json",
        "print(json.dumps({'type': 'usage', 'model': 'x', 'input_tokens': 100, 'cached_read_tokens': 250,",
        "                  'output_tokens': 40, 'reasoning_tokens': 7}))",
        "print(json.dumps({'type': 'usage', 'input_tokens': 20, 'output_tokens': 5}))",
        "print(json.dumps({'type': 'result', 'passed': True, 'duration_min': 4.25,",
        "                  'review_rounds': 0, 'failure_reason': 'none', 'pool_spent': 0.12}))",
    ]
)


def test_subprocess_adapter_end_to_end_to_csv(tmp_path):
    adapter = SubprocessJsonlAdapter(
        build_command=lambda req: _runner_script(GOOD_RUNNER), harness="fizeau-native"
    )
    row = run_adapter_row(
        adapter,
        AgentRequest(model="qwen4-35b-a3b"),
        host="host-b",
        dispatch_id="d1",
        date="2026-12-14",
    )
    assert row.outcome == "accepted" and row.failure_reason == "none"
    assert (row.input_tokens, row.cached_read_tokens, row.output_tokens) == (120, 250, 45)
    parsed = adapter.run(AgentRequest(model="qwen4-35b-a3b"))
    assert parsed.reasoning_tokens == 7
    assert row.review_rounds == 0 and row.duration_min == 4.25
    out = tmp_path / "rows.csv"
    write_results_csv([row], out, leading_fields=True)
    text = out.read_text(encoding="utf-8")
    assert (
        text.splitlines()[1]
        == "d1,2026-12-14,accepted,yes,0,none,4.25,120,250,45,qwen4-35b-a3b,host-b,work,0.12"
    )


def test_failed_task_maps_to_rejected_with_reason():
    runner = (
        "import json;"
        "print(json.dumps({'type': 'result', 'passed': False, 'review_rounds': 1,"
        " 'failure_reason': 'test_or_ci_failure'}))"
    )
    adapter = SubprocessJsonlAdapter(
        build_command=lambda req: _runner_script(runner), harness="orca"
    )
    row = run_adapter_row(adapter, AgentRequest(model="m"), host="mac")
    assert row.outcome == "rejected" and row.failure_reason == "test_or_ci_failure"
    assert row.accepted_at_first_review == "no"  # work + rejected -> no


def test_timeout_fails_closed():
    runner = "import time; time.sleep(5)"
    adapter = SubprocessJsonlAdapter(
        build_command=lambda req: _runner_script(runner), default_timeout_s=0.3
    )
    row = run_adapter_row(adapter, AgentRequest(model="m", timeout_s=0.3), host="mac")
    assert row.outcome == "failed" and row.failure_reason == "other"
    with pytest.raises(AdapterError, match="timed out"):
        adapter.run(AgentRequest(model="m", timeout_s=0.3))


def test_timeout_kills_forked_grandchild(tmp_path):
    """Regression: the whole process group is SIGKILLed on adapter timeout.

    The runner forks a long-sleeping grandchild before blocking itself; after
    the timeout the adapter must have killed BOTH (start_new_session +
    os.killpg), not just the direct child.
    """
    pid_file = tmp_path / "grandchild.pid"
    runner = "\n".join(
        [
            "import os, sys, time",
            "pid = os.fork()",
            "if pid == 0:",
            "    time.sleep(60)",
            "    os._exit(0)",
            f"open({str(pid_file)!r}, 'w').write(str(pid))",
            "time.sleep(60)",
        ]
    )
    adapter = SubprocessJsonlAdapter(
        build_command=lambda req: [sys.executable, "-c", runner, str(pid_file)],
        default_timeout_s=0.5,
    )
    with pytest.raises(AdapterError, match="timed out"):
        adapter.run(AgentRequest(model="m"))
    grandchild_pid = int(pid_file.read_text())
    deadline = time.monotonic() + 5.0
    alive = True
    while time.monotonic() < deadline:
        try:
            os.kill(grandchild_pid, 0)
        except ProcessLookupError:
            alive = False
            break
        time.sleep(0.1)
    assert not alive, f"grandchild {grandchild_pid} survived the adapter timeout"


@pytest.mark.parametrize(
    "reason",
    ["context_out", "no_slot_or_router_error", "stopped_without_edit"],
)
def test_infra_failure_reason_promotes_to_failed(reason):
    """Infra-ish runner failure reasons map onto outcome=failed (not rejected)."""
    runner = (
        "import json;"
        f"print(json.dumps({{'type': 'result', 'passed': False,"
        f" 'failure_reason': '{reason}'}}))"
    )
    adapter = SubprocessJsonlAdapter(build_command=lambda req: _runner_script(runner))
    row = run_adapter_row(adapter, AgentRequest(model="m"), host="mac")
    assert row.outcome == "failed" and row.failure_reason == reason
    # result-schema convention: an infra failure never reached review -> "na"
    assert row.accepted_at_first_review == "na"


@pytest.mark.parametrize(
    ("passed", "failure_reason", "review_rounds", "expected_outcome", "expected_first"),
    [
        (True, None, 0, "accepted", "yes"),
        (True, None, 2, "accepted", "no"),
        (False, "test_or_ci_failure", 1, "rejected", "no"),
        (False, "context_out", 0, "failed", "na"),
        (False, "stopped_without_edit", 3, "failed", "na"),
    ],
)
def test_task_result_to_row_accepted_at_first_review(
    passed, failure_reason, review_rounds, expected_outcome, expected_first
):
    """outcome -> accepted_at_first_review mapping matches the CLI/schema convention:
    accepted (rounds==0) -> yes, rejected -> no, failed -> na."""
    result = TaskResult(
        passed=passed,
        failure_reason=failure_reason,
        review_rounds=review_rounds,
    )
    row = task_result_to_row(result, model="m", host="h")
    assert row.outcome == expected_outcome
    assert row.accepted_at_first_review == expected_first


@pytest.mark.parametrize(
    ("passed", "failure_reason", "review_rounds", "job_kind", "expected_outcome", "expected_first"),
    [
        # Review jobs always emit "na", regardless of outcome.
        (False, "test_or_ci_failure", 1, "review", "rejected", "na"),
        (True, None, 0, "review", "accepted", "na"),
        (False, "context_out", 0, "review", "failed", "na"),
        # Work jobs: missing review_rounds stays "" (unknown), never fabricated.
        (True, None, None, "work", "accepted", ""),
        (True, None, 0, "work", "accepted", "yes"),
        (True, None, 1, "work", "accepted", "no"),
        (False, "test_or_ci_failure", None, "work", "rejected", "no"),
        (False, "context_out", None, "work", "failed", "na"),
    ],
)
def test_task_result_to_row_accepted_at_first_review_precedence(
    passed, failure_reason, review_rounds, job_kind, expected_outcome, expected_first
):
    """Item 152 sol S2 / Finding #7: ``job_kind == "review"`` wins over outcome,
    and accepted work rows with missing ``review_rounds`` stay "" not "yes"."""
    result = TaskResult(
        passed=passed,
        failure_reason=failure_reason,
        review_rounds=review_rounds,
    )
    row = task_result_to_row(result, model="m", host="h", job_kind=job_kind)
    assert row.outcome == expected_outcome
    assert row.accepted_at_first_review == expected_first


def test_nonzero_exit_fails_closed():
    adapter = SubprocessJsonlAdapter(build_command=lambda req: ["false"], harness="herdr")
    with pytest.raises(AdapterError, match="non-zero"):
        adapter.run(AgentRequest(model="m"))
    row = run_adapter_row(adapter, AgentRequest(model="m"), host="mac")
    assert row.outcome == "failed"


def test_missing_binary_and_no_result_record_fail_closed():
    adapter = SubprocessJsonlAdapter(build_command=lambda req: ["/nonexistent-binary-xyz"])
    with pytest.raises(AdapterError, match="not found"):
        adapter.run(AgentRequest(model="m"))
    adapter2 = SubprocessJsonlAdapter(
        build_command=lambda req: _runner_script('print(\'{"type": "usage"}\')')
    )
    with pytest.raises(AdapterError, match="no terminal"):
        adapter2.run(AgentRequest(model="m"))


def test_parse_jsonl_rejects_non_object_lines():
    with pytest.raises(AdapterError):
        parse_jsonl_lines(["[1, 2, 3]"])


def test_mapping_input_and_type_errors():
    row = {"outcome": "accepted", "model": "m", "host": "h", "job_kind": "work"}
    assert dict(zip(CSV_FIELDS, row_to_cells(row), strict=True))["outcome"] == "accepted"
    with pytest.raises(TypeError):
        row_to_cells(42)
