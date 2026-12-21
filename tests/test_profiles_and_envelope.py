"""Phase 2B unit tests: profiles / budget guard / checkpoints, CONTRACT-003 §2
envelope + ``cmd/benchscore -tasks-jsonl`` export, and CLI argument/export
smoke coverage (item 152).
"""

from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from fizbench.envelope import (
    SCHEMA_VERSION,
    TASKS_JSONL_FIELDS,
    build_envelope,
    row_to_tasks_jsonl_record,
    sanitize_record,
    serialize_envelope,
    write_envelope,
    write_tasks_jsonl,
)
from fizbench.profiles import (
    CHECKPOINT_FIELDS,
    BudgetTracker,
    append_checkpoint_row,
    checkpoint_key,
    get_profile,
    load_checkpoint_rows,
    load_completed_keys,
    resolve_case_selection,
)


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> None:
        self.now += dt


# ── Profiles ────────────────────────────────────────────────────────────────


def test_quick_and_full_presets():
    quick = get_profile("quick")
    full = get_profile("full")
    assert quick.longctx_tier == "quick"
    assert full.longctx_tier == "full"
    # quick bounds per-area case counts; full stays unbounded.
    assert quick.questions is not None and quick.questions > 0
    assert full.questions is None


def test_unknown_profile_raises():
    with pytest.raises(ValueError):
        get_profile("turbo")


def test_resolve_case_selection_precedence():
    # No profile → historical defaults (unbounded questions, full tier).
    assert resolve_case_selection(profile=None, questions=None, longctx_tier=None) == (None, "full")
    # Profile supplies defaults when flags are absent.
    assert resolve_case_selection(profile="quick", questions=None, longctx_tier=None) == (
        get_profile("quick").questions,
        "quick",
    )
    # Explicit flags always win over the profile.
    assert resolve_case_selection(profile="quick", questions=99, longctx_tier="full") == (
        99,
        "full",
    )


# ── Budget tracker ──────────────────────────────────────────────────────────


def test_budget_max_cases_stops_before_next_case():
    tracker = BudgetTracker(max_cases=2)
    started = []
    for i in range(5):
        if not tracker.allow_case():
            break
        started.append(i)
        tracker.note_case(wall_seconds=0.5, tokens=10)
    assert started == [0, 1]  # stopped cleanly BEFORE starting case 2
    assert tracker.cases_run == 2
    assert "case budget exhausted" in tracker.reason


def test_budget_wall_seconds_uses_injected_clock():
    clock = _FakeClock()
    tracker = BudgetTracker(max_wall_seconds=10.0, clock=clock)
    assert tracker.allow_case()
    tracker.note_case(wall_seconds=4.0, tokens=100)
    clock.advance(9.0)
    assert tracker.allow_case()  # 9s < 10s cap → still allowed
    tracker.note_case(wall_seconds=1.0)
    clock.advance(1.0)
    assert not tracker.allow_case()  # exactly AT cap → stopped (>= semantics)
    assert "wall budget exhausted" in tracker.reason
    # Partial results preserved: recorded totals survive the stop.
    snap = tracker.snapshot()
    assert snap["cases_run"] == 2 and snap["total_tokens"] == 100


def test_budget_total_tokens_stop_preserves_partial_rows():
    tracker = BudgetTracker(max_total_tokens=25)
    rows: list[dict] = []
    for i in range(4):
        if not tracker.allow_case():
            break
        row = {"case_id": f"c{i}", "pass": True}
        rows.append(row)
        tracker.note_case(tokens=10)
    assert (
        len(rows) == 3
    )  # 10+10 puts us at cap before the 3rd completes check... at 20 <25 allowed; after 3rd tokens=30
    assert tracker.total_tokens == 30
    assert "token budget exhausted" in tracker.reason


def test_budget_unlimited_never_stops():
    tracker = BudgetTracker()
    assert all(tracker.allow_case() for _ in range(10))
    assert tracker.reason is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_wall_seconds": 0},
        {"max_wall_seconds": -1},
        {"max_cases": -1},
        {"max_total_tokens": -5},
    ],
)
def test_budget_invalid_caps_rejected(kwargs):
    with pytest.raises(ValueError):
        BudgetTracker(**kwargs)


