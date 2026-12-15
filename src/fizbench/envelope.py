"""CONTRACT-003 §2 JSON envelope + ``fizeau`` ``cmd/benchscore`` export (Phase 2B).

Serializes the versioned result envelope::

    {"schema_version": "result-schema/v1", "run_id": ..., "harness": ...,
     "timestamp": ..., "records": [ ... ]}

with **zero prompt / output / session text** — record payloads are filtered
through a strict content-free allowlist derived from the 12-field
``result-schema.md`` shape (CONTRACT-003 §2). Missing telemetry serializes
as ``null``, never ``0``.

Also emits one JSONL record per line compatible with ``fizeau``'s stable
``cmd/benchscore -tasks-jsonl <path>`` ingest::

    {"task_id": ..., "model": ..., "passed": bool, "duration_ms": int,
     "prompt_tokens": int|null, "completion_tokens": int|null,
     "cached_read_tokens": int|null, "reasoning_tokens": int|null,
     "failure_reason": str|null}

Stdlib-only; no legacy ``fizeau`` CLI wrapper imports or invocation.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable, Mapping
from typing import Any, TextIO

__all__ = [
    "SCHEMA_VERSION",
    "HARNESS_VALUES",
    "TASKS_JSONL_FIELDS",
    "sanitize_record",
    "build_envelope",
    "serialize_envelope",
    "write_envelope",
    "row_to_tasks_jsonl_record",
    "write_tasks_jsonl",
]

#: Canonical schema identifier (CONTRACT-003 §2, field 1).
SCHEMA_VERSION = "result-schema/v1"

#: Allowed producer identities (CONTRACT-003 §2, field 4).
HARNESS_VALUES = frozenset({"fizbench", "fizeau-native", "agp", "herdr", "orca", "omnigent"})

#: Field order for ``cmd/benchscore -tasks-jsonl`` records.
TASKS_JSONL_FIELDS: tuple[str, ...] = (
    "task_id",
    "model",
    "passed",
    "duration_ms",
    "prompt_tokens",
    "completion_tokens",
    "cached_read_tokens",
    "reasoning_tokens",
    "failure_reason",
)

# Keys whose values may carry prompt / output / session / raw-response text
# and must therefore NEVER reach an exported record (CONTRACT-003 §2 rule).
_CONTENT_KEYS = frozenset(
    {
        "_response",
        "response",
        "raw_response",
        "prompt",
        "prompts",
        "messages",
        "output",
        "outputs",
        "text",
        "content",
        "answer_raw",
        "transcript",
        "session",
        "turns",
        "iterations",
        "tool_calls",
    }
)

# Reasoning-trace keys carried by raw run_case rows (``msg.get("reasoning")``
# etc.). ``build_envelope`` scrubs these too. They deliberately live OUTSIDE
# ``_CONTENT_KEYS`` because ``calibrate.py`` reuses that set as its
# forbidden-field check, where "reasoning" is a legitimate benchmark-axis
# name rather than content (calibrate hardening is Fix Slice R1B).
_REASONING_TRACES = frozenset({"reasoning_content", "reasoning", "thinking"})

#: Full scrub set applied by :func:`_scrub` / :func:`sanitize_record`.
_SCRUB_KEYS = _CONTENT_KEYS | _REASONING_TRACES


def _scrub(value: Any) -> Any:
    """Recursively drop content keys from mappings / lists."""
    if isinstance(value, Mapping):
        return {k: _scrub(v) for k, v in value.items() if k not in _SCRUB_KEYS}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def sanitize_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """Return a content-free copy of ``record`` (drops prompts/outputs/sessions)."""
    if not isinstance(record, Mapping):
        raise TypeError(f"expected mapping record, got {type(record).__name__}")
    return _scrub(dict(record))


def build_envelope(
    records: Iterable[Mapping[str, Any]],
    *,
    run_id: str,
    harness: str = "fizbench",
    harness_version: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Build the versioned CONTRACT-003 §2 envelope around sanitized records."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a non-empty string")
    if harness not in HARNESS_VALUES:
        raise ValueError(f"harness must be one of {sorted(HARNESS_VALUES)}")
    ts = timestamp or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    out_records: list[dict[str, Any]] = []
    for record in records:
        rec = sanitize_record(record)
        # CONTRACT-003 §2 field 5: per-record harness_version defaults to the
        # envelope-level value when the caller did not stamp it explicitly.
        if harness_version is not None and not rec.get("harness_version"):
            rec["harness_version"] = harness_version
        out_records.append(rec)
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id.strip(),
        "harness": harness,
        "harness_version": harness_version,
        "timestamp": ts,
        "records": out_records,
    }


def serialize_envelope(envelope: Mapping[str, Any]) -> str:
    """Serialize an envelope built by :func:`build_envelope` to compact JSON text."""
    return json.dumps(envelope, ensure_ascii=False, sort_keys=False)


def write_envelope(envelope: Mapping[str, Any], dest: TextIO | str | os.PathLike[str]) -> int:
    """Write the envelope JSON to a file path or text stream; returns record count."""
    text = serialize_envelope(envelope)
    if isinstance(dest, (str, os.PathLike)):
        p = os.fspath(dest)
        parent = os.path.dirname(p)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        dest.write(text + "\n")
    return len(envelope.get("records") or [])


def _ms_from_seconds(value: Any) -> int | None:
    try:
        secs = float(value)
    except (TypeError, ValueError):
        return None
    if secs != secs or secs < 0:  # NaN / negative
        return None
    return round(secs * 1000)


def _opt_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def row_to_tasks_jsonl_record(
    row: Mapping[str, Any],
    *,
    task_id: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Map one benchmark result row to a ``cmd/benchscore -tasks-jsonl`` record.

    ``passed`` is coerced to bool; missing timings/tokens stay ``None``
    (serialized as JSON ``null``) so "unreported" never masquerades as a
    measured zero. ``failure_reason`` mirrors the row when present.
    """
    if not isinstance(row, Mapping):
        raise TypeError(f"expected mapping row, got {type(row).__name__}")
    cid = task_id or row.get("case_id") or row.get("id") or row.get("task_id")
    if not isinstance(cid, str) or not cid:
        raise ValueError("row lacks a usable case/task id for task_id")
    mdel = row.get("model")
    out_model = (
        model if isinstance(model, str) and model else (mdel if isinstance(mdel, str) else None)
    )
    passed = bool(row.get("pass"))
    failure = row.get("failure_reason") or row.get("error_kind")
    if passed:
        failure = None
    elif not isinstance(failure, str) or not failure:
        failure = "failed"
    return {
        "task_id": cid,
        "model": out_model,
        "passed": passed,
        "duration_ms": _ms_from_seconds(row.get("wall_seconds")),
        "prompt_tokens": _opt_int(row.get("prompt_tokens")),
        "completion_tokens": _opt_int(row.get("completion_tokens")),
        "cached_read_tokens": _opt_int(row.get("cached_read_tokens")),
        "reasoning_tokens": _opt_int(row.get("reasoning_tokens")),
        "failure_reason": failure,
    }


def write_tasks_jsonl(
    rows: Iterable[Mapping[str, Any]],
    dest: TextIO | str | os.PathLike[str],
    *,
    task_ids: Mapping[str, str] | None = None,
    model: str | None = None,
) -> int:
    """Write rows as ``-tasks-jsonl`` JSONL; returns the record count written."""
    lines: list[str] = []
    for row in rows:
        tid = None
        if task_ids:
            cid = row.get("case_id") or row.get("id")
            if isinstance(cid, str):
                tid = task_ids.get(cid)
        rec = row_to_tasks_jsonl_record(row, task_id=tid, model=model)
        lines.append(json.dumps(rec, ensure_ascii=False, sort_keys=False))
    text = "\n".join(lines) + ("\n" if lines else "")
    if isinstance(dest, (str, os.PathLike)):
        p = os.fspath(dest)
        parent = os.path.dirname(p)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        dest.write(text)
    return len(lines)
