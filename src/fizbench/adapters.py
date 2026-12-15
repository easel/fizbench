"""Harness-agnostic agent-loop adapter contract (CONTRACT-003 §1, FEAT-008 Phase 2A).

Defines a stdlib-only protocol plus a subprocess JSONL runner for pluggable
external agent-loop runners: ``fizeau`` native ``fiz bench`` / ``cmd/benchscore``,
``herdr``, ``orca``, ``omnigent``, AGP, or any custom command. There is **zero**
coupling to legacy ``fizeau`` CLI agent wrappers — adapters only ever shell out
to a caller-supplied command, consume standardized JSONL event/result records
on stdout, and map terminal results into :class:`fizbench.results_csv.ResultRow`.

Standardized runner output (one JSON object per line)::

    {"type": "usage", "model": "...", "input_tokens": 120, "cached_read_tokens": 512,
     "output_tokens": 340, "reasoning_tokens": 64}          # zero or more
    {"type": "result", "passed": true, "duration_min": 4.25, "review_rounds": 0,
     "failure_reason": "none", "pool_spent": 0.12}          # exactly one, last

Timeouts and non-zero runner exits are fail-closed: the adapter raises
:class:`AdapterError` (or, via :func:`run_adapter_row`, yields a ``failed`` row)
rather than fabricating success telemetry.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from fizbench.results_csv import ResultRow

#: Harness identities accepted by CONTRACT-003 §1.
HARNESSES = ("direct", "fizeau-native", "agp", "herdr", "orca", "omnigent")

#: Infra-ish failure reasons a runner may report: these describe transport /
#: routing / context failures rather than a graded wrong answer, so they map
#: onto ``outcome=failed`` (result-schema.md enum), never ``rejected``.
INFRA_FAILURE_REASONS = frozenset(
    {"context_out", "no_slot_or_router_error", "stopped_without_edit"}
)


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """SIGKILL the child's whole process group so forked grandchildren die too.

    Mirrors :mod:`fizbench.areas.code_exec`: POSIX runs get a fresh session
    (:func:`subprocess.Popen` ``start_new_session``) and the entire group is
    killed; macOS can transiently report EPERM while the session leader exits,
    so the kill is retried once after a brief wait.
    """
    if os.name == "posix":
        try:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except PermissionError:
                # macOS can report EPERM while the session leader is exiting.
                proc.wait(timeout=0.1)
                os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        proc.kill()
    proc.wait()


class AdapterError(RuntimeError):
    """Fail-closed error: runner timeout, non-zero exit, or malformed output."""


@dataclass(frozen=True)
class AgentRequest:
    """One agent-loop evaluation request handed to an adapter."""

    model: str
    endpoint: str = ""
    harness: str = "direct"
    suite: str | None = None
    timeout_s: float | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TaskResult:
    """Normalized task result parsed from a runner's JSONL stream."""

    passed: bool
    duration_min: float | None = None
    review_rounds: int | None = None
    failure_reason: str | None = None
    input_tokens: int | None = None
    cached_read_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    pool_spent: float | None = None
    events: list[Mapping[str, Any]] = field(default_factory=list)


class AgentLoopAdapter(Protocol):
    """Pluggable adapter contract: one command/run per agent-loop request."""

    harness: str

    def run(self, request: AgentRequest) -> TaskResult: ...


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1", "pass", "passed"}
    return bool(value)