# ── Resumable checkpoints ───────────────────────────────────────────────────


def test_checkpoint_roundtrip_and_skip(tmp_path):
    ckpt = tmp_path / "run.jsonl"
    append_checkpoint_row(ckpt, {"area": "smoke", "case_id": "a", "pass": True})
    append_checkpoint_row(ckpt, {"area": "smoke", "case_id": "b", "pass": False})
    done = load_completed_keys(ckpt)
    assert done == {checkpoint_key("smoke", "a"), ("smoke", "b")}
    lines = ckpt.read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["timestamp"].endswith("Z")


def test_checkpoint_missing_file_is_empty_set(tmp_path):
    assert load_completed_keys(tmp_path / "nope.jsonl") == set()


def test_checkpoint_tolerates_partial_last_line(tmp_path):
    ckpt = tmp_path / "run.jsonl"
    append_checkpoint_row(ckpt, {"area": "smoke", "case_id": "a"})
    with open(ckpt, "a", encoding="utf-8") as fh:
        fh.write('{"area": "smoke", "case_id": "b"')  # crash mid-append
    assert load_completed_keys(ckpt) == {("smoke", "a")}


def test_checkpoint_drops_content_fields(tmp_path):
    ckpt = tmp_path / "run.jsonl"
    append_checkpoint_row(
        ckpt,
        {
            "area": "smoke",
            "case_id": "a",
            "prompt": "SECRET PROMPT TEXT",
            "_response": {"content": "SECRET OUTPUT"},
        },
    )
    text = ckpt.read_text()
    assert "SECRET" not in text
    row = json.loads(text)
    assert set(row) <= set(CHECKPOINT_FIELDS)


def test_checkpoint_requires_area_and_case_id(tmp_path):
    with pytest.raises(ValueError):
        append_checkpoint_row(tmp_path / "x.jsonl", {"area": "smoke"})


def test_checkpoint_persists_sanitized_record_for_resume(tmp_path):
    ckpt = tmp_path / "run.jsonl"
    written = append_checkpoint_row(
        ckpt,
        {
            "area": "smoke",
            "case_id": "a",
            "pass": True,
            "record": {
                "case_id": "a",
                "pass": True,
                "wall_seconds": 1.25,
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "content": "SECRET MODEL OUTPUT",
                "reasoning_content": "SECRET TRACE",
                "graded": {"expected": "x"},
            },
        },
    )
    text = ckpt.read_text()
    assert "SECRET" not in text  # record scrubbed through the §2 allowlist
    rows = load_checkpoint_rows(ckpt)
    assert set(rows) == {("smoke", "a")}
    rec = rows[("smoke", "a")]
    assert rec["pass"] is True and rec["prompt_tokens"] == 10
    assert "content" not in rec and "reasoning_content" not in rec
    assert "record" in written


def test_load_checkpoint_rows_skips_records_less_lines(tmp_path):
    ckpt = tmp_path / "legacy.jsonl"
    append_checkpoint_row(ckpt, {"area": "smoke", "case_id": "a", "pass": True})
    # Records-less checkpoints (pre-fix runs) simply contribute no rows.
    assert load_checkpoint_rows(ckpt) == {}
    assert load_checkpoint_rows(tmp_path / "missing.jsonl") == {}


# ── CONTRACT-003 §2 envelope ────────────────────────────────────────────────


def _sample_row(i: int) -> dict:
    return {
        "case_id": f"case-{i}",
        "model": "mock-model",
        "pass": i % 2 == 0,
        "wall_seconds": 1.5,
        "ttft_seconds": 0.2,
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "cached_read_tokens": 4,
        "reasoning_tokens": None,
        "content": "SECRET MODEL OUTPUT",
        "_response": {"raw": "SECRET RAW"},
    }


