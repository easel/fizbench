"""Run orchestration: per-area runners + the multi-area sweep driver.

Split out of cli.py. These functions own the "run cases → grade → write
``<area>.json`` → roll up a summary row" flow for the standard, forge, and
agent_recorded areas, plus the ``--areas`` sweep that chains them and writes
the combined ``_summary.{json,md}``. cli.py stays the arg-parse + dispatch
shell and re-exports these names (the snapshot subcommand and tests import
them from ``fizbench.cli``).

Shared low-level helpers (AREAS, select_cases, the auth/JSON/terse helpers)
still live in cli.py; we import them here. cli.py imports this module at the
bottom of its file so that by the time this ``from fizbench.cli import ...``
runs, those names are already defined on the partially-initialised module —
a deliberate, working resolution of the two-way dependency.
"""

from __future__ import annotations

import json
import statistics
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fizbench import __version__
from fizbench._display import format_row
from fizbench._thinking import verify_thinking_control
from fizbench.cli import (
    AREAS,
    _AuthEnvEmpty,
    _forge_available,
    _grader_version,
    _resolve_auth_header,
    _resolved_thinking_style,
    _row_is_unreachable,
    _run_case_with_reasoning_cap,
    _summarize_injection,
    _terse_rows,
    _write_area_json,
    select_cases,
)
from fizbench.model_cards import card_is_thinking_capable
from fizbench.runner import run_case


def _run_forge_area_to_dir(
    *,
    out_root: Path,
    url: str,
    model: str,
    auth_header: str,
    timeout: int,
    max_tokens: int | None,
    questions: int | None,
    transport: str = "auto",
    think: bool | None = None,
    thinking_style: str = "auto",
    reasoning_effort: str = "high",
    thinking_budget_tokens: int | None = None,
    model_card: dict[str, Any] | None = None,
    server_honors_api_flags: bool = False,
) -> dict[str, Any] | None:
    """Drive the forge area + write ``<out_root>/forge.json``.

    Returns the per-area summary row (the dict appended to
    ``summary_areas``) or ``None`` if the forge runner raised
    ``SystemExit`` (e.g. ``transport="anthropic"`` without SDK).

    The thinking-parity inputs (``thinking_style`` / ``reasoning_effort`` /
    ``thinking_budget_tokens`` / ``model_card`` / ``server_honors_api_flags``)
    thread straight into :func:`run_forge_area` so a sweep entry resolves and
    wires thinking identically to the single-area CLI path (item 152 sol S1 /
    F2).
    """
    from fizbench.areas.forge import run_forge_area

    max_tokens_forge = max_tokens if max_tokens is not None else 4096
    # Forge has no AREAS entry; explicit --think/--no-think wins, default
    # off — same resolution as the single-area CLI path (P4A-1).
    chosen_think = think if think is not None else False
    print(
        f"\n[fizbench] === area=forge max_tokens={max_tokens_forge} "
        f"transport={transport} think={chosen_think} thinking_style={thinking_style} ===",
        flush=True,
    )
    try:
        forge_rows, forge_summary = run_forge_area(
            url=url,
            model=model,
            max_tokens=max_tokens_forge,
            timeout_s=timeout,
            auth_header=auth_header,
            questions=questions,
            transport=transport,
            think=chosen_think,
            thinking_style=thinking_style,
            reasoning_effort=reasoning_effort,
            thinking_budget_tokens=thinking_budget_tokens,
            model_card=model_card,
            server_honors_api_flags=server_honors_api_flags,
        )
    except SystemExit as exc:
        print(f"[fizbench] forge: {exc}", file=sys.stderr, flush=True)
        return None
    _write_area_json(
        out_root / "forge.json",
        area="forge",
        url=url,
        model=model,
        summary=forge_summary,
        rows=forge_rows,
    )
    print(
        f"[fizbench] area=forge pass_rate={forge_summary.get('pass_rate', 0):.2f}% "
        f"({forge_summary.get('n_pass', 0)}/{forge_summary.get('n_scenarios', 0)})",
        flush=True,
    )
    return {
        "area": "forge",
        "n": forge_summary.get("n_scenarios", 0),
        "pass": forge_summary.get("n_pass", 0),
        "rate": forge_summary.get("pass_rate", 0.0),
        "wall_total": sum(r.get("wall_seconds") or 0 for r in forge_rows),
        "wall_median": (
            statistics.median([r.get("wall_seconds") or 0 for r in forge_rows]) if forge_rows else 0
        ),
    }


