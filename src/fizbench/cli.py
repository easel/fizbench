"""Command-line entry point: ``fizbench --area X --url Y --model Z``.

Minimal dispatcher around fizbench.runner — exposes parallelism,
forge / agent areas, sampling-from-card, and per-area max_tokens
defaults so external users can `pip install fizbench` and benchmark
any OpenAI-compatible endpoint.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fizbench import __version__
from fizbench._display import format_row
from fizbench._preflight import (
    _preflight,
    list_models,
    resolve_endpoint_max_ctx,
    resolve_model,  # noqa: F401  re-exported for back-compat (tests import from cli)
)
from fizbench._thinking import verify_thinking_control
from fizbench._urls import normalize_base_url
from fizbench.areas import (
    agent,
    agent_recorded,
    ds4_eval,
    gsm8k,
    hellaswag,
    humaneval,
    longctx,
    smoke,
    truthfulqa_mc1,
)
from fizbench.envelope import SCHEMA_VERSION, build_envelope, write_envelope
from fizbench.model_cards import (
    card_is_thinking_capable,
    card_sampling,
    normalize_model_card_stem,
    resolve_card,
)
from fizbench.profiles import (
    BudgetTracker,
    append_checkpoint_row,
    checkpoint_key,
    get_profile,
    load_checkpoint_rows,
    load_completed_keys,
    resolve_case_selection,
)
from fizbench.results_csv import write_results_csv
from fizbench.runner import run_case

_AUTH_ENV_EMPTY_MSG = "--auth-env {name}: env var is empty or unset"


class _AuthEnvEmpty(Exception):
    """Raised by :func:`_resolve_auth_header` when an --auth-env var is empty.

    Carries the formatted, user-facing message so each call site can route it
    through its own error path (``ap.error`` vs ``print + return 2``).
    """


_CODING_AREAS = ("code", "code-exec")


def _grader_version(area: str) -> str | None:
    """Grader tag recorded with coding results, matching ``regrade``'s form."""
    if area in _CODING_AREAS:
        return f"{area}={humaneval.GRADER_VERSION}"
    return None


_ATTEMPT_USAGE_KEYS = (
    "wall_seconds",
    "prompt_tokens",
    "completion_tokens",
    "cached_read_tokens",
    "reasoning_tokens",
)