def test_sanitize_record_strips_prompt_output_session_text():
    clean = sanitize_record(
        {"case_id": "x", "prompt": "p", "output": "o", "session": {}, "keep": 1}
    )
    assert clean == {"case_id": "x", "keep": 1}
    nested = sanitize_record({"graded": {"turns": [{"text": "secret"}], "score": 1}})
    assert "turns" not in nested["graded"] and nested["graded"]["score"] == 1


def test_build_envelope_shape_and_validation():
    env = build_envelope([_sample_row(0)], run_id="run-1", timestamp="2026-12-14T17:00:00Z")
    assert env["schema_version"] == SCHEMA_VERSION == "result-schema/v1"
    assert env["run_id"] == "run-1"
    assert env["harness"] == "fizbench"
    assert env["timestamp"] == "2026-12-14T17:00:00Z"
    rec = env["records"][0]
    assert "SECRET" not in json.dumps(rec)
    with pytest.raises(ValueError):
        build_envelope([], run_id="  ")
    with pytest.raises(ValueError):
        build_envelope([], run_id="r", harness="legacy-fizeau-wrapper")


def test_build_envelope_preserves_harness_version():
    # Keyword-only callers must keep CONTRACT-003 field 5 on the envelope AND
    # get it defaulted onto per-record rows that lack it.
    env = build_envelope(
        [{"case_id": "a"}, {"case_id": "b", "harness_version": "9.9.9"}],
        run_id="run-hv",
        harness_version="1.2.3",
    )
    assert env["harness_version"] == "1.2.3"
    assert env["records"][0]["harness_version"] == "1.2.3"  # defaulted
    assert env["records"][1]["harness_version"] == "9.9.9"  # explicit wins


def test_sanitize_record_strips_reasoning_traces():
    clean = sanitize_record(
        {
            "case_id": "x",
            "reasoning_content": "SECRET TRACE",
            "reasoning": "SECRET TRACE 2",
            "thinking": ["SECRET TRACE 3"],
            "keep": 1,
        }
    )
    assert clean == {"case_id": "x", "keep": 1}


def test_serialize_envelope_is_valid_json_with_null_not_zero():
    env = build_envelope([_sample_row(1)], run_id="run-2")
    parsed = json.loads(serialize_envelope(env))
    text = serialize_envelope(env)
    # reasoning_tokens stayed None → JSON null (never coerced to 0).
    assert '"reasoning_tokens": null' in text
    assert parsed["records"][0]["case_id"] == "case-1"


def test_write_envelope_returns_record_count(tmp_path):
    dest = tmp_path / "nested" / "envelope.json"
    env = build_envelope([_sample_row(i) for i in range(3)], run_id="run-3")
    assert write_envelope(env, str(dest)) == 3
    parsed = json.loads(dest.read_text())
    assert len(parsed["records"]) == 3 and parsed["run_id"] == "run-3"


# ── cmd/benchscore -tasks-jsonl export ──────────────────────────────────────


def test_tasks_jsonl_record_field_mapping():
    rec = row_to_tasks_jsonl_record(_sample_row(0), model="mock-model")
    assert tuple(rec) == TASKS_JSONL_FIELDS
    assert rec["task_id"] == "case-0"
    assert rec["passed"] is True
    assert rec["duration_ms"] == 1500
    assert rec["prompt_tokens"] == 10 and rec["completion_tokens"] == 5
    assert rec["cached_read_tokens"] == 4
    assert rec["reasoning_tokens"] is None  # unreported ≠ 0
    assert rec["failure_reason"] is None


def test_tasks_jsonl_failure_reason_defaults():
    rec = row_to_tasks_jsonl_record({"case_id": "c", "pass": False})
    assert rec["passed"] is False
    assert rec["failure_reason"] == "failed"
    rec2 = row_to_tasks_jsonl_record(
        {"case_id": "c", "pass": False, "failure_reason": "context_out"}
    )
    assert rec2["failure_reason"] == "context_out"
    with pytest.raises(ValueError):
        row_to_tasks_jsonl_record({"pass": True})