def parse_jsonl_lines(lines: Sequence[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Split JSONL output into usage events and the single terminal result record.

    Raises :class:`AdapterError` when no terminal ``result`` record is present.
    """
    events: list[dict[str, Any]] = []
    result: dict[str, Any] | None = None
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise AdapterError(f"runner emitted non-JSON line: {exc}") from exc
        if not isinstance(obj, dict):
            raise AdapterError("runner emitted a non-object JSON line")
        if obj.get("type") == "result":
            result = obj
        else:
            events.append(obj)
    if result is None:
        raise AdapterError("runner produced no terminal 'result' record")
    return events, result


def task_result_from_record(
    events: Sequence[Mapping[str, Any]], result: Mapping[str, Any]
) -> TaskResult:
    """Merge usage events plus terminal result into one normalized :class:`TaskResult`."""

    def _sum(field_name: str) -> int | None:
        total: int | None = None
        for ev in events:
            value = ev.get(field_name)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                total = value if total is None else total + value
        return total

    def _int_or_none(value: Any) -> int | None:
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
        return None

    return TaskResult(
        passed=_parse_bool(result.get("passed", False)),
        duration_min=result.get("duration_min")
        if isinstance(result.get("duration_min"), (int, float))
        else None,
        review_rounds=_int_or_none(result.get("review_rounds")),
        failure_reason=result.get("failure_reason")
        if isinstance(result.get("failure_reason"), str)
        else None,
        input_tokens=_sum("input_tokens"),
        cached_read_tokens=_sum("cached_read_tokens"),
        output_tokens=_sum("output_tokens"),
        reasoning_tokens=_sum("reasoning_tokens"),
        pool_spent=result.get("pool_spent")
        if isinstance(result.get("pool_spent"), (int, float))
        else None,
        events=list(events),
    )


def task_result_to_row(
    result: TaskResult,
    *,
    model: str,
    host: str,
    job_kind: str = "work",
    dispatch_id: str | None = None,
    date: str | None = None,
    fallback_failure_reason: str = "other",
) -> ResultRow:
    """Map a normalized task result into the 12-field CSV exporter row shape.

    ``passed=False`` fails closed onto ``outcome=rejected`` unless the runner
    reported an explicit infra-ish ``failure_reason`` (see
    :data:`INFRA_FAILURE_REASONS`, which promote the row onto
    ``outcome=failed``); missing values stay ``None`` (empty cells), never
    fabricated zeros.
    """
    if result.passed:
        outcome = "accepted"
        failure_reason = "none"
    else:
        outcome = "rejected"
        failure_reason = result.failure_reason or fallback_failure_reason
        if failure_reason in INFRA_FAILURE_REASONS:
            outcome = "failed"
    rounds = result.review_rounds if isinstance(result.review_rounds, int) else None
    # result-schema convention (same as the CLI phase 2 export): review jobs
    # never carry a first-review acceptance -> "na" regardless of outcome;
    # for work jobs an infra failure never reached review at all -> "na"; a
    # row that completed the round-trip but graded wrong was rejected at
    # review -> "no"; an accepted work job with zero recorded review rounds
    # was accepted at first review -> "yes", with > 0 rounds -> "no"; a
    # missing ``review_rounds`` stays "" (unknown), never fabricated.
    if job_kind == "review":
        accepted_first = "na"
    elif outcome == "failed":
        accepted_first = "na"
    elif outcome == "rejected":
        accepted_first = "no"
    elif rounds is None:
        accepted_first = ""
    else:
        accepted_first = "yes" if rounds == 0 else "no"
    return ResultRow(
        outcome=outcome,
        accepted_at_first_review=accepted_first,
        review_rounds=result.review_rounds,
        failure_reason=failure_reason,
        duration_min=result.duration_min,
        input_tokens=result.input_tokens,
        cached_read_tokens=result.cached_read_tokens,
        output_tokens=result.output_tokens,
        model=model,
        host=host,
        job_kind=job_kind,
        pool_spent=result.pool_spent,
        dispatch_id=dispatch_id,
        date=date,
    )


@dataclass
class SubprocessJsonlAdapter:
    """Runs a pluggable external command and consumes its JSONL stdout stream.

    ``build_command(request)`` maps an :class:`AgentRequest` to argv; the runner
    prints usage/result JSONL to stdout. Timeouts and non-zero exits raise
    :class:`AdapterError` (fail-closed).
    """

    build_command: Callable[[AgentRequest], Sequence[str]]
    harness: str = "custom"
    default_timeout_s: float = 300.0

    def __post_init__(self) -> None:
        if self.harness not in (*HARNESSES, "custom"):
            raise ValueError(
                f"unknown harness {self.harness!r}; expected one of {HARNESSES} or 'custom'"
            )

    def run(self, request: AgentRequest) -> TaskResult:
        argv = [str(part) for part in self.build_command(request)]
        timeout = request.timeout_s if request.timeout_s is not None else self.default_timeout_s
        started = time.monotonic()
        try:
            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=os.name == "posix",
            )
        except FileNotFoundError as exc:
            raise AdapterError(f"harness binary not found: {argv[0]}") from exc
        try:
            stdout, _stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            # Kill the WHOLE process group (start_new_session above) so a
            # runner's forked grandchildren cannot outlive the timeout.
            _kill_process_tree(proc)
            raise AdapterError(f"harness timed out after {timeout}s") from exc
        if proc.returncode != 0:
            raise AdapterError(f"harness exited non-zero ({proc.returncode})")
        elapsed_min = max((time.monotonic() - started) / 60.0, 0.0)
        events, record = parse_jsonl_lines(stdout.splitlines())
        result = task_result_from_record(events, record)
        if result.duration_min is None:
            result = TaskResult(**{**vars(result), "duration_min": round(elapsed_min, 3)})
        return result


def run_adapter_row(
    adapter: AgentLoopAdapter,
    request: AgentRequest,
    *,
    host: str,
    job_kind: str = "work",
    dispatch_id: str | None = None,
    date: str | None = None,
) -> ResultRow:
    """Run one adapter request, failing closed into a ``failed`` result row on errors."""
    model = request.model
    try:
        result = adapter.run(request)
    except AdapterError:
        return ResultRow(
            outcome="failed",
            accepted_at_first_review="na",
            failure_reason="other",
            model=model,
            host=host,
            job_kind=job_kind,
            dispatch_id=dispatch_id,
            date=date,
        )
    return task_result_to_row(
        result, model=model, host=host, job_kind=job_kind, dispatch_id=dispatch_id, date=date
    )