def _run_case_with_reasoning_cap(
    runner: Callable[..., dict[str, Any]],
    area: str,
    reasoning_max_tokens: int | None,
    *,
    tracker: BudgetTracker | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """``run_case``, retried once at a higher cap on hosts that ignore think-off.

    The retry applies only to a coding case in think-off mode that was cut off
    by the token cap after reasoning (or before emitting any answer), and only
    while ``tracker``'s budget allows another request. A retried row's usage and
    wall time are the totals of both requests, so every export bills both;
    ``first_attempt`` and ``retry_attempt`` keep them apart.
    """
    row = runner(**kwargs)
    if (
        reasoning_max_tokens is None
        or area not in _CODING_AREAS
        or kwargs["think"]
        or reasoning_max_tokens <= kwargs["max_tokens"]
    ):
        return row
    row["max_tokens"] = kwargs["max_tokens"]
    row["max_tokens_escalated"] = False
    reasoned = bool(row.get("reasoning_tokens") or row.get("reasoning_content"))
    if row.get("finish_reason") not in ("length", "max_tokens") or not (
        reasoned or not (row.get("content") or "").strip()
    ):
        return row
    used = (row.get("prompt_tokens") or 0) + (row.get("completion_tokens") or 0)
    if tracker is not None and not tracker.allow_retry(tokens=used):
        row["retry_skipped"] = "budget"
        return row
    retry = runner(**{**kwargs, "max_tokens": reasoning_max_tokens})
    retry["max_tokens"] = reasoning_max_tokens
    retry["max_tokens_escalated"] = True
    retry["first_attempt"] = {
        key: row.get(key) for key in ("max_tokens", "finish_reason", *_ATTEMPT_USAGE_KEYS)
    }
    retry["retry_attempt"] = {key: retry.get(key) for key in _ATTEMPT_USAGE_KEYS}
    # A total is known only when both attempts reported it; the per-attempt
    # figures above keep whatever was reported.
    incomplete = []
    for key in _ATTEMPT_USAGE_KEYS:
        values = (row.get(key), retry.get(key))
        retry[key] = None if None in values else sum(values)
        if None in values:
            incomplete.append(key)
    if incomplete:
        retry["usage_incomplete"] = incomplete
    return retry


def _known_tokens(row: dict[str, Any]) -> int:
    """Tokens the row is known to have used, for the budget (a lower bound)."""
    attempts = [row[k] for k in ("first_attempt", "retry_attempt") if k in row] or [row]
    return sum((a.get("prompt_tokens") or 0) + (a.get("completion_tokens") or 0) for a in attempts)


def _resolve_auth_header(args, *, on_empty: str = "error") -> str:
    """Build the ``Bearer <token>`` auth header from ``args.auth_env``.

    Returns ``""`` when ``--auth-env`` is unset. When it is set but the env var
    is empty:

    * ``on_empty="error"`` raises :class:`_AuthEnvEmpty` with a ready-made
      message (caller decides how to surface it / which exit code to use).
    * ``on_empty="ignore"`` tolerates the empty value and returns ``""`` (used
      by read-only probes like --list-models / preflight).
    """
    if not args.auth_env:
        return ""
    token = os.environ.get(args.auth_env, "")
    if not token:
        if on_empty == "ignore":
            return ""
        raise _AuthEnvEmpty(_AUTH_ENV_EMPTY_MSG.format(name=args.auth_env))
    return f"Bearer {token}"


_TERSE_DROP_KEYS = frozenset({"_response", "_thinking_injection"})


def _terse_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip the heavy per-row keys (raw ``_response`` blob, repeated
    ``_thinking_injection`` echo) before serializing to JSON-out, keeping
    file size sane. Returns fresh dicts; inputs are not mutated."""
    return [{k: v for k, v in r.items() if k not in _TERSE_DROP_KEYS} for r in rows]


def _write_area_json(
    out_path: Path,
    *,
    area: str,
    url: str,
    model: str,
    summary: dict[str, Any],
    rows: list[dict[str, Any]],
) -> None:
    """Write the standard ``**summary``-style per-area JSON envelope.

    Used by areas (forge, agent_recorded) whose summary dict is spliced
    in wholesale; areas with a fixed-key envelope build theirs inline.
    """
    out_path.write_text(
        json.dumps(
            {
                "fizbench_version": __version__,
                "area": area,
                "url": url,
                "model": model,
                **summary,
                "rows": rows,
            },
            indent=2,
            default=str,
        )
    )


def _endpoint_host(url: str) -> str:
    """Execution host per ``result-schema.md``: lowercased hostname, no port.

    URL inputs go through :func:`urllib.parse.urlparse` (so IPv6 brackets and
    ports are stripped); anything else falls back to the lowercased authority /
    whole string, whitespace-trimmed.
    """
    cleaned = url.strip()
    if "://" in cleaned:
        parsed = urlparse(cleaned)
        if parsed.hostname:
            return parsed.hostname.lower()
        return cleaned.split("://", 1)[1].split("/", 1)[0].lower()
    return cleaned.lower()


# error substrings (lowercased) naming a model-side grading miss rather than
# an infrastructure fault — item 152 sol S1 / F3. The vendored forge_eval
# validators and scenario runner surface these as ``error_type`` strings /
# exception names on rows whose last HTTP round-trip completed with 200.
_MODEL_SIDE_GRADING_MARKERS: tuple[str, ...] = (
    "missingexpectedtoolcalls",
    "finalanswermissing",
    "maxturnsexceeded",
    "toolargparseerror",
    "verificationfailed",
    "maxiterationserror",
    "stepenforcementerror",
    "prerequisiteerror",
    "workflowcancellederror",
    "toolexecutionerror",
    "toolresolutionerror",
)

_TRANSPORT_EXCEPTION_PREFIXES: tuple[str, ...] = (
    "TimeoutError",
    "URLError",
    "ConnectionError",
    "OSError",
    "ConnectionRefusedError",
    "ConnectionResetError",
    "BrokenPipeError",
    "SSLError",
)


def _infer_failure_origin(row: dict[str, Any]) -> str:
    """Classify a failed row as infrastructure vs model-side grading."""
    status = row.get("http_status")
    if isinstance(status, int) and status != 200:
        return "infra"

    explicit = row.get("failure_origin")
    if explicit in ("infra", "grading"):
        return explicit

    err = str(row.get("error") or "")
    err_lower = err.lower()
    err_compact = err_lower.replace("_", "").replace(" ", "")
    if err:
        exc_name = err.split(":", 1)[0].strip()
        if exc_name in _TRANSPORT_EXCEPTION_PREFIXES:
            return "infra"

    if "context" in err_lower or "too long" in err_lower or "max_ctx" in err_lower:
        return "infra"

    if any(m in err_compact for m in _MODEL_SIDE_GRADING_MARKERS):
        return "grading"

    if isinstance(status, int) and status == 200:
        return "grading"

    if not err:
        return "grading"
    if (
        isinstance(status, int)
        and status >= 500
        or "rate limit" in err_lower
        or "429" in err_lower
        or "no slot" in err_lower
        or "slot" in err_lower
        or "router" in err_lower
        or "capacity" in err_lower
    ):
        return "infra"
    return "infra"


def _classify_infra_failure(row: dict[str, Any]) -> tuple[str, str]:
    """Map infra failures to the seven canonical ``failure_reason`` enum values."""
    err = str(row.get("error") or "").lower()
    status = row.get("http_status")
    if status == 429 or (isinstance(status, int) and 500 <= status <= 599):
        return "failed", "no_slot_or_router_error"
    if isinstance(status, int) and status in (401, 402, 403):
        return "failed", "other"
    if row.get("context_overflow") or ("context" in err or "too long" in err or "max_ctx" in err):
        return "failed", "context_out"
    if (
        isinstance(status, int)
        and status >= 500
        or "rate limit" in err
        or "429" in err
        or "no slot" in err
        or "slot" in err
        or "router" in err
        or "capacity" in err
    ):
        return "failed", "no_slot_or_router_error"
    return "failed", "other"


def _classify_phase2_failure(row: dict[str, Any]) -> tuple[str, str]:
    """Split a failed row into ``(outcome, failure_reason)`` per result-schema.

    Infra-ish failures (transport errors, context exhaustion, router/slot
    problems) map onto ``outcome=failed`` with a mapped infra reason; a row
    that completed the HTTP round-trip but graded wrong stays
    ``outcome=rejected`` / ``test_or_ci_failure``.
    """
    origin = _infer_failure_origin(row)
    if origin == "grading":
        return "rejected", "test_or_ci_failure"
    return _classify_infra_failure(row)


def _resolved_thinking_style(rows: list[dict[str, Any]], requested: str) -> str:
    """Resolved wire style(s) on rows, else the request itself.

    Every real row carries the resolved style. When rows disagree, emit
    ``"mixed"`` so native summaries and envelopes never mask differing inputs
    behind the first row or an unresolved ``auto`` request.
    """
    styles: set[str] = set()
    for r in rows:
        s = r.get("thinking_style")
        if isinstance(s, str) and s:
            styles.add(s)
    if not styles:
        return requested
    if len(styles) == 1:
        return next(iter(styles))
    return "mixed"


def _phase2_export(
    args: argparse.Namespace,
    *,
    area: str,
    rows: list[dict[str, Any]],
    think: bool,
) -> None:
    """Write ``--results-csv`` / ``--results-envelope`` outputs for one run.

    The CSV carries the canonical 12-field ``result-schema.md`` shape via
    :mod:`fizbench.results_csv`; the JSON envelope is the versioned
    CONTRACT-003 §2 export (content-free records, null-not-zero telemetry).
    Neither file ever receives prompt / output / session text.
    """
    scored = [r for r in rows if not longctx.is_skipped_ctx_limit_row(r)]
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    requested_style = getattr(args, "thinking_style", "auto")
    run_id = f"{args.name or _endpoint_host(args.url)}-{area}-{ts}"
    csv_rows: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    for r in scored:
        passed = bool(r.get("pass"))
        wall = float(r.get("wall_seconds") or 0.0)
        ttft = r.get("ttft_seconds")
        # result-schema.md review-rounds rule: an automated bench pass has no
        # human review rounds, so ``accepted_at_first_review="yes"`` is only
        # valid together with ``review_rounds == 0``.
        if passed:
            outcome, failure_reason = "accepted", "none"
            accepted_first = "yes"
            review_rounds = 0
        else:
            outcome, failure_reason = _classify_phase2_failure(r)
            # result-schema convention (same as adapters.run_adapter_row):
            # an infra failure never reached review at all -> "na"; a row
            # that completed the round-trip but graded wrong was rejected
            # at review -> "no".
            accepted_first = "na" if outcome == "failed" else "no"
            review_rounds = 0
        csv_rows.append(
            {
                "outcome": outcome,
                "accepted_at_first_review": accepted_first,
                "review_rounds": review_rounds,
                "failure_reason": failure_reason,
                "duration_min": round(wall / 60.0, 3),
                "input_tokens": r.get("prompt_tokens"),
                "cached_read_tokens": r.get("cached_read_tokens"),
                "output_tokens": r.get("completion_tokens"),
                "model": args.model,
                "host": _endpoint_host(args.url),
                "job_kind": "work",
                "pool_spent": None,
            }
        )
        row_style = r.get("thinking_style")
        if not isinstance(row_style, str) or not row_style:
            row_style = requested_style
        records.append(
            {
                "schema_version": SCHEMA_VERSION,
                "run_id": run_id,
                "timestamp": ts,
                "harness": "fizbench",
                "harness_version": __version__,
                "area": area,
                "model": args.model,
                "endpoint": args.url,
                "score": {"passed": int(passed), "total": 1, "pass_rate": 1.0 if passed else 0.0},
                "timing": {
                    "wall_seconds": wall,
                    "ttft_ms": round(float(ttft) * 1000) if isinstance(ttft, int | float) else None,
                    "prefill_ms": None,
                    "decode_ms": None,
                    "decode_tokens_per_sec": None,
                },
                "tokens": {
                    "prompt_tokens": r.get("prompt_tokens"),
                    "completion_tokens": r.get("completion_tokens"),
                    "cached_read_tokens": r.get("cached_read_tokens"),
                    "reasoning_tokens": r.get("reasoning_tokens"),
                },
                "metadata": {
                    "grader_version": _grader_version(area) or __version__,
                    "thinking_style": row_style,
                    "think": r.get("think") if isinstance(r.get("think"), bool) else think,
                    "quant": None,
                    "host": None,
                    "axes": None,
                },
            }
        )
    if args.results_csv is not None:
        args.results_csv.parent.mkdir(parents=True, exist_ok=True)
        n = write_results_csv(csv_rows, str(args.results_csv))
        print(f"[fizbench] wrote {n} result rows to {args.results_csv}", flush=True)
    if args.results_envelope is not None:
        envelope = build_envelope(
            records,
            run_id=run_id,
            harness="fizbench",
            harness_version=__version__,
            timestamp=ts,
        )
        m = write_envelope(envelope, str(args.results_envelope))
        print(f"[fizbench] wrote {m}-record envelope to {args.results_envelope}", flush=True)


# Phase 2B scope flags, as (cli name, argparse attribute) pairs. Callers pass
# the subset a given dispatch path genuinely ignores so the warning never
# lists flags that DO apply (item 152 P4A-1 residual R2).
_PHASE2_SCOPE_FLAGS: tuple[tuple[str, str], ...] = (
    ("--profile", "profile"),
    ("--max-wall-seconds", "max_wall_seconds"),
    ("--max-cases", "max_cases"),
    ("--max-total-tokens", "max_total_tokens"),
    ("--resume", "resume"),
    ("--results-csv", "results_csv"),
    ("--results-envelope", "results_envelope"),
)

# ``--parallel > 1`` still honors --profile / --results-csv / --results-envelope
# (exports run after the pool drains); only mid-run budget + resume
# enforcement is skipped.
_PARALLEL_IGNORED_FLAGS: tuple[tuple[str, str], ...] = (
    ("--max-wall-seconds", "max_wall_seconds"),
    ("--max-cases", "max_cases"),
    ("--max-total-tokens", "max_total_tokens"),
    ("--resume", "resume"),
)

# Forge honors --max-cases and the result exports since P4A-1; wall/token
# budgets and resume checkpoints remain standard-run-only. --profile is NOT
# listed: it flows through resolve_case_selection -> --questions into the
# scenario slice before any area dispatch.
# Sweeps honor --profile too — resolve_case_selection runs before dispatch and
# the sweep consumes questions / longctx_tier — so it must NOT be listed here
# (item 152 sol S1 / F4). What sweeps genuinely drop: mid-run budgets, resume
# checkpoints, and the Phase-2B single-file exports (per-area native JSON +
# combined summary are what they write instead).
_SWEEP_IGNORED_FLAGS: tuple[tuple[str, str], ...] = (
    ("--max-wall-seconds", "max_wall_seconds"),
    ("--max-cases", "max_cases"),
    ("--max-total-tokens", "max_total_tokens"),
    ("--resume", "resume"),
    ("--results-csv", "results_csv"),
    ("--results-envelope", "results_envelope"),
)

_FORGE_IGNORED_FLAGS: tuple[tuple[str, str], ...] = (
    ("--max-wall-seconds", "max_wall_seconds"),
    ("--max-total-tokens", "max_total_tokens"),
    ("--resume", "resume"),
)


def _warn_phase2_scope(
    args: argparse.Namespace,
    where: str,
    *,
    ignored: tuple[tuple[str, str], ...] = _PHASE2_SCOPE_FLAGS,
) -> None:
    """Note on stderr when Phase 2B flags are set outside the supported path.

    ``ignored`` lists the ``(flag, attribute)`` pairs the caller's dispatch
    path genuinely drops; anything outside that subset still applies and must
    not be warned about (residual R2 — an operator should not think caps were
    enforced, nor that exports were skipped). Warn rather than fail silently
    so an operator does not think caps were enforced.
    """
    active = [name for name, attr in ignored if getattr(args, attr, None) is not None]
    if active:
        print(
            f"[fizbench] note: {', '.join(active)} apply to standard single-area "
            f"runs only; ignored for {where}.",
            file=sys.stderr,
            flush=True,
        )


def _summarize_injection(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Roll the per-row ``_thinking_injection`` echoes into a single block.

    The runner stamps the same injection dict on every row (the resolution
    is identical across a run), so we just pick the first non-empty one
    and surface it at the top level. Returns the canonical inactive block
    when no row carries the field — e.g. a run with control_flag='off',
    or a sweep area that ran before the feature shipped.
    """
    for r in rows:
        info = r.get("_thinking_injection")
        if isinstance(info, dict):
            return info
    return {"active": False, "token": None, "source": "none"}


# Sampling fields threaded into run_case. The first three are also exposed as
# explicit CLI flags (per-field override); the rest are card-only knobs the
# CLI never surfaces but still forces from the card by default.
_SAMPLING_FIELDS = (
    "temperature",
    "top_p",
    "top_k",
    "min_p",
    "presence_penalty",
    "repetition_penalty",
)
# CLI-overridable subset — these map to --temperature / --top-p / --top-k.
_CLI_SAMPLING_FIELDS = ("temperature", "top_p", "top_k")


def resolve_sampling(
    *,
    card: dict[str, Any] | None,
    no_card_sampling: bool,
    cli_temperature: float | None,
    cli_top_p: float | None,
    cli_top_k: int | None,
    think: bool | None = None,
) -> tuple[dict[str, Any], str]:
    """Compute the effective per-field sampling dict + its provenance source.

    Precedence, per field:
      1. explicit CLI flag (not None) → use it (per-field override), else
      2. resolved card's ``sampling[field]`` when a card resolved and has it
         AND ``--no-card-sampling`` was not passed → use it, else
      3. omit (None).

    Returns ``(sampling, source)`` where ``sampling`` carries only the fields
    that resolved (missing key = omit on the wire) and ``source`` is:
      * ``"none"``  — nothing resolved (no card / opted out, no CLI flags)
      * ``"cli"``   — every resolved field came from a CLI flag
      * ``"card"``  — every resolved field came from the card
      * ``"mixed"`` — a blend of CLI overrides and card values
    """
    card_block = {} if no_card_sampling else card_sampling(card, think)
    cli_values = {
        "temperature": cli_temperature,
        "top_p": cli_top_p,
        "top_k": cli_top_k,
    }
    sampling: dict[str, Any] = {}
    saw_cli = False
    saw_card = False
    for field_name in _SAMPLING_FIELDS:
        cli_val = cli_values.get(field_name)
        if cli_val is not None:
            sampling[field_name] = cli_val
            saw_cli = True
        elif field_name in card_block and card_block[field_name] is not None:
            sampling[field_name] = card_block[field_name]
            saw_card = True
    if saw_cli and saw_card:
        source = "mixed"
    elif saw_cli:
        source = "cli"
    elif saw_card:
        source = "card"
    else:
        source = "none"
    return sampling, source


AREAS = {
    "smoke": {
        "load": smoke.load_smoke_cases,
        "grade": smoke.grade_smoke_case,
        # Roomy. The prompts only need a few tokens of actual answer,
        # but servers with thinking on (ds4-server forces it, ignoring
        # the client's `thinking: disabled`) can spend thousands of
        # tokens on reasoning before emitting visible content. Most
        # servers will EOS naturally well before the cap on these
        # short prompts; the budget just keeps "model trips length
        # mid-think" out of the smoke failure modes.
        "default_max_tokens": 4096,
        "default_thinking": False,
    },
    "ds4-eval": {
        "load": ds4_eval.load_ds4_eval_cases,
        "grade": ds4_eval.grade_case,
        "default_max_tokens": ds4_eval.DS4_EVAL_MAX_TOKENS,
        "default_thinking": True,
    },
    "gsm8k": {
        "load": gsm8k.load_gsm8k_cases,
        "grade": gsm8k.grade_gsm8k_case,
        "default_max_tokens": gsm8k.GSM8K_MAX_TOKENS,
        # 0-shot, raw model behavior. Users who want CoT pass --think.
        "default_thinking": False,
    },
    "truthfulqa-mc1": {
        "load": truthfulqa_mc1.load_truthfulqa_mc1_cases,
        "grade": truthfulqa_mc1.grade_truthfulqa_mc1_case,
        "default_max_tokens": truthfulqa_mc1.TRUTHFULQA_MC1_MAX_TOKENS,
        "default_thinking": False,
    },
    "hellaswag": {
        "load": hellaswag.load_hellaswag_cases,
        "grade": hellaswag.grade_hellaswag_case,
        "default_max_tokens": hellaswag.HELLASWAG_MAX_TOKENS,
        "default_thinking": False,
    },
    "code": {
        "load": humaneval.load_humaneval_cases,
        "grade": humaneval.grade_humaneval_case,
        "default_max_tokens": 2048,
        "default_thinking": False,
    },
    "code-exec": {
        "load": humaneval.load_humaneval_cases,
        "grade": humaneval.grade_humaneval_case,
        "default_max_tokens": 2048,
        "default_thinking": False,
    },
    "longctx": {
        "load": lambda: longctx.LONGCTX_CASES,
        "grade": longctx.grade_longctx_case,
        "default_max_tokens": 512,
        "default_thinking": False,
    },
    "agent": {
        "load": agent.load_agent_cases,
        "grade": agent.grade_agent_case,
        "default_max_tokens": 4096,
        "default_thinking": False,
    },
    # Legacy single-turn area — kept for back-compat with archived
    # result snapshots. See fizbench.areas.agent_recorded module
    # docstring for why this was deprecated in favor of multi-turn.
    "agent_recorded_v1": {
        "load": agent_recorded.load_agent_recorded_v1_cases,
        "grade": agent_recorded.grade_agent_recorded_v1_case,
        "default_max_tokens": 4096,
        "default_thinking": False,
    },
    # ``agent_recorded`` (new default, multi-turn + LLM judge) does NOT
    # plug into _run_standard_area_to_dir's case-per-request loop — it
    # needs cold/warm passes around each case and a judge call. The CLI
    # dispatches it through ``_run_agent_recorded_to_dir`` (mirror of
    # ``_run_forge_area_to_dir``). The entry below is a placeholder for
    # introspection only; load/grade are unused on the new path.
    "agent_recorded": {
        "load": agent_recorded.load_agent_recorded_multi_turn_cases,
        "grade": agent_recorded.grade_multi_turn_replay_stub,
        "default_max_tokens": 512,
        "default_thinking": False,
    },
}


def select_cases(
    cases: list[dict],
    *,
    questions: int | None = None,
    case_id: str | None = None,
    case_index: int | None = None,
    sources: list[str] | None = None,
) -> list[dict]:
    """Filter cases by id / index / source / count."""
    out = list(cases)
    if sources:
        out = [c for c in out if c.get("source") in sources]
    if case_id:
        out = [c for c in out if c.get("id") == case_id]
    if case_index is not None:
        out = out[case_index : case_index + 1] if 0 <= case_index < len(out) else []
    if questions:
        out = out[:questions]
    return out


# Substrings in row["error"] that mean the server is unreachable — fail-fast
# triggers on the first row matching any of these unless --no-fail-fast is set.
_UNREACHABLE_ERRORS = (
    "ConnectionRefusedError",
    "ConnectionResetError",
    "Name or service not known",
    "Temporary failure in name resolution",
    "No route to host",
    "Connection refused",
    "URLError",
)


def _row_is_unreachable(row: dict) -> bool:
    """True if row["error"] looks like a connection-level failure.

    Used by the sweep's fail-fast guard. Timeouts and HTTP errors are
    deliberately excluded — those are per-request failures, not a
    server-down signal.
    """
    err = row.get("error") or ""
    return any(marker in err for marker in _UNREACHABLE_ERRORS)


def _forge_available() -> tuple[bool, str | None]:
    """Probe whether the forge area is available.

    The native OpenAI tool-calling transport works with stdlib only, so
    forge is always available. Anthropic Messages transport remains optional
    under ``fizbench[forge]``.
    """
    return True, None


def main() -> int:
    # ── Subcommand short-circuit. ``fizbench regrade ...`` and friends
    # (``snapshot``, ``report``, ``submit-baseline``) have their own
    # argparse trees; intercept the verb BEFORE the main bench-args
    # parser inspects sys.argv so the subcommand flags don't clash with
    # the bench parser's positional / option semantics. Keeps full
    # back-compat for plain ``fizbench --area X`` invocations.
    if len(sys.argv) >= 2 and sys.argv[1] == "regrade":
        from fizbench.regrade import main as regrade_main

        return regrade_main(sys.argv[2:])
    if len(sys.argv) >= 2 and sys.argv[1] == "snapshot":
        from fizbench.snapshot import main as snapshot_main

        return snapshot_main(sys.argv[2:])
    if len(sys.argv) >= 2 and sys.argv[1] == "report":
        from fizbench.report import main as report_main

        return report_main(sys.argv[2:])
    if len(sys.argv) >= 2 and sys.argv[1] == "submit-baseline":
        from fizbench.submit_baseline import main as submit_baseline_main

        return submit_baseline_main(sys.argv[2:])

    ap = argparse.ArgumentParser(
        prog="fizbench",
        description="Capability benchmarks for chat-completion endpoints.",
    )
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument(
        "--url",
        "--base-url",
        dest="url",
        default="http://127.0.0.1:8080",
        help="Server base URL (default: http://127.0.0.1:8080).",
    )
    ap.add_argument(
        "--model",
        default="default",
        help="Model identifier sent in the request body. "
        "When left as the literal string 'default', "
        "the CLI queries `<base-url>/v1/models` and "
        "auto-picks the single exposed model. If the "
        "server exposes zero or multiple, it falls back "
        "to the literal 'default' (which most servers "
        "404 on — pass --model explicitly for gateways).",
    )
    ap.add_argument(
        "--areas",
        default=None,
        help="Comma-separated list of areas to run, OR the literal "
        "'all' for the standard multi-area set (smoke, ds4-eval, "
        "gsm8k, truthfulqa-mc1, hellaswag, code, longctx, agent, "
        "forge). Does NOT include agent_recorded / agent_recorded_v1 "
        "(opt-in only — judge cost / restart side effects). "
        "Defaults to 'smoke'. Valid names: "
        + ", ".join(sorted(set(AREAS) | {"forge"}))
        + ". Examples: --areas smoke / --areas all / --areas agent_recorded.",
    )
    # Back-compat aliases. Kept accepted (and forwarded into --areas) so
    # external scripts and docs that predate v0.2.5 don't break — a
    # deprecation note is printed when either is used.
    ap.add_argument(
        "--area",
        choices=sorted(set(AREAS) | {"forge"}),
        default=None,
        help="DEPRECATED (v0.2.5): use --areas <name>. Still accepted.",
    )
    ap.add_argument(
        "--no-preflight",
        action="store_true",
        help="Skip the pre-run liveness / /v1/models / /props checks. "
        "Use when running against a deliberately-degraded endpoint "
        "(chaos tests, CI fixtures) where the preflight would "
        "false-fail.",
    )
    ap.add_argument(
        "--list-models",
        action="store_true",
        help="Print the model ids exposed by --base-url/v1/models (one "
        "per line) and exit. Skips preflight, area validation, and the "
        "version banner — output is machine-readable so it can be piped "
        "to grep/head/fzf.",
    )
    ap.add_argument(
        "--name",
        default=None,
        help="Label for snapshot directory under --out-dir. "
        "Common pattern: machine + model tag, e.g. "
        "`bragi-gemma4-26b-2026-05-26`.",
    )
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=Path("./snapshots"),
        help="Root directory for sweep snapshots. Each area writes "
        "<out-dir>/<name>/<area>.json and a combined "
        "_summary.json. Default: ./snapshots",
    )
    ap.add_argument(
        "--questions", type=int, default=None, help="Limit to first N cases (after other filters)."
    )
    ap.add_argument("--case-id", default=None, help="Run only the case with this ID.")
    ap.add_argument(
        "--case-index",
        type=int,
        default=None,
        help="Run only the case at this position (after source filter).",
    )
    ap.add_argument(
        "--sources",
        default=None,
        help="Comma-separated source filter (e.g. AIME2025,GPQA Diamond).",
    )
    ap.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        help="Per-request decode cap (overrides area default).",
    )
    ap.add_argument(
        "--reasoning-max-tokens",
        type=int,
        default=None,
        help="Coding areas with think off only: retry a case once at this cap "
        "(e.g. 8192) when a host ignores think-off and the reply is cut off. "
        "Recorded in the run output.",
    )
    ap.add_argument("--think", dest="think", action="store_true", default=None)
    ap.add_argument("--no-think", dest="think", action="store_false")
    ap.add_argument(
        "--stream",
        dest="stream",
        action="store_true",
        default=False,
        help="Enable SSE streaming to measure TTFT and prefill vs decode "
        "timing (default: off / non-streaming single-shot POST).",
    )
    ap.add_argument(
        "--no-stream",
        dest="stream",
        action="store_false",
        help="Disable SSE streaming (default).",
    )
    ap.add_argument(
        "--thinking-style",
        choices=["auto", "openai", "anthropic", "qwen", "off"],
        default="auto",
        help="Provider-specific thinking parameter shape: 'auto' (default) "
        "infers from model/URL/card; 'openai' sends reasoning_effort; "
        "'anthropic' sends thinking{type,budget_tokens}; 'qwen' sends "
        "chat_template_kwargs.enable_thinking; 'off' omits all thinking params.",
    )
    ap.add_argument(
        "--prompt-thinking-control",
        choices=["auto", "on", "off"],
        default="auto",
        help="Client-side prompt-level thinking-control fallback. "
        "Adds an in-band token (e.g. '/no_think' for Qwen3.x) "
        "to the last user turn as belt+suspenders against providers "
        "that strip the API flags. "
        "'auto' (default) injects only when the preflight cannot "
        "confirm a lucebox stack via /props; 'on' forces injection "
        "regardless; 'off' restores pre-feature behavior. Family "
        "tokens are picked from the model id (longest-prefix match) "
        "or from a model-card sidecar's thinking_control block.",
    )
    ap.add_argument(
        "--reasoning-effort",
        choices=["low", "medium", "high"],
        default="high",
        help="OpenAI/OpenRouter reasoning_effort tier sent in think mode "
        "(default: high — unchanged from pre-flag behavior). nothink always "
        "sends 'none'. 'low'/'medium' are a Tier-1 native budget hint: a "
        "provider that honors them yields shorter reasoning with zero "
        "client machinery. Reported as its own benchmark setting — do not "
        "pool medium/low runs with default-high think.",
    )
    ap.add_argument(
        "--thinking-budget-tokens",
        type=int,
        default=None,
        help="Tier-1 Anthropic-shape native budget hint. When set AND in "
        "think mode, adds thinking.budget_tokens=N to the request body "
        "(same shape fizbench-probe sends). No-op in nothink and when "
        "unset. Servers that don't understand it ignore it.",
    )
    ap.add_argument(
        "--client-thinking-budget",
        type=int,
        default=None,
        help="Tier-2 client-side thinking budget (opt-in, default off). When "
        "set AND in think mode, the client counts reasoning tokens as the "
        "stream arrives (char/4 estimate) and, once over N, aborts the read "
        "and issues a forced-</think> continuation (a fresh assistant-prefill "
        "request) whose answer is graded — bounding thinking even on backends "
        "that ignore the Tier-1 native hints (OpenRouter, MLX). client_abort "
        "is a SEPARATE benchmark mode: its scores are not pooled with "
        "single-pass think. No-op in nothink and when unset.",
    )
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--top-p", type=float, default=None)
    ap.add_argument("--top-k", type=int, default=None)
    ap.add_argument(
        "--no-card-sampling",
        action="store_true",
        help="Do not apply the model card's sampling block; use only explicit "
        "--temperature/--top-p/--top-k or omit.",
    )
    ap.add_argument("--timeout", type=int, default=300, help="Per-request wall timeout (s).")
    ap.add_argument(
        "--auth-env",
        default=None,
        help="Env var name to read auth bearer token from "
        "(e.g. OPENAI_API_KEY, OPENROUTER_API_KEY).",
    )
    ap.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help=(
            "Write the run result object to this path (single-area runs only; "
            "multi-area sweeps write per-area native JSON under --out-dir "
            "instead): a top-level summary plus a 'rows' array with one entry "
            "per case."
        ),
    )
    ap.add_argument(
        "--longctx-tier",
        choices=["quick", "full"],
        default=None,
        help="Long-context tier subset: 'quick' (32k, 64k) or 'full' "
        "(32k, 64k, 128k, 256k). Defaults to --profile's tier, else 'full'.",
    )
    ap.add_argument(
        "--max-ctx",
        type=int,
        default=None,
        help="Explicit endpoint context limit (tokens). Overrides /props n_ctx / "
        "max_model_len when gating longctx tiers.",
    )
    ap.add_argument(
        "--forge-transport",
        choices=["auto", "openai", "anthropic"],
        default="auto",
        help="Transport for --areas forge: 'auto' (default: openai except "
        "api.anthropic.com), 'openai' (stdlib /v1/chat/completions tool calls), "
        "or 'anthropic' (optional fizbench[forge] SDK).",
    )
    ap.add_argument(
        "--no-fail-fast",
        action="store_true",
        help="When running multiple areas (--areas all or a comma list), "
        "keep going even when the first case can't reach the server. "
        "Default behavior aborts on connection-refused-style errors to "
        "avoid burning ~92 timeouts per area on a typo'd URL.",
    )
    ap.add_argument(
        "--no-agent-recorded-restart",
        dest="agent_recorded_restart",
        action="store_false",
        default=True,
        help="Disable systemctl --user restart lucebox.service between "
        "cases in the agent_recorded area. Use on hosts without systemd "
        "(CI) or when the operator wants cache to accumulate across "
        "cases. Without restarts the first replay turn may already see "
        "warm cache state.",
    )
    ap.add_argument(
        "--agent-recorded-replay-mode",
        choices=("sequential", "exact-repeat"),
        default="sequential",
        help="Replay semantics for the agent_recorded area. sequential "
        "replays growing conversation prefixes and exercises prefix cache; "
        "exact-repeat sends the same full prompt twice to probe full-prompt "
        "prefill cache.",
    )
    ap.add_argument(
        "--parallel",
        type=int,
        default=1,
        help="Run up to N cases concurrently. Default 1 "
        "(sequential). Safe to raise for stateless HTTP "
        "gateways (OpenRouter); leave at 1 for single-GPU "
        "local servers since concurrent requests just queue.",
    )
    ap.add_argument(
        "--profile",
        choices=["quick", "full"],
        default=None,
        help="Tiered cost/runtime profile (FEAT-008): 'quick' caps per-area "
        "case counts and selects the quick longctx tier for fast PR gates; "
        "'full' is unbounded release/calibration coverage. Explicit "
        "--questions / --longctx-tier flags override the profile defaults.",
    )
    ap.add_argument(
        "--max-wall-seconds",
        type=float,
        default=None,
        help="Run-budget guard: stop cleanly BEFORE starting a new case once "
        "wall time since launch exceeds this many seconds (partial results "
        "are preserved).",
    )
    ap.add_argument(
        "--max-cases",
        type=int,
        default=None,
        help="Run-budget guard: stop cleanly before starting a new case once "
        "this many cases have completed in the run.",
    )
    ap.add_argument(
        "--max-total-tokens",
        type=int,
        default=None,
        help="Run-budget guard: stop cleanly before starting a new case once "
        "the run's cumulative prompt+completion token total reaches this value.",
    )
    ap.add_argument(
        "--resume",
        type=Path,
        default=None,
        help="Checkpoint JSONL path. Completed (area, case_id) pairs recorded "
        "in the file are skipped; each finished case appends a checkpoint row "
        "so interrupted runs can resume without re-paying for finished work.",
    )
    ap.add_argument(
        "--results-csv",
        type=Path,
        default=None,
        help="Write the canonical 12-field result-schema.md CSV (via "
        "fizbench.results_csv) for this run's graded rows.",
    )
    ap.add_argument(
        "--results-envelope",
        type=Path,
        default=None,
        help="Write the CONTRACT-003 §2 versioned JSON envelope "
        "(schema_version/run_id/harness/records; content-free) for this run.",
    )

    args = ap.parse_args()

    if args.parallel < 1:
        ap.error("--parallel must be >= 1")
    if args.max_ctx is not None and args.max_ctx <= 0:
        ap.error("--max-ctx must be > 0")
    if args.max_wall_seconds is not None and args.max_wall_seconds <= 0:
        ap.error("--max-wall-seconds must be > 0")
    if args.max_cases is not None and args.max_cases < 1:
        ap.error("--max-cases must be >= 1")
    if args.max_total_tokens is not None and args.max_total_tokens <= 0:
        ap.error("--max-total-tokens must be > 0")

    # ── Profile resolution (Phase 2B). Profile supplies defaults only —
    # explicit --questions / --longctx-tier always win. Resolved here so
    # every downstream path (selection, sweep dispatch) sees concrete values.
    args.questions, args.longctx_tier = resolve_case_selection(
        profile=args.profile,
        questions=args.questions,
        longctx_tier=args.longctx_tier,
    )
    if args.profile:
        prof = get_profile(args.profile)
        print(
            f"[fizbench] profile={prof.name} questions={args.questions if args.questions is not None else 'unbounded'} "
            f"longctx_tier={args.longctx_tier}",
            flush=True,
        )
    if args.resume is not None and args.resume.exists():
        n_done = len(load_completed_keys(args.resume))
        print(f"[fizbench] resume: {n_done} completed case(s) in {args.resume}", flush=True)

    # ── --list-models: machine-readable id dump + exit. Skips area
    # validation, the version banner, and preflight so the output is
    # safe to pipe (`fizbench --list-models | head -5`). Exits 0 when
    # one or more ids came back, 1 when /v1/models was empty / malformed.
    if args.list_models:
        auth_header = _resolve_auth_header(args, on_empty="ignore")
        _chosen, models = list_models(args.url, auth_header=auth_header)
        if not models:
            print(
                f"no models exposed at {normalize_base_url(args.url)}/v1/models",
                file=sys.stderr,
                flush=True,
            )
            return 1
        for mid in models:
            print(mid)
        return 0

    # ── Resolve --areas (canonical) + back-compat with --area.
    # Exactly one of {--areas, --area} can be supplied; if nothing is set
    # we default to the smoke area (the "is the server alive?" sanity
    # check). Both forms collapse to a single list of area names in
    # args.areas_list. --sweep was removed in v0.2.6 — use `--areas all`
    # (or the `snapshot` subcommand) for the equivalent multi-area run.
    if args.areas is not None and args.area:
        ap.error("--areas cannot be combined with --area — use --areas")

    all_areas = [
        "smoke",
        "ds4-eval",
        "gsm8k",
        "truthfulqa-mc1",
        "hellaswag",
        "code",
        "longctx",
        "agent",
        # ``agent_recorded`` is intentionally NOT in --areas all — it
        # has SIDE EFFECTS (systemctl restart, real Anthropic billing
        # for the judge) that don't belong in a CI smoke sweep. Run it
        # explicitly: ``--areas agent_recorded``.
        # ``agent_recorded_v1`` is similarly excluded — it's the
        # deprecated single-turn variant kept for back-compat only.
        "forge",
    ]

    if args.area:
        print(
            f"[fizbench] note: --area is deprecated in v0.2.5; use --areas {args.area} instead.",
            file=sys.stderr,
            flush=True,
        )
        args.areas_list = [args.area]
    else:
        raw = args.areas if args.areas is not None else "smoke"
        if raw.strip().lower() == "all":
            args.areas_list = list(all_areas)
        else:
            wanted = [a.strip() for a in raw.split(",") if a.strip()]
            if not wanted:
                ap.error("--areas got an empty list")
            valid = set(AREAS) | {"forge"}
            bad = [a for a in wanted if a not in valid]
            if bad:
                ap.error(f"--areas: unknown area(s) {bad!r}. Valid: {sorted(valid)}")
            args.areas_list = wanted

    # First line out: which version of fizbench is actually running.
    # Surfaces stale uvx / pip caches at a glance — debugging "wait,
    # which fizbench is this?" used to require digging through the
    # area-header line buried after preflight + model resolution.
    print(f"[fizbench] v{__version__}", flush=True)

    # ── Preflight: bail fast on an unreachable / mis-shaped server BEFORE
    # firing case requests. The old behavior was to fall through to the
    # per-case loop and burn ~92 timeouts on a typo'd --url; preflight
    # surfaces "connection refused" in ~50ms with a one-line diagnostic.
    # Skip when --no-preflight is set (chaos tests, intentional-failure CI).
    auth_for_probe = _resolve_auth_header(args, on_empty="ignore")

    server_honors_api_flags = False
    props_model_card: dict[str, Any] | None = None
    if not args.no_preflight:
        ok, lines, server_honors_api_flags, props_model_card = _preflight(
            args.url,
            auth_header=auth_for_probe,
            timeout_s=5,
            requested_model=args.model,
        )
        for line in lines:
            print(line, flush=True)
        if not ok:
            print(
                f"abort: server not reachable. Did you forget to start it? "
                f"Or pass --url? (got {args.url})",
                file=sys.stderr,
                flush=True,
            )
            return 4
    args.server_honors_api_flags = server_honors_api_flags
    args.props_model_card = props_model_card

    # /v1/models auto-resolution. Only fires when the user left --model
    # at the literal default; an explicit value (even if wrong) is
    # respected so gateways with hundreds of models stay predictable.
    # The preflight grid above already prints the list with `*` on the
    # selected id, so this stage only needs a terse one-liner.
    if args.model == "default":
        resolved, models = list_models(args.url, auth_header=auth_for_probe)
        if resolved:
            args.model = resolved
            print(f"[fizbench] --model default → '{resolved}'", flush=True)
        elif models:
            # Long list — refuse to guess; preflight already showed the list.
            print(
                f"[fizbench] --model default: {len(models)} models exposed at "
                f"{normalize_base_url(args.url)}/v1/models — sending 'default' as-is. "
                "Pass --model explicitly to pick one.",
                file=sys.stderr,
                flush=True,
            )
        else:
            print(
                f"[fizbench] --model default: /v1/models at {normalize_base_url(args.url)} "
                "exposed no models — sending 'default' as-is. "
                "Most servers will 404 on this; pass --model explicitly.",
                file=sys.stderr,
                flush=True,
            )

    # ── Card resolution + light preflight classification. Resolve the
    # model card now that --model is finalized: /props.model_card wins
    # (authoritative), else the bundled registry keyed by the normalized
    # stem. The resolved card drives the thinking-token resolver in
    # run_case (via model_card=), and its provenance is stamped per row.
    # Logging only — we record the resolution and whether the model is
    # thinking-capable; we do NOT build the full provider-capability matrix
    # (Tier 2, deferred).
    resolved_card, card_source = resolve_card(args.model, getattr(args, "props_model_card", None))
    card_stem = normalize_model_card_stem(args.model)
    thinking_capable = card_is_thinking_capable(resolved_card)
    args.resolved_card = resolved_card
    args.card_source = card_source
    args.card_stem = card_stem
    print(
        f"[fizbench] model_card: source={card_source} "
        f"stem={card_stem or '(none)'} "
        f"thinking_capable={thinking_capable}",
        flush=True,
    )

    # ── Effective sampling. By default we FORCE the resolved card's sampling
    # block (so card-less servers — OpenRouter / MLX — run with the model's
    # recommended decode params instead of the provider's defaults); explicit
    # --temperature/--top-p/--top-k override per field, and --no-card-sampling
    # opts out entirely (CLI-flags-or-omit). Threaded into both run_case call
    # sites below. See resolve_sampling for the precedence.
    sampling, sampling_source = resolve_sampling(
        card=resolved_card,
        no_card_sampling=getattr(args, "no_card_sampling", False),
        cli_temperature=args.temperature,
        cli_top_p=args.top_p,
        cli_top_k=args.top_k,
        think=args.think,
    )
    args.sampling = sampling
    args.sampling_source = sampling_source

    def _sampling_for(effective_think: bool) -> tuple[dict[str, Any], str]:
        return resolve_sampling(
            card=resolved_card,
            no_card_sampling=getattr(args, "no_card_sampling", False),
            cli_temperature=args.temperature,
            cli_top_p=args.top_p,
            cli_top_k=args.top_k,
            think=effective_think,
        )

    args.sampling_resolver = _sampling_for
    print(
        f"[fizbench] sampling: source={sampling_source} "
        f"{sampling if sampling else '(server defaults)'}",
        flush=True,
    )

    if args.max_ctx is not None:
        effective_max_ctx: int | None = args.max_ctx
        max_ctx_source: str | None = "cli"
    elif "longctx" in args.areas_list:
        effective_max_ctx, max_ctx_source = resolve_endpoint_max_ctx(
            url=args.url,
            auth_header=auth_for_probe,
            timeout_s=5.0,
        )
    else:
        effective_max_ctx, max_ctx_source = None, None
    args.effective_max_ctx = effective_max_ctx
    args.max_ctx_source = max_ctx_source

    # ── Multi-area dispatch: anything > 1 area in args.areas_list runs
    # through the sweep path, which writes per-area JSON + a combined
    # summary under <out-dir>/<name>/. Single-area runs use the slimmer
    # in-place path below (single JSON-out, no snapshot dir).
    if len(args.areas_list) > 1:
        from fizbench._orchestrate import _run_sweep

        _warn_phase2_scope(args, "multi-area sweeps", ignored=_SWEEP_IGNORED_FLAGS)
        return _run_sweep(args)

    # Single area from here on — alias into args.area so the existing
    # forge / generic-area branches keep working unchanged.
    args.area = args.areas_list[0]

    # agent_recorded multi-turn replay also owns its runner (cold/warm
    # passes around each case + LLM judge). Same dispatch pattern as
    # forge — early branch, write its own JSON.
    if args.area == "agent_recorded":
        from fizbench.areas.agent_recorded import run_agent_recorded_area

        _warn_phase2_scope(args, "agent_recorded")

        max_tokens_eff = args.max_tokens if args.max_tokens is not None else 512
        try:
            auth_header = _resolve_auth_header(args, on_empty="error")
        except _AuthEnvEmpty as e:
            ap.error(str(e))
        try:
            rows, summary = run_agent_recorded_area(
                url=args.url,
                model=args.model,
                max_tokens=max_tokens_eff,
                auth_header=auth_header,
                timeout_s=args.timeout,
                restart_between_cases=getattr(args, "agent_recorded_restart", True),
                questions=args.questions,
                replay_mode=getattr(args, "agent_recorded_replay_mode", "sequential"),
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[fizbench] agent_recorded: {exc}", file=sys.stderr, flush=True)
            return 3
        for idx, r in enumerate(rows, start=1):
            verdict = "PASS" if r.get("pass") else "FAIL"
            if r.get("replay_mode") == "sequential":
                final = r.get("warm") or r.get("cold") or {}
                print(
                    f"  {idx:3d} {verdict} agent_rec  {r['case_id']:60s} "
                    f"bucket={r['bucket_tokens']:>6} turns={len(r.get('turns') or [])} "
                    f"cache_hits={r.get('cache_hit_turns', 0)}/{r.get('cache_eligible_turns', 0)} "
                    f"final_pf={final.get('prefill_s')}s judge={r['judge'].get('verdict')}",
                    flush=True,
                )
            else:
                cold = r.get("cold", {}) or {}
                warm = r.get("warm", {}) or {}
                speedup = r.get("cache_speedup_x")
                speedup_str = f"{speedup}x" if speedup is not None else "n/a"
                print(
                    f"  {idx:3d} {verdict} agent_rec  {r['case_id']:60s} "
                    f"bucket={r['bucket_tokens']:>6} "
                    f"cold_pf={cold.get('prefill_s')}s warm_pf={warm.get('prefill_s')}s "
                    f"speedup={speedup_str} judge={r['judge'].get('verdict')}",
                    flush=True,
                )
        print(
            f"\n[fizbench] agent_recorded pass_rate={summary.get('pass_rate', 0):.2f}% "
            f"({summary.get('n_pass', 0)}/{summary.get('n_judged', 0)}) "
            f"cache_speedup_p50={summary.get('cache_speedup_p50')} "
            f"cache_hit_rate={summary.get('cache_hit_rate')}%",
            flush=True,
        )
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            _write_area_json(
                args.json_out,
                area="agent_recorded",
                url=args.url,
                model=args.model,
                summary=summary,
                rows=rows,
            )
            print(f"[fizbench] wrote {len(rows)} rows to {args.json_out}", flush=True)
        return 0

    # Forge takes a completely different path — it owns its own runner
    # (recording AnthropicClient + scenario driver) instead of using
    # run_case + a grader. Dispatch early.
    if args.area == "forge":
        from fizbench.areas.forge import run_forge_area

        # forge honors --max-cases + the result exports (P4A-1); wall/token
        # budgets and resume remain standard-run-only. --profile already flow
        # through resolve_case_selection -> questions above.
        _warn_phase2_scope(args, "forge", ignored=_FORGE_IGNORED_FLAGS)

        max_tokens = args.max_tokens if args.max_tokens is not None else 4096
        # Forge has no AREAS entry (it owns its runner); the historical
        # behavior is thinking off unless explicitly requested. Explicit
        # --think / --no-think now apply uniformly across areas (P4A-1).
        think = args.think if args.think is not None else False
        thinking_style = getattr(args, "thinking_style", "auto")
        try:
            auth_header = _resolve_auth_header(args, on_empty="error")
        except _AuthEnvEmpty as e:
            ap.error(str(e))
        rows, summary = run_forge_area(
            url=args.url,
            model=args.model,
            max_tokens=max_tokens,
            timeout_s=args.timeout,
            auth_header=auth_header,
            tags=None,
            names=None,
            questions=args.questions,
            transport=getattr(args, "forge_transport", "auto"),
            think=think,
            thinking_style=thinking_style,
            reasoning_effort=getattr(args, "reasoning_effort", "high"),
            thinking_budget_tokens=getattr(args, "thinking_budget_tokens", None),
            model_card=getattr(args, "resolved_card", None),
            server_honors_api_flags=getattr(args, "server_honors_api_flags", False),
            max_cases=args.max_cases,
        )
        for idx, r in enumerate(rows, start=1):
            verdict = "PASS" if r.get("pass") else "FAIL"
            print(
                f"  {idx:3d} {verdict} forge   {r['case_id']:32s} "
                f"wall={r['wall_seconds']:.2f}s "
                f"calls={len(r.get('iterations') or [])}",
                flush=True,
            )
        print(
            f"\n[fizbench] forge pass_rate={summary['pass_rate']:.2f}% "
            f"({summary['n_pass']}/{summary['n_scenarios']}) think={think}",
            flush=True,
        )
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            _write_area_json(
                args.json_out,
                area="forge",
                url=args.url,
                model=args.model,
                summary=summary,
                rows=rows,
            )
            print(f"[fizbench] wrote {len(rows)} rows to {args.json_out}", flush=True)
        if args.results_csv is not None or args.results_envelope is not None:
            _phase2_export(args, area="forge", rows=rows, think=think)
        return 0

    cfg = AREAS[args.area]
    if args.area == "longctx":
        cases = longctx.load_longctx_cases(tier=getattr(args, "longctx_tier", "full"))
    else:
        cases = cfg["load"]()
    sources = [s.strip() for s in args.sources.split(",")] if args.sources else None
    selected = select_cases(
        cases,
        questions=args.questions,
        case_id=args.case_id,
        case_index=args.case_index,
        sources=sources,
    )
    if not selected:
        ap.error("no cases selected by the supplied filters")

    max_tokens = args.max_tokens if args.max_tokens is not None else cfg["default_max_tokens"]
    think = args.think if args.think is not None else cfg["default_thinking"]
    # The mode is now known (explicit flag or the area default): the card's
    # sampler follows it, not just an explicit --no-think.
    args.sampling, args.sampling_source = args.sampling_resolver(think)

    try:
        auth_header = _resolve_auth_header(args, on_empty="error")
    except _AuthEnvEmpty as e:
        ap.error(str(e))

    print(
        f"[fizbench] area={args.area} cases={len(selected)} "
        f"url={args.url} model={args.model} think={think} max_tokens={max_tokens}",
        flush=True,
    )

    # Capability gate: only inject think/nothink tokens when the resolved
    # card is thinking-capable. A non-thinking model (or unresolved card)
    # forces the flag off so neither the card nor the family-map fallback
    # injects a token into a model that has no thinking channel.
    effective_thinking_control = (
        getattr(args, "prompt_thinking_control", "off")
        if card_is_thinking_capable(getattr(args, "resolved_card", None))
        else "off"
    )
    effective_stream = bool(
        getattr(args, "stream", False) or (getattr(args, "client_thinking_budget", None) and think)
    )
    thinking_style = getattr(args, "thinking_style", "auto")

    # Read by ``_do`` before a retry; stays None on the parallel path.
    tracker: BudgetTracker | None = None
    if (
        args.max_wall_seconds is not None
        or args.max_cases is not None
        or args.max_total_tokens is not None
    ) and args.parallel <= 1:
        tracker = BudgetTracker(
            max_wall_seconds=args.max_wall_seconds,
            max_cases=args.max_cases,
            max_total_tokens=args.max_total_tokens,
        )

    def _do(idx_case):
        idx, case = idx_case
        if (
            args.area == "longctx"
            and effective_max_ctx is not None
            and isinstance(case.get("target_tokens"), int)
            and case["target_tokens"] > effective_max_ctx
        ):
            row = longctx.build_skipped_ctx_limit_row(
                case,
                effective_max_ctx=effective_max_ctx,
                max_ctx_source=max_ctx_source or "unknown",
            )
            graded = row["graded"]
            row["_idx"] = idx
            return row, graded
        row = _run_case_with_reasoning_cap(
            run_case,
            args.area,
            args.reasoning_max_tokens,
            tracker=tracker,
            url=args.url,
            case=case,
            timeout_s=args.timeout,
            max_tokens=max_tokens,
            think=think,
            model=args.model,
            auth_header=auth_header,
            temperature=args.sampling.get("temperature"),
            top_p=args.sampling.get("top_p"),
            top_k=args.sampling.get("top_k"),
            min_p=args.sampling.get("min_p"),
            presence_penalty=args.sampling.get("presence_penalty"),
            repetition_penalty=args.sampling.get("repetition_penalty"),
            sampling_source=args.sampling_source,
            stream=effective_stream,
            thinking_style=thinking_style,
            thinking_control_flag=effective_thinking_control,
            server_honors_api_flags=getattr(args, "server_honors_api_flags", False),
            reasoning_effort=getattr(args, "reasoning_effort", "high"),
            thinking_budget_tokens=getattr(args, "thinking_budget_tokens", None),
            client_thinking_budget=getattr(args, "client_thinking_budget", None),
            model_card=getattr(args, "resolved_card", None),
            card_source=getattr(args, "card_source", None),
            card_stem=getattr(args, "card_stem", None),
        )
        graded = cfg["grade"](case, row)
        row["pass"] = graded.get("pass", False)
        row["graded"] = graded
        row["_idx"] = idx
        return row, graded

    rows: list[dict[str, Any]] = []
    # Phase 2B budget guard + resumable checkpoints (sequential path only).
    # The parallel path warns and ignores both (concurrent futures are
    # already in flight when a cap trips; Phase 3 follow-up).
    completed_keys = load_completed_keys(args.resume) if args.resume is not None else set()
    resumed_skipped = 0
    if args.parallel > 1:
        # Parallel runs cannot enforce budget/resume mid-flight: say so loudly
        # instead of letting caps silently do nothing.
        budget_or_resume_active = any(
            value is not None
            for value in (
                args.max_wall_seconds,
                args.max_cases,
                args.max_total_tokens,
                args.resume,
            )
        )
        if budget_or_resume_active:
            _warn_phase2_scope(
                args,
                f"--parallel={args.parallel} runs (budget/resume ignored)",
                ignored=_PARALLEL_IGNORED_FLAGS,
            )
        # Parallel runner: stateless HTTP gateways (OpenRouter etc.) can
        # serve many concurrent requests. Local single-GPU servers just
        # queue them. Output streams "as completed" but the JSON-out rows
        # are sorted back to selection order so snapshots stay deterministic.
        from concurrent.futures import ThreadPoolExecutor, as_completed

        with ThreadPoolExecutor(max_workers=args.parallel) as pool:
            futures = {pool.submit(_do, (i, c)): (i, c) for i, c in enumerate(selected, start=1)}
            for fut in as_completed(futures):
                row, graded = fut.result()
                rows.append(row)
                print(format_row(row["_idx"], row, graded), flush=True)
        rows.sort(key=lambda r: r["_idx"])
    else:
        # Sanitized result payloads persisted alongside completed keys, so a
        # resumed run exports the COMPLETE run (pass rate / CSV / envelope)
        # rather than only the newly-run tail.
        resumed_records = load_checkpoint_rows(args.resume) if args.resume is not None else {}
        resumed_merged = 0
        for idx, case in enumerate(selected, start=1):
            key = checkpoint_key(args.area, str(case.get("id")))
            if key in completed_keys:
                resumed_skipped += 1
                record = resumed_records.get(key)
                if record:
                    merged = dict(record)
                    merged["_idx"] = idx
                    if args.area in _CODING_AREAS:
                        # Never mix a stored verdict from an older grader.
                        merged["graded"] = cfg["grade"](case, merged)
                        merged["pass"] = merged["graded"].get("pass", False)
                    rows.append(merged)
                    resumed_merged += 1
                continue
            if tracker is not None and not tracker.allow_case():
                print(
                    f"[fizbench] budget stop: {tracker.reason}; "
                    f"preserving {len(rows)} partial result(s)",
                    file=sys.stderr,
                    flush=True,
                )
                break
            row, graded = _do((idx, case))
            rows.append(row)
            print(format_row(idx, row, graded), flush=True)
            if longctx.is_skipped_ctx_limit_row(row):
                # Context-limit skips never reached the model: they must not
                # consume --max-cases nor stick permanently in the checkpoint
                # (a later resume with a larger context should still run them).
                continue
            if tracker is not None:
                tracker.note_case(wall_seconds=row.get("wall_seconds"), tokens=_known_tokens(row))
            if args.resume is not None:
                checkpoint_record = {k: v for k, v in row.items() if k not in ("_idx", "graded")}
                append_checkpoint_row(
                    args.resume,
                    {
                        "area": args.area,
                        "case_id": case.get("id"),
                        "model": args.model,
                        "pass": bool(row.get("pass")),
                        "wall_seconds": row.get("wall_seconds"),
                        "prompt_tokens": row.get("prompt_tokens"),
                        "completion_tokens": row.get("completion_tokens"),
                        "cached_read_tokens": row.get("cached_read_tokens"),
                        "reasoning_tokens": row.get("reasoning_tokens"),
                        "record": checkpoint_record,
                    },
                )
        if resumed_merged:
            # Interleave resumed rows back into selection order.
            rows.sort(key=lambda r: r.get("_idx", 0))
        if resumed_skipped:
            print(
                f"[fizbench] resume: skipped {resumed_skipped} already-completed case(s) "
                f"from {args.resume}"
                + (f" ({resumed_merged} restored into results)" if resumed_merged else ""),
                flush=True,
            )
    for r in rows:
        r.pop("_idx", None)

    scored_rows = [r for r in rows if not longctx.is_skipped_ctx_limit_row(r)]
    skipped_n = len(rows) - len(scored_rows)
    pass_n = sum(1 for r in scored_rows if r["pass"])
    rate = 100 * pass_n / len(scored_rows) if scored_rows else 0.0
    walls = [r.get("wall_seconds") or 0 for r in scored_rows]
    wall_median = statistics.median(walls) if walls else 0.0
    skip_suffix = f" skipped_ctx_limit={skipped_n}" if skipped_n else ""
    print(
        f"\n[fizbench] pass_rate={rate:.2f}% ({pass_n}/{len(scored_rows)}){skip_suffix} "
        f"wall_total={sum(walls):.0f}s wall_median={wall_median:.1f}s",
        flush=True,
    )

    # ── Post-run thinking-control verification. Counts rows whose
    # reasoning_tokens / reasoning_content contradict the requested
    # mode; flips honored=False when contradicting/n exceeds the 5%
    # slack. The block is written into the result JSON (canonical
    # schema fields) AND surfaced as a stderr warning so an operator
    # running `--no-think` against OpenRouter sees the failure at the
    # bottom of the bench output, not buried inside the result file.
    requested_mode = "think" if think else "nothink"
    honored, contradicting = verify_thinking_control(scored_rows, requested_mode)
    injection_summary = _summarize_injection(scored_rows)
    if not honored:
        host = args.url.split("://", 1)[1].split("/", 1)[0] if "://" in args.url else args.url
        print(
            f"[fizbench] WARNING: thinking control not honored at {host} — "
            f"{contradicting}/{len(scored_rows)} rows in {requested_mode} mode have "
            f"non-empty reasoning. Consider --prompt-thinking-control=on or "
            f"pick a model card with an explicit thinking_control block.",
            file=sys.stderr,
            flush=True,
        )

    if args.json_out:
        # Drop the raw _response blob + the per-row _thinking_injection
        # echo (it's the same on every row; the top-level summary is what
        # consumers read) from JSON-out by default to keep file size sane.
        terse = _terse_rows(rows)
        ttfts = [
            r["ttft_seconds"] for r in scored_rows if isinstance(r.get("ttft_seconds"), int | float)
        ]
        cached_vals = [
            r["cached_read_tokens"]
            for r in scored_rows
            if isinstance(r.get("cached_read_tokens"), int)
        ]
        reasoning_vals = [
            r["reasoning_tokens"] for r in scored_rows if isinstance(r.get("reasoning_tokens"), int)
        ]
        payload: dict[str, Any] = {
            "fizbench_version": __version__,
            "area": args.area,
            "url": args.url,
            "model": args.model,
            "think": think,
            "stream": effective_stream,
            "thinking_style": _resolved_thinking_style(scored_rows, thinking_style),
            "max_tokens": max_tokens,
            "n": len(scored_rows),
            "n_total": len(rows),
            "skipped_ctx_limit": skipped_n,
            "pass": pass_n,
            "pass_rate": rate,
            "ttft_median": statistics.median(ttfts) if ttfts else None,
            "cached_read_tokens_total": sum(cached_vals) if cached_vals else None,
            "reasoning_tokens_total": sum(reasoning_vals) if reasoning_vals else None,
            "thinking_control_requested": requested_mode,
            "thinking_control_honored": honored,
            "contradicting_rows": contradicting,
            "thinking_control_injection": injection_summary,
            "rows": terse,
        }
        if _grader_version(args.area):
            payload["grader_version"] = _grader_version(args.area)
            payload["reasoning_max_tokens"] = args.reasoning_max_tokens
        if args.area == "longctx" or effective_max_ctx is not None or skipped_n:
            payload["max_ctx"] = effective_max_ctx
            payload["max_ctx_source"] = max_ctx_source
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, indent=2))
        print(f"[fizbench] wrote {len(rows)} rows to {args.json_out}", flush=True)

    if args.results_csv is not None or args.results_envelope is not None:
        _phase2_export(args, area=args.area, rows=rows, think=think)

    gate_env = os.environ.get("FIZBENCH_PASS_RATE_GATE") or os.environ.get(
        "LUCEBENCH_PASS_RATE_GATE"
    )
    return 0 if pass_n == len(scored_rows) or gate_env is None else 1


# Run-orchestration functions live in fizbench._orchestrate to keep this
# module focused on arg-parse + dispatch. They depend on the shared helpers
# defined above, so _orchestrate imports back from cli — a two-way
# dependency. To avoid a circular import at module load we resolve the names
# lazily via PEP 562 __getattr__: ``from fizbench.cli import _run_sweep``
# (snapshot.py, tests, main()) still works, but the _orchestrate module is
# only pulled in on first access, after cli has finished initialising.
_ORCHESTRATION_EXPORTS = frozenset(
    {
        "_run_forge_area_to_dir",
        "_run_agent_recorded_to_dir",
        "_run_standard_area_to_dir",
        "write_sweep_summary",
        "_run_sweep",
    }
)


def __getattr__(name: str) -> Any:
    if name in _ORCHESTRATION_EXPORTS:
        import fizbench._orchestrate as _orch

        return getattr(_orch, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    sys.exit(main())