def _run_agent_recorded_to_dir(
    *,
    out_root: Path,
    url: str,
    model: str,
    auth_header: str,
    timeout: int,
    max_tokens: int | None,
    questions: int | None,
    restart_between_cases: bool = True,
    replay_mode: str = "sequential",
    mock_judge: Any = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Drive the multi-turn agent_recorded area + write ``<out_root>/agent_recorded.json``.

    Mirrors ``_run_standard_area_to_dir`` — the area owns its own
    cold/warm loop and judge invocation, so the standard ``run_case``
    path doesn't fit. Returns ``(row, aborted)`` where ``aborted`` is
    True for hard configuration failures (e.g. missing ANTHROPIC_API_KEY
    → ``JudgeUnavailable``) that should fail the sweep instead of being
    silently dropped from the summary.
    """
    from fizbench.areas.agent_recorded import run_agent_recorded_area
    from fizbench.grading.llm_judge import JudgeUnavailable

    max_tokens_eff = max_tokens if max_tokens is not None else 512
    print(
        f"\n[fizbench] === area=agent_recorded max_tokens={max_tokens_eff} "
        f"restart_between_cases={restart_between_cases} replay_mode={replay_mode} ===",
        flush=True,
    )
    try:
        rows, summary = run_agent_recorded_area(
            url=url,
            model=model,
            max_tokens=max_tokens_eff,
            auth_header=auth_header,
            timeout_s=timeout,
            restart_between_cases=restart_between_cases,
            questions=questions,
            mock_judge=mock_judge,
            replay_mode=replay_mode,
        )
    except JudgeUnavailable as exc:
        # Missing judge credentials are a configuration error, not a
        # per-case hiccup — abort the sweep rather than reporting success
        # with the area silently missing from the summary.
        print(
            f"[fizbench] agent_recorded aborted: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return None, True
    except Exception as exc:  # noqa: BLE001
        # Any other unexpected failure also aborts — letting the sweep
        # exit 0 with agent_recorded missing was hiding real breakage.
        print(
            f"[fizbench] agent_recorded aborted: {type(exc).__name__}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return None, True

    _write_area_json(
        out_root / "agent_recorded.json",
        area="agent_recorded",
        url=url,
        model=model,
        summary=summary,
        rows=rows,
    )
    print(
        f"[fizbench] area=agent_recorded pass_rate={summary.get('pass_rate', 0):.2f}% "
        f"({summary.get('n_pass', 0)}/{summary.get('n_judged', 0)}) "
        f"cache_speedup_p50={summary.get('cache_speedup_p50')} "
        f"cache_hit_rate={summary.get('cache_hit_rate')}% "
        f"cold_prefill_p50={summary.get('cold_prefill_p50')}s "
        f"warm_prefill_p50={summary.get('warm_prefill_p50')}s "
        f"final_prefill_p50={summary.get('final_prefill_p50')}s",
        flush=True,
    )
    turn_walls = [turn.get("wall_s") or 0 for r in rows for turn in (r.get("turns") or [])]
    cold_walls = [r["cold"].get("wall_s") or 0 for r in rows]
    warm_walls = [r["warm"].get("wall_s") or 0 for r in rows]
    walls = turn_walls or (cold_walls + warm_walls)
    return {
        "area": "agent_recorded",
        "n": summary.get("n", 0),
        "pass": summary.get("n_pass", 0),
        "rate": summary.get("pass_rate", 0.0),
        "wall_total": sum(walls),
        "wall_median": statistics.median(walls) if walls else 0,
    }, False


def _run_standard_area_to_dir(
    area: str,
    *,
    out_root: Path,
    url: str,
    model: str,
    auth_header: str,
    timeout: int,
    max_tokens: int | None,
    think: bool | None,
    sampling: dict[str, Any] | None,
    sampling_source: str | None,
    questions: int | None,
    no_fail_fast: bool,
    prompt_thinking_control: str,
    server_honors_api_flags: bool,
    stream: bool = False,
    thinking_style: str = "auto",
    longctx_tier: str = "full",
    reasoning_effort: str = "high",
    thinking_budget_tokens: int | None = None,
    client_thinking_budget: int | None = None,
    model_card: dict[str, Any] | None = None,
    card_source: str | None = None,
    card_stem: str | None = None,
    max_ctx: int | None = None,
    max_ctx_source: str | None = None,
    sampling_resolver: Callable[[bool], tuple[dict[str, Any], str]] | None = None,
    reasoning_max_tokens: int | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Drive a single stdlib area into ``<out_root>/<area>.json``.

    Returns ``(summary_row, aborted)`` where ``aborted`` is ``True`` when
    the fail-fast guard tripped on the first case (server unreachable).
    """
    from fizbench.areas import longctx as _longctx

    cfg = AREAS[area]
    if area == "longctx":
        cases = _longctx.load_longctx_cases(tier=longctx_tier)
    else:
        cases = cfg["load"]()
    cases = select_cases(cases, questions=questions)
    chosen_max_tokens = max_tokens if max_tokens is not None else cfg["default_max_tokens"]
    chosen_think = think if think is not None else cfg["default_thinking"]
    effective_stream = bool(stream or (client_thinking_budget and chosen_think))
    print(
        f"\n[fizbench] === area={area} cases={len(cases)} think={chosen_think} "
        f"max_tokens={chosen_max_tokens} ===",
        flush=True,
    )

    # Capability gate (see single-area path): only inject think/nothink
    # tokens for a thinking-capable card; otherwise force the flag off so
    # neither the card nor the family-map fallback injects.
    effective_thinking_control = (
        prompt_thinking_control if card_is_thinking_capable(model_card) else "off"
    )

    if sampling_resolver is not None:
        # Re-resolve for this area's effective mode so a card's non-thinking
        # sampler applies to default think-off areas too, not only --no-think.
        sampling, sampling_source = sampling_resolver(bool(chosen_think))
    sampling = sampling or {}
    rows: list[dict[str, Any]] = []
    for idx, case in enumerate(cases, start=1):
        if (
            area == "longctx"
            and max_ctx is not None
            and isinstance(case.get("target_tokens"), int)
            and case["target_tokens"] > max_ctx
        ):
            row = _longctx.build_skipped_ctx_limit_row(
                case,
                effective_max_ctx=max_ctx,
                max_ctx_source=max_ctx_source or "unknown",
            )
            graded = row["graded"]
            rows.append(row)
            print(format_row(idx, row, graded), flush=True)
            continue
        row = _run_case_with_reasoning_cap(
            run_case,
            area,
            reasoning_max_tokens,
            url=url,
            case=case,
            timeout_s=timeout,
            max_tokens=chosen_max_tokens,
            think=chosen_think,
            model=model,
            auth_header=auth_header,
            temperature=sampling.get("temperature"),
            top_p=sampling.get("top_p"),
            top_k=sampling.get("top_k"),
            min_p=sampling.get("min_p"),
            presence_penalty=sampling.get("presence_penalty"),
            repetition_penalty=sampling.get("repetition_penalty"),
            sampling_source=sampling_source,
            stream=effective_stream,
            thinking_style=thinking_style,
            thinking_control_flag=effective_thinking_control,
            server_honors_api_flags=server_honors_api_flags,
            reasoning_effort=reasoning_effort,
            thinking_budget_tokens=thinking_budget_tokens,
            client_thinking_budget=client_thinking_budget,
            model_card=model_card,
            card_source=card_source,
            card_stem=card_stem,
        )
        graded = cfg["grade"](case, row)
        row["pass"] = graded.get("pass", False)
        row["graded"] = graded
        rows.append(row)
        print(format_row(idx, row, graded), flush=True)
        if idx == 1 and not no_fail_fast and _row_is_unreachable(row):
            print(
                f"\n[fizbench] sweep aborted — server at {url} appears "
                f"unreachable (case 1 raised {row.get('error')!r}). "
                "Pass --no-fail-fast to keep going anyway.",
                file=sys.stderr,
                flush=True,
            )
            return None, True

    scored_rows = [r for r in rows if not _longctx.is_skipped_ctx_limit_row(r)]
    skipped_n = len(rows) - len(scored_rows)
    pass_n = sum(1 for r in scored_rows if r["pass"])
    rate = 100 * pass_n / len(scored_rows) if scored_rows else 0.0
    walls = [r.get("wall_seconds") or 0 for r in scored_rows]
    wall_total = sum(walls)
    wall_median = statistics.median(walls) if walls else 0.0
    skip_suffix = f" skipped_ctx_limit={skipped_n}" if skipped_n else ""
    print(
        f"[fizbench] area={area} pass_rate={rate:.2f}% "
        f"({pass_n}/{len(scored_rows)}){skip_suffix} wall_total={wall_total:.0f}s",
        flush=True,
    )

    requested_mode = "think" if chosen_think else "nothink"
    honored, contradicting = verify_thinking_control(scored_rows, requested_mode)
    injection_summary = _summarize_injection(scored_rows)
    if not honored:
        host = url.split("://", 1)[1].split("/", 1)[0] if "://" in url else url
        print(
            f"[fizbench] WARNING: thinking control not honored at {host} — "
            f"{contradicting}/{len(scored_rows)} rows in {requested_mode} mode have "
            f"non-empty reasoning. Consider --prompt-thinking-control=on or "
            f"pick a model card with an explicit thinking_control block.",
            file=sys.stderr,
            flush=True,
        )

    terse = _terse_rows(rows)
    ttfts = [
        r["ttft_seconds"] for r in scored_rows if isinstance(r.get("ttft_seconds"), int | float)
    ]
    ttft_median = statistics.median(ttfts) if ttfts else None
    cached_vals = [
        r["cached_read_tokens"] for r in scored_rows if isinstance(r.get("cached_read_tokens"), int)
    ]
    cached_total = sum(cached_vals) if cached_vals else None
    reasoning_vals = [
        r["reasoning_tokens"] for r in scored_rows if isinstance(r.get("reasoning_tokens"), int)
    ]
    reasoning_total = sum(reasoning_vals) if reasoning_vals else None
    area_payload: dict[str, Any] = {
        "fizbench_version": __version__,
        "area": area,
        "url": url,
        "model": model,
        "think": chosen_think,
        "stream": effective_stream,
        "thinking_style": _resolved_thinking_style(scored_rows, thinking_style),
        "max_tokens": chosen_max_tokens,
        "n": len(scored_rows),
        "n_total": len(rows),
        "skipped_ctx_limit": skipped_n,
        "pass": pass_n,
        "pass_rate": rate,
        "wall_total": wall_total,
        "wall_median": wall_median,
        "ttft_median": ttft_median,
        "cached_read_tokens_total": cached_total,
        "reasoning_tokens_total": reasoning_total,
        "thinking_control_requested": requested_mode,
        "thinking_control_honored": honored,
        "contradicting_rows": contradicting,
        "thinking_control_injection": injection_summary,
        "rows": terse,
    }
    if _grader_version(area):
        area_payload["grader_version"] = _grader_version(area)
        area_payload["reasoning_max_tokens"] = reasoning_max_tokens
    if area == "longctx" or max_ctx is not None or skipped_n:
        area_payload["max_ctx"] = max_ctx
        area_payload["max_ctx_source"] = max_ctx_source
    (out_root / f"{area}.json").write_text(json.dumps(area_payload, indent=2))
    summary_row: dict[str, Any] = {
        "area": area,
        "n": len(scored_rows),
        "pass": pass_n,
        "rate": rate,
        "wall_total": wall_total,
        "wall_median": wall_median,
        "ttft_median": ttft_median,
        "cached_read_tokens_total": cached_total,
        "reasoning_tokens_total": reasoning_total,
    }
    if skipped_n:
        summary_row["n_total"] = len(rows)
        summary_row["skipped_ctx_limit"] = skipped_n
    return summary_row, False


def write_sweep_summary(
    out_root: Path,
    *,
    name: str,
    url: str,
    model: str,
    summary_areas: list[dict[str, Any]],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write ``_summary.json`` + ``_summary.md`` to ``out_root`` and return the JSON payload.

    ``extra`` is shallow-merged into the JSON payload — used by the
    snapshot subcommand to record ``level`` next to the area roll-up so
    downstream tools (``submit-baseline``) can validate the snapshot
    against the requested tier.
    """
    summary: dict[str, Any] = {
        "fizbench_version": __version__,
        "name": name,
        "url": url,
        "model": model,
        "areas": summary_areas,
    }
    if extra:
        summary.update(extra)
    (out_root / "_summary.json").write_text(json.dumps(summary, indent=2))

    md_lines = [
        f"# fizbench sweep — {name}",
        "",
        f"- url:   `{url}`",
        f"- model: `{model}`",
        f"- fizbench v{__version__}",
        "",
        "| area | n | pass | rate | wall_total | wall_median | ttft_median | cached_tok | reasoning_tok |",
        "|------|---|------|------|------------|-------------|-------------|------------|---------------|",
    ]
    for a in summary_areas:
        ttft_s = a.get("ttft_median")
        ttft_str = f"{ttft_s * 1000:.0f}ms" if isinstance(ttft_s, int | float) else "—"
        cached_val = a.get("cached_read_tokens_total")
        cached_str = str(cached_val) if isinstance(cached_val, int) else "—"
        reason_val = a.get("reasoning_tokens_total")
        reason_str = str(reason_val) if isinstance(reason_val, int) else "—"
        md_lines.append(
            f"| {a['area']} | {a['n']} | {a['pass']} | "
            f"{a['rate']:.1f}% | {a['wall_total']:.0f}s | {a['wall_median']:.1f}s | "
            f"{ttft_str} | {cached_str} | {reason_str} |"
        )
    (out_root / "_summary.md").write_text("\n".join(md_lines) + "\n")
    return summary


def _run_sweep(args) -> int:
    """Run every stdlib area in sequence, write per-area + combined JSON.

    Layout:
        <out_dir>/<name>/
            ds4-eval.json
            code.json
            longctx.json
            agent.json
            forge.json       # only when [forge] is installed; skipped with a hint otherwise
            _summary.json    # {areas: [{area, n, pass, rate, wall_s}, ...]}
            _summary.md
    """
    import datetime as _dt

    name = args.name or _dt.date.today().isoformat() + "-sweep"
    out_root = args.out_dir / name
    out_root.mkdir(parents=True, exist_ok=True)

    # The set of areas to run is supplied by main() in args.areas_list
    # (computed from --areas, with back-compat for --area).
    sweep_areas = list(args.areas_list)
    forge_ok, forge_reason = _forge_available()
    try:
        auth_header = _resolve_auth_header(args, on_empty="error")
    except _AuthEnvEmpty as e:
        print(str(e), file=sys.stderr)
        return 2

    print(
        f"[fizbench] sweep name={name} "
        f"areas={','.join(sweep_areas)} url={args.url} model={args.model} "
        f"out={out_root}",
        flush=True,
    )

    if "forge" in sweep_areas and not forge_ok:
        print(
            f"[fizbench] forge: skipped — {forge_reason}",
            file=sys.stderr,
            flush=True,
        )
        sweep_areas = [a for a in sweep_areas if a != "forge"]

    summary_areas: list[dict[str, Any]] = []
    for area in sweep_areas:
        if area == "forge":
            row = _run_forge_area_to_dir(
                out_root=out_root,
                url=args.url,
                model=args.model,
                auth_header=auth_header,
                timeout=args.timeout,
                max_tokens=args.max_tokens,
                questions=args.questions,
                transport=getattr(args, "forge_transport", "auto"),
                think=args.think,
                thinking_style=getattr(args, "thinking_style", "auto"),
                reasoning_effort=getattr(args, "reasoning_effort", "high"),
                thinking_budget_tokens=getattr(args, "thinking_budget_tokens", None),
                model_card=getattr(args, "resolved_card", None),
                server_honors_api_flags=getattr(args, "server_honors_api_flags", False),
            )
            if row is not None:
                summary_areas.append(row)
            continue
        if area == "agent_recorded":
            row, aborted = _run_agent_recorded_to_dir(
                out_root=out_root,
                url=args.url,
                model=args.model,
                auth_header=auth_header,
                timeout=args.timeout,
                max_tokens=args.max_tokens,
                questions=args.questions,
                restart_between_cases=getattr(args, "agent_recorded_restart", True),
                replay_mode=getattr(args, "agent_recorded_replay_mode", "sequential"),
            )
            if aborted:
                return 3
            if row is not None:
                summary_areas.append(row)
            continue

        row, aborted = _run_standard_area_to_dir(
            area,
            out_root=out_root,
            url=args.url,
            model=args.model,
            auth_header=auth_header,
            timeout=args.timeout,
            max_tokens=args.max_tokens,
            reasoning_max_tokens=getattr(args, "reasoning_max_tokens", None),
            think=args.think,
            sampling=getattr(args, "sampling", {}),
            sampling_source=getattr(args, "sampling_source", "none"),
            sampling_resolver=getattr(args, "sampling_resolver", None),
            questions=args.questions,
            no_fail_fast=args.no_fail_fast,
            prompt_thinking_control=getattr(args, "prompt_thinking_control", "off"),
            server_honors_api_flags=getattr(args, "server_honors_api_flags", False),
            stream=getattr(args, "stream", False),
            thinking_style=getattr(args, "thinking_style", "auto"),
            longctx_tier=getattr(args, "longctx_tier", "full"),
            reasoning_effort=getattr(args, "reasoning_effort", "high"),
            thinking_budget_tokens=getattr(args, "thinking_budget_tokens", None),
            client_thinking_budget=getattr(args, "client_thinking_budget", None),
            model_card=getattr(args, "resolved_card", None),
            card_source=getattr(args, "card_source", None),
            card_stem=getattr(args, "card_stem", None),
            max_ctx=getattr(args, "effective_max_ctx", None),
            max_ctx_source=getattr(args, "max_ctx_source", None),
        )
        if aborted:
            return 3
        if row is not None:
            summary_areas.append(row)

    # Called for its side effect: writes _summary.json / _summary.md under
    # out_root. The returned payload is not needed here.
    write_sweep_summary(
        out_root,
        name=name,
        url=args.url,
        model=args.model,
        summary_areas=summary_areas,
    )

    md_text = (out_root / "_summary.md").read_text()
    print(f"\n[fizbench] sweep complete → {out_root}", flush=True)
    print(md_text.rstrip(), flush=True)
    return 0
