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
    clock.advance(6.0)
    assert tracker.allow_case()  # exactly at cap → still allowed
    tracker.note_case(wall_seconds=1.0)
    clock.advance(5.0)
    assert not tracker.allow_case()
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
