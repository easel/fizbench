"""Tiered run profiles, budget guards, and resumable JSONL checkpoints (Phase 2B).

Implements FEAT-008 Phase 3 groundwork inside fizbench:

* **Profiles** — ``quick`` (fast PR gates) vs ``full`` (release / model
  calibration) tiered presets that bound per-area case counts and pick the
  ``longctx`` tier. Explicit CLI flags always win over profile defaults.
* **BudgetTracker** — optional wall-clock / case-count / total-token caps
  that stop a run cleanly *before* starting a new case once any cap is
  exceeded, preserving the partial results collected so far.
* **Checkpoints** — an append-only JSONL cache keyed by ``(area, case_id)``
  so an interrupted run resumed with ``--resume <path>`` skips finished
  cases instead of re-paying for them. Checkpoint rows carry only
  identifiers + telemetry — never prompts, outputs, or session text.

Stdlib-only by contract (see ``pyproject.toml`` ``dependencies = []``).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TextIO

from fizbench.envelope import sanitize_record

__all__ = [
    "Profile",
    "PROFILES",
    "get_profile",
    "resolve_case_selection",
    "BudgetTracker",
    "checkpoint_key",
    "load_completed_keys",
    "load_checkpoint_rows",
    "append_checkpoint_row",
]

#: Fields carried in checkpoint / summary rows. Prompt/output/session text
#: never belongs here (CONTRACT-003 §2 content-free rule).
CHECKPOINT_FIELDS: tuple[str, ...] = (
    "area",
    "case_id",
    "model",
    "pass",
    "wall_seconds",
    "prompt_tokens",
    "completion_tokens",
    "cached_read_tokens",
    "reasoning_tokens",
    "timestamp",
)

#: Optional payload key on a checkpoint row holding the sanitized, content-free
#: result record for the case, so a resumed run can export the COMPLETE run
#: (pass rate / CSV / envelope) instead of only the newly-run slice.
CHECKPOINT_RECORD_FIELD = "record"


@dataclass(frozen=True)
class Profile:
    """A named cost/runtime tier.

    Attributes:
        name: ``"quick"`` or ``"full"``.
        questions: Cap applied to per-area case selection when the operator
            did not pass ``--questions`` (``None`` = unbounded).
        longctx_tier: Default ``longctx`` tier when ``--longctx-tier`` was
            left at its default — ``"quick"`` (32k/64k) or ``"full"``
            (32k–256k).
    """

    name: str
    questions: int | None
    longctx_tier: str


#: quick = fast PR-gate smoke coverage; full = release/calibration coverage.
PROFILES: dict[str, Profile] = {
    "quick": Profile(name="quick", questions=10, longctx_tier="quick"),
    "full": Profile(name="full", questions=None, longctx_tier="full"),
}


def get_profile(name: str) -> Profile:
    """Return the :class:`Profile` for ``name``; unknown names raise ValueError."""
    try:
        return PROFILES[name]
    except KeyError:
        raise ValueError(f"unknown profile {name!r}; expected one of {sorted(PROFILES)}") from None


def resolve_case_selection(
    *,
    profile: str | None,
    questions: int | None,
    longctx_tier: str | None,
) -> tuple[int | None, str]:
    """Apply profile defaults where explicit CLI flags are absent.

    Returns ``(questions, longctx_tier)``. An explicit ``--questions`` beats
    the profile cap; ``longctx_tier`` resolves to ``None``-input → profile
    default → ``"full"`` (the historical CLI default).
    """
    prof = get_profile(profile) if profile else None
    if questions is None and prof is not None:
        questions = prof.questions
    if longctx_tier is None:
        longctx_tier = prof.longctx_tier if prof is not None else "full"
    return questions, longctx_tier


class BudgetTracker:
    """Optional run-budget guard: wall seconds, case count, and token totals.

    Call :meth:`allow_case` before each case starts; once any configured cap
    is exhausted it returns ``False`` forever after (with :attr:`reason`
    set), letting the caller stop cleanly while keeping already-collected
    partial results. Record each finished case with :meth:`note_case`.

    All knobs are optional (``None`` = unlimited). ``clock`` is injectable
    for deterministic tests.
    """

    def __init__(
        self,
        *,
        max_wall_seconds: float | None = None,
        max_cases: int | None = None,
        max_total_tokens: int | None = None,
        clock: Any = time.monotonic,
    ) -> None:
        if max_wall_seconds is not None and max_wall_seconds <= 0:
            raise ValueError("max_wall_seconds must be > 0")
        if max_cases is not None and max_cases < 0:
            raise ValueError("max_cases must be >= 0")
        if max_total_tokens is not None and max_total_tokens < 0:
            raise ValueError("max_total_tokens must be >= 0")
        self.max_wall_seconds = max_wall_seconds
        self.max_cases = max_cases
        self.max_total_tokens = max_total_tokens
        self._clock = clock
        self._started_at = clock()
        self.cases_run = 0
        self.total_tokens = 0
        self.recorded_wall_seconds = 0.0
        self.reason: str | None = None

    @property
    def elapsed_seconds(self) -> float:
        """Wall seconds since construction (monotonic clock)."""
        return max(0.0, self._clock() - self._started_at)

    def _exhaustion_reason(self) -> str | None:
        if self.max_wall_seconds is not None and self.elapsed_seconds >= self.max_wall_seconds:
            return (
                f"wall budget exhausted ({self.elapsed_seconds:.1f}s >= {self.max_wall_seconds:g}s)"
            )
        if self.max_cases is not None and self.cases_run >= self.max_cases:
            return f"case budget exhausted ({self.cases_run} >= {self.max_cases})"
        if self.max_total_tokens is not None and self.total_tokens >= self.max_total_tokens:
            return f"token budget exhausted ({self.total_tokens} >= {self.max_total_tokens})"
        return None

    def allow_case(self) -> bool:
        """True when another case may start; False (sticky) once a cap is hit."""
        if self.reason is not None:
            return False
        reason = self._exhaustion_reason()
        if reason is not None:
            self.reason = reason
            return False
        return True

    def allow_retry(self, *, tokens: int) -> bool:
        """True when the current case may spend another request.

        ``tokens`` is what the case has used and not yet recorded. The case
        itself is already admitted, so the case cap does not apply.
        """
        if self.max_wall_seconds is not None and self.elapsed_seconds >= self.max_wall_seconds:
            return False
        return self.max_total_tokens is None or self.total_tokens + tokens < self.max_total_tokens

    def note_case(self, *, wall_seconds: float | None = None, tokens: int | None = None) -> None:
        """Record one finished case (partial-results bookkeeping)."""
        self.cases_run += 1
        if wall_seconds is not None:
            self.recorded_wall_seconds += float(wall_seconds)
        if tokens is not None:
            self.total_tokens += int(tokens)

    def snapshot(self) -> dict[str, Any]:
        """Telemetry-only summary of budget state (no content fields)."""
        return {
            "cases_run": self.cases_run,
            "total_tokens": self.total_tokens,
            "recorded_wall_seconds": round(self.recorded_wall_seconds, 3),
            "elapsed_seconds": round(self.elapsed_seconds, 3),
            "stopped_reason": self.reason,
            "max_wall_seconds": self.max_wall_seconds,
            "max_cases": self.max_cases,
            "max_total_tokens": self.max_total_tokens,
        }


def checkpoint_key(area: str, case_id: str) -> tuple[str, str]:
    """The canonical resume key: ``(area, case_id)``."""
    return (str(area), str(case_id))


def load_completed_keys(path: str | os.PathLike[str]) -> set[tuple[str, str]]:
    """Read a checkpoint JSONL file into the set of completed ``(area, case_id)``.

    Missing file → empty set. Malformed lines and rows without a usable
    ``area``/``case_id`` pair are skipped silently so a partially-written
    last line (crash mid-append) never blocks a resume.
    """
    p = os.fspath(path)
    done: set[tuple[str, str]] = set()
    if not os.path.exists(p):
        return done
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, Mapping):
                continue
            area, case_id = row.get("area"), row.get("case_id")
            if isinstance(area, str) and isinstance(case_id, str) and area and case_id:
                done.add((area, case_id))
    return done


def load_checkpoint_rows(path: str | os.PathLike[str]) -> dict[tuple[str, str], dict[str, Any]]:
    """Read a checkpoint JSONL file into ``{(area, case_id): record}``.

    Only rows carrying a :data:`CHECKPOINT_RECORD_FIELD` payload contribute;
    older checkpoints (and malformed lines) are skipped silently, mirroring
    :func:`load_completed_keys`, so callers can fall back to plain skip
    accounting when no record was stored.
    """
    p = os.fspath(path)
    out: dict[tuple[str, str], dict[str, Any]] = {}
    if not os.path.exists(p):
        return out
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, Mapping):
                continue
            area, case_id = row.get("area"), row.get("case_id")
            record = row.get(CHECKPOINT_RECORD_FIELD)
            if (
                isinstance(area, str)
                and isinstance(case_id, str)
                and area
                and case_id
                and isinstance(record, Mapping)
            ):
                out[(area, case_id)] = dict(record)
    return out


def append_checkpoint_row(
    path: str | os.PathLike[str],
    row: Mapping[str, Any],
    *,
    dest: TextIO | None = None,
) -> dict[str, Any]:
    """Append one compact checkpoint row (JSONL) and return the row written.

    Only :data:`CHECKPOINT_FIELDS` are kept; everything else (prompts,
    outputs, raw responses, sessions) is dropped per CONTRACT-003 §2. When
    ``dest`` is given the line is written to that text stream instead of
    reopening the file (useful for buffered/batched appends); the file at
    ``path`` is created on first append otherwise.
    """
    area = row.get("area")
    case_id = row.get("case_id")
    if not isinstance(area, str) or not isinstance(case_id, str) or not area or not case_id:
        raise ValueError("checkpoint row needs string 'area' and 'case_id'")
    out: dict[str, Any] = {}
    for name in CHECKPOINT_FIELDS:
        value = row.get(name)
        if name == "timestamp":
            value = value or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        out[name] = value
    record = row.get(CHECKPOINT_RECORD_FIELD)
    if isinstance(record, Mapping):
        # Content-free result payload so resumes export the complete run;
        # scrubbed through the CONTRACT-003 §2 allowlist like envelopes.
        out[CHECKPOINT_RECORD_FIELD] = sanitize_record(record)
    line = json.dumps(out, ensure_ascii=False, sort_keys=False)
    if dest is not None:
        dest.write(line + "\n")
    else:
        parent = os.path.dirname(os.fspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    return out