def test_write_tasks_jsonl_one_object_per_line(tmp_path):
    dest = tmp_path / "tasks.jsonl"
    n = write_tasks_jsonl([_sample_row(i) for i in range(3)], str(dest), model="mock-model")
    assert n == 3
    lines = [json.loads(line) for line in dest.read_text().splitlines()]
    assert len(lines) == 3
    assert all(set(line) == set(TASKS_JSONL_FIELDS) for line in lines)
    assert "SECRET" not in dest.read_text()


# ── CLI wiring smoke tests ──────────────────────────────────────────────────


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "fizbench.cli", *args],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_cli_help_exposes_phase2b_flags():
    proc = _run_cli("--help")
    assert proc.returncode == 0
    for flag in (
        "--profile",
        "--max-wall-seconds",
        "--max-cases",
        "--max-total-tokens",
        "--resume",
        "--results-csv",
        "--results-envelope",
    ):
        assert flag in proc.stdout


def test_cli_rejects_bad_budget_values():
    proc = _run_cli("--max-cases", "0")
    assert proc.returncode != 0 and "--max-cases" in proc.stderr
    proc = _run_cli("--max-wall-seconds", "-1")
    assert proc.returncode != 0 and "--max-wall-seconds" in proc.stderr
    proc = _run_cli("--max-total-tokens", "0")
    assert proc.returncode != 0 and "--max-total-tokens" in proc.stderr
    proc = _run_cli("--max-total-tokens", "-5")
    assert proc.returncode != 0 and "--max-total-tokens" in proc.stderr


def test_cli_export_writes_csv_and_envelope(mock_openai_server, tmp_path):
    url, _captured, _server = mock_openai_server
    out_csv = tmp_path / "results.csv"
    out_env = tmp_path / "envelope.json"
    proc = _run_cli(
        "--areas",
        "smoke",
        "--url",
        url,
        "--model",
        "mock-model",
        "--questions",
        "2",
        "--timeout",
        "10",
        "--results-csv",
        str(out_csv),
        "--results-envelope",
        str(out_env),
    )
    assert proc.returncode in (0, 1), proc.stderr
    # CSV: header + one row per graded case, 12 canonical fields.
    rows = list(csv.reader(io.StringIO(out_csv.read_text())))
    assert len(rows) == 3 and rows[0][0] == "outcome" and len(rows[0]) == 12
    # Review-rounds rule: automated bench rows never claim a review round,
    # and "yes" at first review only pairs with review_rounds == 0.
    header = rows[0]
    i_outcome = header.index("outcome")
    i_afry = header.index("accepted_at_first_review")
    i_rounds = header.index("review_rounds")
    i_reason = header.index("failure_reason")
    for row in rows[1:]:
        assert row[i_rounds] == "0"
        if row[i_afry] == "yes":
            assert row[i_outcome] == "accepted"
        if row[i_outcome] == "failed":
            # R1 (item 152 P4A-1): an infra failure never reached review,
            # so accepted_at_first_review is "na" rather than "no".
            assert row[i_afry] == "na"
        if row[i_outcome] not in {"accepted", "failed"}:
            assert row[i_afry] == "no"
            assert row[i_reason] in {
                "context_out",
                "no_slot_or_router_error",
                "other",
                "test_or_ci_failure",
                "wrong_result_at_review",
            }
    # Envelope: versioned, content-free records.
    env = json.loads(out_env.read_text())
    assert env["schema_version"] == "result-schema/v1"
    assert env["harness"] == "fizbench"
    assert len(env["records"]) == 2
    blob = out_env.read_text()
    assert "SECRET" not in blob


