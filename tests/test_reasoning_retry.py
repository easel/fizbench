"""Reasoning-cap retry: billing, budget and report provenance, all offline."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

from fizbench import cli, report, snapshot

FIRST = {
    "content": "",
    "finish_reason": "length",
    "wall_seconds": 3.0,
    "prompt_tokens": 100,
    "completion_tokens": 2048,
    "cached_read_tokens": 40,
    "reasoning_tokens": 2000,
}
RETRY = {
    "content": "    return 0",
    "finish_reason": "stop",
    "wall_seconds": 5.0,
    "prompt_tokens": 101,
    "completion_tokens": 3000,
    "cached_read_tokens": 90,
    "reasoning_tokens": 2500,
}


def _run_cli(tmp_path: Path, monkeypatch, *extra: str) -> tuple[list[int], dict]:
    caps: list[int] = []

    def fake_run_case(**kwargs):
        caps.append(kwargs["max_tokens"])
        reply = FIRST if kwargs["max_tokens"] == 2048 else RETRY
        return {"case_id": kwargs["case"]["id"], "http_status": 200, **reply}

    monkeypatch.setattr(cli, "run_case", fake_run_case)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "fizbench",
            "--area", "code",
            "--base-url", "http://127.0.0.1:1",
            "--model", "test-model",
            "--questions", "1",
            "--no-think",
            "--no-preflight",
            "--reasoning-max-tokens", "8192",
            "--json-out", str(tmp_path / "code.json"),
            "--results-csv", str(tmp_path / "rows.csv"),
            "--results-envelope", str(tmp_path / "envelope.json"),
            *extra,
        ],
    )  # fmt: skip
    cli.main()
    return caps, json.loads((tmp_path / "code.json").read_text())


def test_exports_bill_both_attempts(tmp_path: Path, monkeypatch) -> None:
    caps, payload = _run_cli(tmp_path, monkeypatch)
    assert caps == [2048, 8192]
    row = payload["rows"][0]
    assert (row["prompt_tokens"], row["completion_tokens"]) == (201, 5048)
    assert (row["cached_read_tokens"], row["wall_seconds"]) == (130, 8.0)
    assert row["first_attempt"]["cached_read_tokens"] == 40
    assert row["retry_attempt"]["completion_tokens"] == 3000
    assert payload["reasoning_tokens_total"] == 4500

    with (tmp_path / "rows.csv").open() as handle:
        csv_row = next(csv.DictReader(handle))
    assert csv_row["input_tokens"] == "201"
    assert csv_row["output_tokens"] == "5048"
    assert csv_row["cached_read_tokens"] == "130"

    envelope = (tmp_path / "envelope.json").read_text()
    for expected in ('"prompt_tokens": 201', '"completion_tokens": 5048', '"wall_seconds": 8.0'):
        assert expected in envelope


@pytest.mark.parametrize(
    ("budget", "expected_caps"),
    [("2100", [2048]), ("2148", [2048]), ("2149", [2048, 8192])],
)
def test_retry_respects_token_budget(
    tmp_path: Path, monkeypatch, budget: str, expected_caps: list[int]
) -> None:
    caps, payload = _run_cli(tmp_path, monkeypatch, "--max-total-tokens", budget)
    assert caps == expected_caps
    if len(expected_caps) == 1:
        assert payload["rows"][0]["retry_skipped"] == "budget"


def _area_file(path: Path, version: str | None, cap: int | None = None) -> Path:
    payload = {
        "area": "code",
        "model": path.stem,
        "rows": [{"case_id": "a", "pass": True, "content": "x"}],
    }
    if version:
        payload["grader_version"] = version
        payload["reasoning_max_tokens"] = cap
    path.write_text(json.dumps(payload))
    return path


def _compare(*paths: Path) -> str:
    return report.fmt_compare_md([(p.stem, *report.load_snapshot(p)) for p in paths])


def test_report_flags_legacy_and_mismatched_graders(tmp_path: Path) -> None:
    legacy = _area_file(tmp_path / "floor.json", None)
    old = _area_file(tmp_path / "old.json", "code=4")
    new = _area_file(tmp_path / "paid.json", "code=5", 8192)

    text = _compare(legacy, new)
    assert "no grader version" in text
    assert "not comparable" in text
    assert "once at 8192" in text
    assert "retry policy" in text
    assert "not comparable" in _compare(old, new)
    assert "⚠" not in _compare(new, _area_file(tmp_path / "other.json", "code=5", 8192))
    assert "no grader version" in report.fmt_summary_md("floor", report.load_snapshot(legacy)[0])


def test_snapshot_forwards_reasoning_cap(tmp_path: Path, monkeypatch) -> None:
    seen: dict = {}

    def fake_run_areas(*args, **kwargs):
        seen.update(kwargs)
        return [], True

    monkeypatch.setattr(snapshot, "_run_areas", fake_run_areas)
    snapshot.main(
        [
            "--level", "level1",
            "--url", "http://127.0.0.1:1",
            "--out-dir", str(tmp_path),
            "--reasoning-max-tokens", "8192",
        ]
    )  # fmt: skip
    assert seen["reasoning_max_tokens"] == 8192


@pytest.mark.parametrize("missing", ["first", "retry"])
def test_partial_usage_is_unknown_in_exports(tmp_path: Path, monkeypatch, missing: str) -> None:
    broken = FIRST if missing == "first" else RETRY
    for key in ("prompt_tokens", "completion_tokens", "cached_read_tokens"):
        monkeypatch.setitem(broken, key, None)
    _caps, payload = _run_cli(tmp_path, monkeypatch)
    row = payload["rows"][0]
    assert row["prompt_tokens"] is None and row["completion_tokens"] is None
    assert "completion_tokens" in row["usage_incomplete"]
    assert row["reasoning_tokens"] == 4500

    with (tmp_path / "rows.csv").open() as handle:
        csv_row = next(csv.DictReader(handle))
    assert (csv_row["input_tokens"], csv_row["output_tokens"]) == ("", "")
    assert '"completion_tokens": null' in (tmp_path / "envelope.json").read_text()
    stats = report.load_snapshot(tmp_path / "code.json")[0]
    cells = report.fmt_summary_md("run", stats).split("\n| code |")[1].split("|")
    assert cells[6].strip() == "unknown"  # tok/s


def test_budget_counts_reported_tokens_when_totals_are_unknown() -> None:
    row = {
        "prompt_tokens": None,
        "first_attempt": {"prompt_tokens": 100, "completion_tokens": 2048},
        "retry_attempt": {"prompt_tokens": None, "completion_tokens": None},
    }
    assert cli._known_tokens(row) == 2148


def test_report_shows_and_flags_decode_caps(tmp_path: Path) -> None:
    paths = []
    for name, cap in (("floor", 2048), ("paid", 8192)):
        path = _area_file(tmp_path / f"{name}.json", "code=6")
        path.write_text(json.dumps({**json.loads(path.read_text()), "max_tokens": cap}))
        paths.append(path)
    text = _compare(*paths)
    assert "decode cap: code runs differ (2048, 8192)" in text
    assert "| code=6 | 2048 | none |" in text
    assert "decode cap" not in _compare(paths[0], paths[0])
