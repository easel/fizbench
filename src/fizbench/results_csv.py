"""12-field ``result-schema.md`` CSV exporter (FEAT-008 / CONTRACT-003, Phase 2A).

Exports one row per dispatched job in the canonical RFC-4180 CSV shape::

    outcome,accepted_at_first_review,review_rounds,failure_reason,duration_min,\
input_tokens,cached_read_tokens,output_tokens,model,host,job_kind,pool_spent

An optional leading ``dispatch_id,date`` pair may be prepended on request.

Rules enforced here (see boss-bot memory ``result-schema.md``):

* Enum fields render only their exact allowed values; anything unknown or
  absent becomes an empty string.
* Explicit ``0`` integers stay ``"0"`` — distinct from empty (unmeasured).
* Only canonical fields are mapped: prompts, outputs, session transcripts,
  and any other payload content never reach the CSV.
"""

from __future__ import annotations

import csv
import io
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from typing import Any, TextIO

CSV_FIELDS: tuple[str, ...] = (
    "outcome",
    "accepted_at_first_review",
    "review_rounds",
    "failure_reason",
    "duration_min",
    "input_tokens",
    "cached_read_tokens",
    "output_tokens",
    "model",
    "host",
    "job_kind",
    "pool_spent",
)
#: Optional leading columns emitted only when explicitly requested.
LEADING_FIELDS: tuple[str, ...] = ("dispatch_id", "date")

OUTCOME_VALUES = frozenset({"accepted", "rejected", "abandoned", "failed"})
ACCEPTED_AT_FIRST_REVIEW_VALUES = frozenset({"yes", "no", "na"})
FAILURE_REASON_VALUES = frozenset(
    {
        "context_out",
        "timeout",
        "rate_limit",
        "no_slot_or_router_error",
        "stopped_without_edit",
        "wrong_result_at_review",
        "test_or_ci_failure",
        "other",
        "none",
    }
)
JOB_KIND_VALUES = frozenset({"work", "review"})

_FIELD_ENUMS: dict[str, frozenset[str]] = {
    "outcome": OUTCOME_VALUES,
    "accepted_at_first_review": ACCEPTED_AT_FIRST_REVIEW_VALUES,
    "failure_reason": FAILURE_REASON_VALUES,
    "job_kind": JOB_KIND_VALUES,
}
_INT_FIELDS = frozenset({"review_rounds", "input_tokens", "cached_read_tokens", "output_tokens"})
_FLOAT_FIELDS = frozenset({"duration_min", "pool_spent"})


@dataclass(frozen=True)
class ResultRow:
    """One normalized job-result row (the canonical 12 fields plus optional context)."""

    outcome: str | None = None
    accepted_at_first_review: str | None = None
    review_rounds: int | None = None
    failure_reason: str | None = None
    duration_min: float | None = None
    input_tokens: int | None = None
    cached_read_tokens: int | None = None
    output_tokens: int | None = None
    model: str | None = None
    host: str | None = None
    job_kind: str | None = None
    pool_spent: float | None = None
    # Context columns, emitted only with leading_fields=True.
    dispatch_id: str | None = None
    date: str | None = None


def _enum_cell(value: Any, allowed: frozenset[str]) -> str:
    """Exact-match enum rendering; unknown/absent -> ''."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped in allowed:
            return stripped
    return ""


def _int_cell(value: Any) -> str:
    """Non-negative int cell; explicit 0 stays '0', missing/invalid -> ''."""
    if value is None or isinstance(value, bool) or value == "":
        return ""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ""
    return str(n) if n >= 0 else ""


def _float_cell(value: Any) -> str:
    """Non-negative finite float cell; missing/invalid -> ''."""
    if value is None or isinstance(value, bool) or value == "":
        return ""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return ""
    if f != f or f < 0:  # NaN or negative
        return ""
    return str(int(f)) if f.is_integer() else repr(round(f, 3))


def _text_cell(value: Any) -> str:
    """Plain string cell (single line, whitespace-stripped)."""
    if value is None or isinstance(value, (bool, int, float)):
        return "" if value is None else str(value)
    return " ".join(str(value).split())


def as_result_row(row: Any) -> ResultRow:
    """Coerce a mapping or :class:`ResultRow` into a normalized ``ResultRow``."""
    if isinstance(row, ResultRow):
        return row
    if isinstance(row, Mapping):
        kwargs = {
            name: row.get(name)
            for name in (f.name for f in fields(ResultRow))
            if row.get(name) is not None
        }
        return ResultRow(**kwargs)
    raise TypeError(f"expected ResultRow or mapping, got {type(row).__name__}")


def row_to_cells(row: Any, *, leading_fields: bool = False) -> list[str]:
    """Render one row to its CSV cells (validated/enumerated per schema rules)."""
    rr = as_result_row(row)
    cells: list[str] = []
    if leading_fields:
        cells += [_text_cell(rr.dispatch_id), _text_cell(rr.date)]
    for name in CSV_FIELDS:
        value = getattr(rr, name)
        if name in _FIELD_ENUMS:
            cells.append(_enum_cell(value, _FIELD_ENUMS[name]))
        elif name in _INT_FIELDS:
            cells.append(_int_cell(value))
        elif name in _FLOAT_FIELDS:
            cells.append(_float_cell(value))
        else:
            cells.append(_text_cell(value))
    return cells


def records_to_csv(rows: Iterable[Any], *, leading_fields: bool = False) -> str:
    """Serialize rows to strict RFC-4180 CSV (CRLF line endings, minimal quoting)."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    header = (*LEADING_FIELDS, *CSV_FIELDS) if leading_fields else CSV_FIELDS
    writer.writerow(header)
    for row in rows:
        writer.writerow(row_to_cells(row, leading_fields=leading_fields))
    return buf.getvalue()


def write_results_csv(
    rows: Iterable[Any], dest: TextIO | str, *, leading_fields: bool = False
) -> int:
    """Write rows as CSV to a file path or text stream; returns the row count written."""
    text = records_to_csv(rows, leading_fields=leading_fields)
    count = sum(1 for line in text.splitlines()[1:] if line.strip())
    if isinstance(dest, (str, os.PathLike)):
        with open(dest, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
    else:
        dest.write(text)
    return count