def test_cli_profile_and_resume_end_to_end(mock_openai_server, tmp_path):
    url, captured, _server = mock_openai_server
    ckpt = tmp_path / "ckpt.jsonl"
    common = ["--areas", "smoke", "--url", url, "--model", "mock-model", "--timeout", "10"]
    proc1 = _run_cli(*common, "--profile", "quick", "--max-cases", "2", "--resume", str(ckpt))
    assert proc1.returncode in (0, 1), proc1.stderr
    assert "profile=quick" in proc1.stdout
    posts1 = [c for c in captured if c["path"] == "/v1/chat/completions"]
    assert len(posts1) == 2  # budget stopped cleanly after 2 cases
    assert len(ckpt.read_text().splitlines()) == 2
    # Resume: the two completed keys are skipped; the third runs exactly once.
    captured.clear()
    proc2 = _run_cli(*common, "--profile", "quick", "--resume", str(ckpt))
    assert proc2.returncode in (0, 1), proc2.stderr
    assert "skipped 2 already-completed" in proc2.stdout
    posts2 = [c for c in captured if c["path"] == "/v1/chat/completions"]
    assert len(posts2) == 1
    assert len(ckpt.read_text().splitlines()) == 3


def test_cli_resume_restores_rows_into_export(mock_openai_server, tmp_path):
    """Resume exports the COMPLETE run, not just the newly-run tail (P2-1)."""
    url, captured, _server = mock_openai_server
    ckpt = tmp_path / "ckpt.jsonl"
    common = [
        "--areas",
        "smoke",
        "--url",
        url,
        "--model",
        "mock-model",
        "--timeout",
        "10",
        "--profile",
        "quick",
    ]
    proc1 = _run_cli(*common, "--max-cases", "2", "--resume", str(ckpt))
    assert proc1.returncode in (0, 1), proc1.stderr
    captured.clear()
    out_csv = tmp_path / "results.csv"
    proc2 = _run_cli(*common, "--resume", str(ckpt), "--results-csv", str(out_csv))
    assert proc2.returncode in (0, 1), proc2.stderr
    assert "skipped 2 already-completed" in proc2.stdout
    assert "2 restored into results" in proc2.stdout
    rows = list(csv.reader(io.StringIO(out_csv.read_text())))
    assert len(rows) == 4  # header + 2 resumed + 1 new = complete run
    assert all(row[rows[0].index("review_rounds")] == "0" for row in rows[1:])


def test_cli_resume_keeps_stored_verdict_when_completion_was_scrubbed(
    mock_openai_server, tmp_path
):
    """A coding checkpoint record has no ``content``, so the stored verdict must win.

    ``append_checkpoint_row`` scrubs ``content`` (CONTRACT-003 §2), so a resumed
    coding row arrives with no completion text. Regrading that empty string turns
    a previously passing case into an "empty" failure and collapses the pass rate.
    """
    url, _captured, _server = mock_openai_server
    from fizbench.cli import AREAS

    case_id = str(AREAS["code-exec"]["load"]()[0]["id"])
    ckpt = tmp_path / "ckpt.jsonl"
    append_checkpoint_row(
        ckpt,
        {
            "area": "code-exec",
            "case_id": case_id,
            "pass": True,
            "record": {
                "case_id": case_id,
                "pass": True,
                "wall_seconds": 1.5,
                "prompt_tokens": 10,
                "completion_tokens": 5,
                # No "content": the exporter scrubbed it on the way in.
                "graded": {"correct": "unit-tests-pass", "status": "passed"},
            },
        },
    )
    out_json = tmp_path / "resumed.json"
    proc = _run_cli(
        "--areas",
        "code-exec",
        "--url",
        url,
        "--model",
        "mock-model",
        "--timeout",
        "10",
        "--questions",
        "1",
        "--resume",
        str(ckpt),
        "--json-out",
        str(out_json),
    )
    assert proc.returncode in (0, 1), proc.stderr
    payload = json.loads(out_json.read_text())
    assert payload["n"] == 1
    row = payload["rows"][0]
    assert row["pass"] is True, row
    assert row["graded"].get("status") != "empty"


def test_cli_parallel_warns_budget_and_resume_ignored(mock_openai_server, tmp_path):
    """--parallel > 1 must WARN when budget/resume flags are set (P1-5)."""
    url, captured, _server = mock_openai_server
    proc = _run_cli(
        "--areas",
        "smoke",
        "--url",
        url,
        "--model",
        "mock-model",
        "--timeout",
        "10",
        "--questions",
        "2",
        "--parallel",
        "2",
        "--max-cases",
        "1",
        "--max-total-tokens",
        "5",
        "--resume",
        str(tmp_path / "p.jsonl"),
    )
    assert proc.returncode in (0, 1), proc.stderr
    assert "--parallel=2" in proc.stderr
    assert "--max-cases" in proc.stderr and "--max-total-tokens" in proc.stderr
    assert "--resume" in proc.stderr
    # Caps are NOT enforced on the parallel path — every case still runs.
    posts = [c for c in captured if c["path"] == "/v1/chat/completions"]
    assert len(posts) == 2


def test_phase2_export_failure_split_and_host_normalization(tmp_path):
    """P1-2 + P2-6: infra vs grading failure split, rounds rule, host shape."""
    from fizbench.cli import _phase2_export

    out_csv = tmp_path / "r.csv"
    args = SimpleNamespace(
        name=None,
        url="http://API.Example.com:9/v1",
        model="mock-model",
        thinking_style="auto",
        results_csv=out_csv,
        results_envelope=None,
    )
    rows = [
        {"pass": True, "wall_seconds": 1.0, "prompt_tokens": 10, "completion_tokens": 5},
        {"pass": False, "wall_seconds": 1.0, "error": "TimeoutError: timed out"},
        {"pass": False, "wall_seconds": 1.0, "error": "HTTPError: context length exceeded"},
        {
            "pass": False,
            "wall_seconds": 1.0,
            "http_status": 429,
            "error": "RateLimitedError: no slot available",
        },
        {"pass": False, "wall_seconds": 1.0},
    ]
    _phase2_export(args, area="smoke", rows=rows, think=True)
    parsed = list(csv.DictReader(io.StringIO(out_csv.read_text())))
    assert len(parsed) == 5
    first = parsed[0]
    assert (
        first["outcome"],
        first["accepted_at_first_review"],
        first["review_rounds"],
        first["failure_reason"],
    ) == ("accepted", "yes", "0", "none")
    assert first["host"] == "api.example.com"  # lowercase hostname, no port
    assert parsed[1]["outcome"] == "failed" and parsed[1]["failure_reason"] == "other"
    assert parsed[2]["outcome"] == "failed" and parsed[2]["failure_reason"] == "context_out"
    assert (
        parsed[3]["outcome"] == "failed"
        and parsed[3]["failure_reason"] == "no_slot_or_router_error"
    )
    assert (
        parsed[4]["outcome"] == "rejected" and parsed[4]["failure_reason"] == "test_or_ci_failure"
    )
    for row in parsed:
        assert row["review_rounds"] == "0"
        assert row["accepted_at_first_review"] != "yes" or row["outcome"] == "accepted"


def test_cli_max_total_tokens_stops_run(mock_openai_server, tmp_path):
    """P2-2: --max-total-tokens is wired into BudgetTracker and enforced."""
    url, captured, _server = mock_openai_server
    # Each canned case costs prompt 10 + completion 5 = 15 tokens, so a cap
    # of 15 must stop cleanly before the second case starts.
    proc = _run_cli(
        "--areas",
        "smoke",
        "--url",
        url,
        "--model",
        "mock-model",
        "--timeout",
        "10",
        "--questions",
        "3",
        "--max-total-tokens",
        "15",
    )
    assert proc.returncode in (0, 1), proc.stderr
    posts = [c for c in captured if c["path"] == "/v1/chat/completions"]
    assert len(posts) == 1
    assert "token budget exhausted" in proc.stderr


def test_warn_phase2_scope_silent_without_flags():
    from fizbench.cli import _warn_phase2_scope

    buf = io.StringIO()
    old = sys.stderr
    sys.stderr = buf
    try:
        _warn_phase2_scope(SimpleNamespace(), "multi-area sweeps")
    finally:
        sys.stderr = old
    assert buf.getvalue() == ""
