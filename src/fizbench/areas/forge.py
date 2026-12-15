"""Forge tool-calling evaluation area for ``--area forge``.

Supports two transports:

  * ``openai``    — Native stdlib OpenAI ``/v1/chat/completions`` tool-calling
                    transport (``tools``, ``tool_choice``, ``tool_calls``,
                    ``role="tool"`` results, plus ``call:<verb>{...}`` fallback).
                    Works with ZERO third-party dependencies on local servers
                    (``ds4``, ``QEngine``, ``llama.cpp``, ``omlx``) and hosted
                    OpenAI/Grok/OpenRouter endpoints.
  * ``anthropic`` — Optional Anthropic Messages SDK transport (``fizbench[forge]``).

When ``pydantic`` / ``forge_eval`` are installed, the ``openai`` transport can
drive ``forge_eval``'s full scenario suite via ``_RecordingOpenAIClient``; in a
bare stdlib-only core install (``dependencies = []``), it runs the built-in
stdlib OpenAI multi-turn tool-calling scenarios with identical row/iteration
telemetry.
"""

from __future__ import annotations

import itertools
import json
import re
import sys
import time as _time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fizbench._thinking import (
    apply_thinking_style,
    resolve_anthropic_thinking_budget,
    resolve_thinking_style,
)
from fizbench._urls import normalize_base_url
from fizbench.runner import _extract_timings, extract_token_details

# Pattern for ``call:<verb>{`` openers. The verb part allows snake_case,
# kebab-case, dotted, or namespaced (``ns:verb``) names — same alphabet
# as ``_CALL_INVOCATION`` in fizbench.areas.agent.
#
# The leading prefix accepts ``^`` (start), whitespace, common punctuation,
# OR an underscore. The underscore is required to handle a SentencePiece
# tokenizer-residual artifact post-bragi-channel-routing where the gemma
# server occasionally emits raw tokens like ``_call:foo{...}``. Matching
# ``\bcall:`` would miss these because ``_`` is a word char and the word-
# boundary ``\b`` does not fire between ``_`` and ``c``. Verified 2026-05-31
# against gemma-4-26b smoke test on lucebox-hub:cuda12 @ 8039911.
_CALL_OPEN = re.compile(r"(?:^|(?<=[\s,;:\(\[\{\}\)\]\>_]))call:([A-Za-z0-9_.:-]+)\s*\{")


def _balanced_braces_end(text: str, start: int) -> int | None:
    """Return the index *after* the closing ``}`` that matches ``text[start] == '{'``.

    Respects nesting and skips over string literals (single + double
    quoted, with backslash escapes). Returns ``None`` if no matching
    close brace is found.
    """
    depth = 0
    i = start
    n = len(text)
    in_str: str | None = None  # None or one of ", '
    while i < n:
        ch = text[i]
        if in_str is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _coerce_relaxed_json(payload: str) -> Any:
    """Parse a relaxed JSON5-ish arg block (unquoted keys, etc.).

    The plain-text tool emissions look like ``{country: "France"}`` —
    valid JSON5 but not strict JSON. Strategy:

    1. Try ``json.loads`` first (covers cases where the model happens to
       emit valid JSON).
    2. Else quote bare keys (``foo:`` → ``"foo":``) and retry.
    3. If parsing still fails, raise ``ValueError`` so the caller can
       drop the invocation without crashing the bench.
    """
    payload = payload.strip()
    try:
        return json.loads(payload)
    except (json.JSONDecodeError, ValueError):
        pass

    # Permissive pass: quote bare keys. The regex matches an identifier
    # followed by ``:`` only when it isn't already inside a string. We
    # walk the text and skip string contents to avoid mangling values.
    #
    # When we open a single-quoted string we emit a ``"`` for the opener,
    # then re-emit each inner char verbatim (un-escaping a ``\'`` to a
    # literal apostrophe and escaping any bare ``"`` to ``\"``) until we
    # hit the matching close ``'``, which we again rewrite to ``"``. This
    # keeps payloads like ``{q: "it's time"}`` intact — a global
    # ``.replace("'", '"')`` would convert the apostrophe inside the
    # double-quoted value and break parsing.
    out: list[str] = []
    i = 0
    n = len(payload)
    in_str: str | None = None
    while i < n:
        ch = payload[i]
        if in_str is not None:
            if ch == "\\" and i + 1 < n:
                nxt = payload[i + 1]
                if in_str == "'" and nxt == "'":
                    # \' inside a single-quoted string → literal apostrophe
                    out.append("'")
                elif in_str == "'" and nxt == '"':
                    # \" inside a single-quoted string → must escape for double-quoted JSON
                    out.append('\\"')
                else:
                    out.append(ch)
                    out.append(nxt)
                i += 2
                continue
            if ch == in_str:
                # Close: emit the appropriate close char (always " for JSON).
                out.append('"')
                in_str = None
                i += 1
                continue
            if in_str == "'" and ch == '"':
                # Bare double quote inside a single-quoted string must be escaped.
                out.append('\\"')
                i += 1
                continue
            out.append(ch)
            i += 1
            continue
        if ch in ('"', "'"):
            # Normalize single-quoted strings to double-quoted so json.loads accepts them.
            if ch == "'":
                out.append('"')
                in_str = "'"
            else:
                out.append(ch)
                in_str = ch
            i += 1
            continue
        # Try to match a bare identifier followed by optional whitespace + ':'
        m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)(\s*:)", payload[i:])
        if m and (not out or out[-1] not in ('"',)):
            out.append('"')
            out.append(m.group(1))
            out.append('"')
            out.append(m.group(2))
            i += m.end()
            continue
        out.append(ch)
        i += 1

    return json.loads("".join(out))


def _strip_plain_text_tool_calls(text: str) -> str:
    """Remove every full ``call:<verb>{...}`` span from *text*.

    Used to clean a model's narrative reasoning before echoing it back
    as the assistant message that precedes a synthesized tool call —
    without this, the conversation history accumulates duplicate signal
    (the structured tool_use AND its plain-text twin) and re-train the
    model toward the wrong shape inside a single scenario.
    """
    if not text:
        return text
    out: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        m = _CALL_OPEN.search(text, pos)
        if m is None:
            out.append(text[pos:])
            break
        out.append(text[pos : m.start()])
        brace_open = m.end() - 1
        brace_end = _balanced_braces_end(text, brace_open)
        if brace_end is None:
            # Unbalanced — leave the rest as-is (we couldn't have
            # synthesized a ToolCall from this span anyway).
            out.append(text[m.start() :])
            break
        pos = brace_end
    return "".join(out)


def _parse_plain_text_tool_calls(text: str) -> list[dict[str, Any]]:
    """Extract ``call:<verb>{args}`` invocations from a plain-text response.

    Returns a list of ``{"name": <verb>, "input": <dict>}`` dicts —
    same shape as Anthropic ``tool_use`` content blocks minus the SDK
    object overhead — preserving emission order. The caller wraps each
    entry in a ``ToolCall`` (forge-internal type) or a record dict
    (snapshot ``tool_calls`` field).

    Malformed args (unparseable even after the permissive pass) cause
    that single invocation to be dropped — no exception escapes, no
    placeholder tool_use is synthesized. This keeps a partially-mangled
    response from crashing the bench while still surfacing the
    correctly-formatted calls that precede or follow it.
    """
    if not text:
        return []
    results: list[dict[str, Any]] = []
    pos = 0
    while True:
        m = _CALL_OPEN.search(text, pos)
        if m is None:
            break
        name = m.group(1)
        brace_open = m.end() - 1  # index of the '{' itself
        brace_end = _balanced_braces_end(text, brace_open)
        if brace_end is None:
            # Unbalanced — stop scanning (the rest of the text can't
            # reliably contain more calls if we got the bracket count
            # wrong).
            break
        payload = text[brace_open + 1 : brace_end - 1]
        try:
            args = _coerce_relaxed_json("{" + payload + "}")
            if not isinstance(args, dict):
                raise ValueError("tool args must be a JSON object")
        except (ValueError, json.JSONDecodeError):
            # Drop this invocation, keep scanning past it.
            pos = brace_end
            continue
        results.append({"name": name, "input": args})
        pos = brace_end
    return results


# Vendored forge_eval lives next to this module (one level up, under
# fixtures/). Insert the fixtures dir on sys.path so the package
# imports as ``forge_eval`` without polluting site-packages.
_FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
if str(_FIXTURES_DIR) not in sys.path:
    sys.path.insert(0, str(_FIXTURES_DIR))


def _forge_anthropic_finish_reason(stop_reason: str | None) -> str | None:
    """Map Anthropic stop_reason → OpenAI-shape finish_reason.

    Lets forge rows share the ds4-eval row schema's finish_reason
    field. Anthropic's lexicon:
      end_turn       → stop
      max_tokens     → length
      tool_use       → tool_calls
      stop_sequence  → stop
    """
    return {
        "end_turn": "stop",
        "stop_sequence": "stop",
        "max_tokens": "length",
        "tool_use": "tool_calls",
    }.get(stop_reason or "", stop_reason)


def _forge_extract_timings(raw_usage: dict[str, Any] | None) -> dict[str, Any] | None:
    """Pluck usage.timings from a raw Anthropic-shape usage dict.

    dflash-style servers attach ``prefill_ms`` / ``decode_ms`` /
    ``decode_tokens_per_sec`` inside ``usage.timings``; native
    Anthropic does not. Returns None when the server doesn't surface
    them so downstream aggregation can no-op cleanly.
    """
    if not isinstance(raw_usage, dict):
        return None
    timings = raw_usage.get("timings")
    if not isinstance(timings, dict):
        return None
    out: dict[str, Any] = {}
    for k in ("prefill_ms", "decode_ms", "decode_tokens_per_sec", "prefill_tokens_per_sec"):
        if k in timings:
            out[k] = timings[k]
    return out or None


def _forge_aggregate_timings(per_call: list[dict[str, Any] | None]) -> dict[str, Any] | None:
    """Sum per-iteration timings into a scenario-level summary.

    Each forge scenario makes N sequential ``send()`` calls. We add the
    per-call ``prefill_ms`` / ``decode_ms`` and recompute the
    tokens-per-sec from the totals so the scenario row carries a
    comparable timing block (rather than the last call's timings).
    """
    valid = [t for t in per_call if isinstance(t, dict) and t]
    if not valid:
        return None
    prefill_ms = sum(float(t.get("prefill_ms") or 0) for t in valid)
    decode_ms = sum(float(t.get("decode_ms") or 0) for t in valid)
    # Aggregate tok/s recomputed at top-level after we know total tokens.
    return {
        "prefill_ms": round(prefill_ms, 1) if prefill_ms else 0.0,
        "decode_ms": round(decode_ms, 1) if decode_ms else 0.0,
        "n_calls": len(valid),
    }


_USAGE_ATTRS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "cached_read_tokens",
    "cached_tokens",
    "prompt_cached_tokens",
    "reasoning_tokens",
    "thinking_tokens",
    "timings",
    "prompt_tokens_details",
    "completion_tokens_details",
    "input_tokens_details",
    "output_tokens_details",
)


def _extract_anthropic_usage_dict(response: Any) -> dict[str, Any] | None:
    """Extract a plain usage dict from an Anthropic response or mock object."""
    model_dump = getattr(response, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump()
            if isinstance(dumped, dict) and isinstance(dumped.get("usage"), dict):
                return dumped["usage"]
        except Exception:
            pass
    usage = getattr(response, "usage", None)
    if isinstance(usage, dict):
        return dict(usage)
    if usage is None:
        return None
    usage_dump = getattr(usage, "model_dump", None)
    if callable(usage_dump):
        try:
            dumped_u = usage_dump()
            if isinstance(dumped_u, dict):
                return dumped_u
        except Exception:
            pass
    raw: dict[str, Any] = {}
    if hasattr(usage, "__dict__"):
        raw.update({k: v for k, v in vars(usage).items() if not k.startswith("_")})
    for attr in _USAGE_ATTRS:
        if attr not in raw and hasattr(usage, attr):
            raw[attr] = getattr(usage, attr)
    return raw or None


def _aggregate_forge_telemetry(iterations: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum token telemetry and timings across a scenario's iterations."""
    prompt_vals = [
        int(it["prompt_tokens"]) for it in iterations if it.get("prompt_tokens") is not None
    ]
    comp_vals = [
        int(it["completion_tokens"]) for it in iterations if it.get("completion_tokens") is not None
    ]
    cached_vals = [
        it["cached_read_tokens"]
        for it in iterations
        if isinstance(it.get("cached_read_tokens"), int)
        and not isinstance(it.get("cached_read_tokens"), bool)
    ]
    reason_vals = [
        it["reasoning_tokens"]
        for it in iterations
        if isinstance(it.get("reasoning_tokens"), int)
        and not isinstance(it.get("reasoning_tokens"), bool)
    ]
    return {
        "prompt_tokens": sum(prompt_vals) if prompt_vals else None,
        "completion_tokens": sum(comp_vals) if comp_vals else None,
        "cached_read_tokens": sum(cached_vals) if cached_vals else None,
        "reasoning_tokens": sum(reason_vals) if reason_vals else None,
        "timings": _forge_aggregate_timings([it.get("timings") for it in iterations]),
    }


def _resolve_forge_transport(url: str, transport: str) -> str:
    """Resolve ``auto|openai|anthropic`` to ``openai`` or ``anthropic``."""
    t = (transport or "auto").strip().lower()
    if t in {"openai", "anthropic"}:
        return t
    if t != "auto":
        raise SystemExit(
            f"[fizbench] --forge-transport must be auto, openai, or anthropic (got {transport!r})"
        )
    if "anthropic.com" in (url or "").lower():
        try:
            import anthropic  # noqa: F401

            return "anthropic"
        except ImportError:
            pass
    return "openai"


def _openai_post_chat(
    *,
    url: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    max_tokens: int,
    timeout_s: int,
    auth_header: str,
    think: bool = False,
    thinking_style: str | None = None,
    reasoning_effort: str = "high",
    thinking_budget_tokens: int | None = None,
) -> tuple[dict[str, Any], int, float]:
    """POST one OpenAI ``/v1/chat/completions`` turn via stdlib urllib.

    ``thinking_style`` carries the *resolved* wire style (``openai``,
    ``anthropic``, ``qwen``, or ``off``); when given, the single
    provider-appropriate thinking parameter is attached exactly like
    :func:`fizbench.runner.run_case` does — including ``reasoning_effort`` /
    ``thinking_budget_tokens`` so ``--reasoning-effort`` / ``--thinking-budget-tokens``
    reach the wire on every transport (item 152 sol S1 / F2) — so explicit
    ``--think`` / ``--no-think`` behaves identically across areas
    (item 152 P4A-1).
    """
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": int(max_tokens),
        "stream": False,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    if thinking_style:
        apply_thinking_style(
            body,
            style=thinking_style,
            think=think,
            reasoning_effort=reasoning_effort,
            thinking_budget_tokens=thinking_budget_tokens,
        )

    headers = {"Content-Type": "application/json"}
    if auth_header:
        headers["Authorization"] = auth_header

    req = urllib.request.Request(
        normalize_base_url(url) + "/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
    )
    t0 = _time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = json.loads(resp.read())
            status = int(getattr(resp, "status", 200) or 200)
    except urllib.error.HTTPError as exc:
        wall = round(_time.perf_counter() - t0, 4)
        reason = getattr(exc, "reason", "") or "HTTP Error"
        context_overflow = False
        try:
            sample = exc.read(4096)
            if sample and exc.code in (400, 413, 422):
                body_lower = sample.decode("utf-8", errors="replace").lower()
                if "context" in body_lower or "too long" in body_lower or "max_ctx" in body_lower:
                    context_overflow = True
        except Exception:
            pass
        raise _OpenAIHTTPError(exc.code, reason, wall, context_overflow=context_overflow) from exc
    except Exception as exc:
        wall = round(_time.perf_counter() - t0, 4)
        raise _OpenAITransportError(f"{type(exc).__name__}: {exc}", wall) from exc
    wall = round(_time.perf_counter() - t0, 4)
    return raw, status, wall


class _OpenAIHTTPError(RuntimeError):
    def __init__(
        self,
        status_code: int,
        reason: str,
        wall_s: float,
        *,
        context_overflow: bool = False,
    ) -> None:
        super().__init__(f"HTTP {status_code}: {reason}")
        self.status_code = status_code
        self.wall_s = wall_s
        self.context_overflow = context_overflow


class _OpenAITransportError(RuntimeError):
    def __init__(self, message: str, wall_s: float) -> None:
        super().__init__(message)
        self.wall_s = wall_s


def _parse_openai_tool_calls(
    msg: dict[str, Any],
    text_content: str,
    *,
    syn_counter: Iterator[int] | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Extract tool calls from OpenAI ``message.tool_calls`` or plain-text fallback.

    Returns ``(parsed_calls, used_native_tool_calls)`` where each item has
    ``{"id": str, "name": str, "arguments": dict}``.
    """
    raw_calls = msg.get("tool_calls") or []
    parsed: list[dict[str, Any]] = []
    if isinstance(raw_calls, list) and raw_calls:
        for idx, tc in enumerate(raw_calls):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            name = fn.get("name") or tc.get("name")
            if not isinstance(name, str) or not name:
                continue
            raw_args = fn.get("arguments")
            if isinstance(raw_args, dict):
                args_dict = raw_args
            elif isinstance(raw_args, str):
                try:
                    loaded = json.loads(raw_args) if raw_args.strip() else {}
                except ValueError:
                    loaded = _coerce_relaxed_json(raw_args)
                if not isinstance(loaded, dict):
                    raise ValueError(f"tool {name!r} arguments must decode to an object")
                args_dict = loaded
            else:
                args_dict = {}
            call_id = tc.get("id")
            if not isinstance(call_id, str) or not call_id:
                call_id = f"call_{idx + 1}"
            parsed.append({"id": call_id, "name": name, "arguments": args_dict})
        if parsed:
            return parsed, True

    if text_content:
        syn = _parse_plain_text_tool_calls(text_content)
        if syn:
            counter = syn_counter if syn_counter is not None else itertools.count(1)
            return [
                {
                    "id": f"syn_call_{next(counter)}",
                    "name": item["name"],
                    "arguments": item["input"],
                }
                for item in syn
            ], False

    return [], False


def _native_anthropic_wire_style(resolved_style: str) -> str:
    """Style label for rows/summary when the native Anthropic wire sends ``thinking``."""
    return "anthropic" if resolved_style != "off" else "off"


def _anthropic_blocks_from_response(response: Any) -> list[dict[str, Any]]:
    """Extract signed ``thinking`` / ``redacted_thinking`` blocks unchanged."""
    blocks: list[dict[str, Any]] = []
    for block in getattr(response, "content", None) or []:
        btype = getattr(block, "type", None)
        if btype == "thinking":
            entry: dict[str, Any] = {
                "type": "thinking",
                "thinking": getattr(block, "thinking", ""),
            }
            signature = getattr(block, "signature", None)
            if signature is not None:
                entry["signature"] = signature
            blocks.append(entry)
        elif btype == "redacted_thinking":
            blocks.append(
                {
                    "type": "redacted_thinking",
                    "data": getattr(block, "data", ""),
                }
            )
    return blocks


def _assistant_tool_turn_key(msg: dict[str, Any]) -> tuple[str, ...] | None:
    """Ordered tuple of emitted ``tool_use`` / ``tool_calls`` IDs for one assistant turn."""
    if msg.get("role") != "assistant" or not msg.get("tool_calls"):
        return None
    ids: list[str] = []
    for tc in msg["tool_calls"]:
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if isinstance(tid, str) and tid:
            ids.append(tid)
    return tuple(ids) if ids else None


def _tool_use_ids_from_native_response(response: Any) -> tuple[str, ...] | None:
    """Native ``tool_use`` block IDs from an Anthropic response (synthesis excluded)."""
    tool_ids: list[str] = []
    for block in getattr(response, "content", None) or []:
        if getattr(block, "type", None) != "tool_use":
            continue
        tid = getattr(block, "id", None)
        if isinstance(tid, str) and tid:
            tool_ids.append(tid)
    return tuple(tool_ids) if tool_ids else None


def _inject_anthropic_thinking_blocks(
    messages: list[dict[str, Any]],
    blocks_by_turn: dict[tuple[str, ...], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Attach prior-turn Anthropic thinking blocks keyed by tool-call identity."""
    if not blocks_by_turn:
        return messages
    enriched: list[dict[str, Any]] = []
    for msg in messages:
        patched = dict(msg)
        key = _assistant_tool_turn_key(msg)
        if key is not None:
            blocks = blocks_by_turn.get(key)
            if blocks:
                patched["anthropic_content_blocks"] = blocks
        enriched.append(patched)
    return enriched


def _forge_row_failure_origin(err: str | None, http_status: int | None) -> str | None:
    if not err and http_status is None:
        return None
    if isinstance(http_status, int) and http_status != 200:
        return "infra"
    if err:
        err_s = str(err)
        if "ToolArgParseError" in err_s:
            return "grading"
        if err_s.startswith(("TimeoutError", "URLError", "ConnectionError", "OSError")):
            return "infra"
    if isinstance(http_status, int) and http_status == 200:
        return "grading"
    return "infra" if err else None


def _run_stdlib_openai_forge(
    *,
    url: str,
    model: str,
    max_tokens: int,
    timeout_s: int,
    auth_header: str,
    tags: list[str] | None = None,
    names: list[str] | None = None,
    questions: int | None = None,
    think: bool = False,
    thinking_style: str | None = None,
    reasoning_effort: str = "high",
    thinking_budget_tokens: int | None = None,
    max_cases: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run built-in multi-turn OpenAI tool-calling scenarios using stdlib only."""
    scenarios = _build_stdlib_forge_scenarios()
    if tags:
        tagset = set(tags)
        scenarios = [s for s in scenarios if tagset & set(s["tags"])]
    if names:
        nameset = set(names)
        scenarios = [s for s in scenarios if s["name"] in nameset]
    if questions:
        scenarios = scenarios[:questions]
    if max_cases is not None:
        # --max-cases on this sequential runner matches BudgetTracker
        # semantics: stop before starting case N+1 == a deterministic
        # leading slice of the (already filtered) scenario order.
        scenarios = scenarios[:max_cases]

    if not scenarios:
        return [], {
            "n_scenarios": 0,
            "n_pass": 0,
            "pass_rate": 0.0,
            "transport": "openai",
            "think": bool(think),
            "thinking_style": thinking_style,
            "wall_seconds": 0.0,
        }

    rows: list[dict[str, Any]] = []
    n_pass = 0

    for sc in scenarios:
        state = dict(sc.get("initial_state") or {})
        call_history: list[tuple[str, dict[str, Any]]] = []
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sc["system"]},
            {"role": "user", "content": sc["user"]},
        ]
        tools = sc["tools"]
        iterations: list[dict[str, Any]] = []
        syn_counter = itertools.count(1)
        t0 = _time.perf_counter()
        err: str | None = None
        final_text = ""

        for _turn in range(int(sc.get("max_turns", 6))):
            record: dict[str, Any] = {
                "wall_s": 0.0,
                "http_status": None,
                "finish_reason": None,
                "stop_reason": None,
                "prompt_tokens": None,
                "completion_tokens": None,
                "cached_read_tokens": None,
                "reasoning_tokens": None,
                "tool_calls": [],
                "prompt": json.dumps(messages, ensure_ascii=False, default=str),
                "output": "",
                "reasoning_content": "",
                "timings": None,
                "raw_usage": None,
                "error": None,
            }
            try:
                raw, status, wall_turn = _openai_post_chat(
                    url=url,
                    model=model,
                    messages=messages,
                    tools=tools,
                    max_tokens=max_tokens,
                    timeout_s=timeout_s,
                    auth_header=auth_header,
                    think=think,
                    thinking_style=thinking_style,
                    reasoning_effort=reasoning_effort,
                    thinking_budget_tokens=thinking_budget_tokens,
                )
            except _OpenAIHTTPError as exc:
                record["wall_s"] = exc.wall_s
                record["http_status"] = exc.status_code
                record["error"] = str(exc)
                if exc.context_overflow:
                    record["context_overflow"] = True
                iterations.append(record)
                err = str(exc)
                break
            except _OpenAITransportError as exc:
                record["wall_s"] = exc.wall_s
                record["error"] = str(exc)
                iterations.append(record)
                err = str(exc)
                break

            record["wall_s"] = wall_turn
            record["http_status"] = status
            choice = (raw.get("choices") or [{}])[0]
            msg = choice.get("message", {}) if isinstance(choice, dict) else {}
            usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
            timings = _extract_timings(usage, raw)
            cached_tok, reason_tok = extract_token_details(usage, timings)
            record["prompt_tokens"] = usage.get("prompt_tokens")
            record["completion_tokens"] = usage.get("completion_tokens")
            record["cached_read_tokens"] = cached_tok
            record["reasoning_tokens"] = reason_tok
            record["raw_usage"] = usage or None
            record["timings"] = timings
            record["finish_reason"] = (
                choice.get("finish_reason") if isinstance(choice, dict) else None
            )
            record["stop_reason"] = record["finish_reason"]

            text_content = msg.get("content") or ""
            try:
                calls, used_native = _parse_openai_tool_calls(
                    msg, text_content, syn_counter=syn_counter
                )
            except ValueError as exc:
                record["output"] = text_content
                record["error"] = f"ToolArgParseError: {exc}"
                iterations.append(record)
                err = record["error"]
                break

            if not calls:
                record["output"] = text_content
                iterations.append(record)
                final_text = text_content
                break

            cleaned_text = (
                text_content if used_native else _strip_plain_text_tool_calls(text_content).strip()
            )
            record["reasoning_content"] = msg.get("reasoning_content") or cleaned_text
            record["tool_calls"] = [{"name": c["name"], "arguments": c["arguments"]} for c in calls]
            iterations.append(record)

            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": cleaned_text or None,
                "tool_calls": [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": json.dumps(c["arguments"]),
                        },
                    }
                    for c in calls
                ],
            }
            messages.append(assistant_msg)
            for c in calls:
                call_history.append((c["name"], c["arguments"]))
                tool_out = sc["dispatch"](c["name"], c["arguments"], state)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": c["id"],
                        "name": c["name"],
                        "content": json.dumps(tool_out),
                    }
                )
        else:
            err = "MaxTurnsExceeded"

        wall = round(_time.perf_counter() - t0, 3)
        if err is None:
            ok, reason = sc["verify"](call_history, final_text, state)
            if not ok:
                err = reason or "VerificationFailed"
        else:
            ok = False

        if ok:
            n_pass += 1

        agg = _aggregate_forge_telemetry(iterations)
        last_status = iterations[-1].get("http_status") if iterations else None
        failure_origin = _forge_row_failure_origin(err, last_status)
        row_out: dict[str, Any] = {
            "case_id": sc["name"],
            "source": "forge-openai",
            "kind": "forge-scenario",
            "transport": "openai",
            "think": bool(think),
            "thinking_style": thinking_style,
            "pass": ok,
            "graded": {
                "pass": ok,
                "given": "ok" if ok else (err or "failed"),
                "correct": "no error_type",
                "status": "passed" if ok else "failed",
            },
            "wall_seconds": wall,
            "iterations": iterations,
            **agg,
            "error": err,
            "http_status": last_status,
            "finish_reason": iterations[-1].get("finish_reason") if iterations else None,
        }
        if failure_origin is not None:
            row_out["failure_origin"] = failure_origin
        if iterations and iterations[-1].get("context_overflow"):
            row_out["context_overflow"] = True
        rows.append(row_out)

    return rows, {
        "n_scenarios": len(rows),
        "n_pass": n_pass,
        "pass_rate": 100 * n_pass / len(rows) if rows else 0.0,
        "transport": "openai",
        "think": bool(think),
        "thinking_style": thinking_style,
        "wall_seconds": round(sum(float(r.get("wall_seconds") or 0.0) for r in rows), 3),
    }


def _build_stdlib_forge_scenarios() -> list[dict[str, Any]]:
    """Build deterministic stdlib-only multi-turn OpenAI tool-calling scenarios."""

    def _tool(
        name: str, description: str, properties: dict[str, Any], required: list[str]
    ) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            },
        }

    # 1. Sequential 2-step lookup
    def _d_basic(name: str, args: dict[str, Any], _state: dict[str, Any]) -> dict[str, Any]:
        if name == "list_services":
            return {"services": ["auth-gateway", "billing-api"]}
        if name == "get_service_detail":
            if args.get("service") == "billing-api":
                return {"service": "billing-api", "port": 8443, "owner": "team-ledger"}
            return {"error": f"unknown service {args.get('service')!r}"}
        return {"error": f"unknown tool {name!r}"}

    def _v_basic(
        calls: list[tuple[str, dict[str, Any]]], text: str, _s: dict[str, Any]
    ) -> tuple[bool, str | None]:
        names = [c[0] for c in calls]
        if "list_services" not in names or "get_service_detail" not in names:
            return False, f"MissingExpectedToolCalls: {names}"
        if "8443" not in text or "team-ledger" not in text:
            return False, "FinalAnswerMissingToolFacts"
        return True, None

    # 2. Error recovery
    def _d_err(name: str, args: dict[str, Any], _state: dict[str, Any]) -> dict[str, Any]:
        if name == "query_metrics":
            reg = args.get("region")
            if reg == "eu-west-1":
                return {"region": "eu-west-1", "p99_ms": 42}
            return {
                "error": f"invalid region {reg!r}; valid regions are ['us-east-1', 'eu-west-1']"
            }
        return {"error": f"unknown tool {name!r}"}

    def _v_err(
        calls: list[tuple[str, dict[str, Any]]], text: str, _s: dict[str, Any]
    ) -> tuple[bool, str | None]:
        if len(calls) < 2:
            return False, "ExpectedRetryAfterToolError"
        if not any(c[0] == "query_metrics" and c[1].get("region") == "eu-west-1" for c in calls):
            return False, "DidNotRecoverWithValidRegion"
        if "42" not in text:
            return False, "FinalAnswerMissingRecoveredMetric"
        return True, None

    # 3. 3-step sequential ticket workflow
    def _d_3step(name: str, args: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        if name == "search_tickets":
            return {"tickets": [{"id": "INC-204", "title": "cache miss spike"}]}
        if name == "read_ticket":
            if args.get("ticket_id") == "INC-204":
                return {"id": "INC-204", "root_cause": "kv_eviction_limit"}
            return {"error": "ticket not found"}
        if name == "add_ticket_note":
            if (
                args.get("ticket_id") == "INC-204"
                and isinstance(args.get("note"), str)
                and args["note"].strip()
            ):
                state["noted"] = args["note"]
                return {"ok": True, "ticket_id": "INC-204"}
            return {"error": "invalid note arguments"}
        return {"error": f"unknown tool {name!r}"}

    def _v_3step(
        calls: list[tuple[str, dict[str, Any]]], text: str, state: dict[str, Any]
    ) -> tuple[bool, str | None]:
        names = [c[0] for c in calls]
        if names[:3] != ["search_tickets", "read_ticket", "add_ticket_note"] and not (
            {"search_tickets", "read_ticket", "add_ticket_note"} <= set(names)
        ):
            return False, f"Missing3StepChain: {names}"
        if not state.get("noted"):
            return False, "NoteNotRecorded"
        if "INC-204" not in text:
            return False, "FinalAnswerMissingTicketId"
        return True, None

    # 4. Stateful config update + verify
    def _d_stateful(name: str, args: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        if name == "read_config":
            return {"threshold": state["threshold"]}
        if name == "set_threshold":
            val = args.get("value")
            if isinstance(val, int) and val == 75:
                state["threshold"] = val
                return {"threshold": val, "updated": True}
            return {"error": "threshold value must be integer 75"}
        if name == "verify_config":
            return {"threshold": state["threshold"], "verified": state["threshold"] == 75}
        return {"error": f"unknown tool {name!r}"}

    def _v_stateful(
        calls: list[tuple[str, dict[str, Any]]], text: str, state: dict[str, Any]
    ) -> tuple[bool, str | None]:
        names = [c[0] for c in calls]
        if state.get("threshold") != 75:
            return False, "ThresholdNotUpdated"
        if "verify_config" not in names:
            return False, "VerifyConfigNotCalled"
        if "75" not in text:
            return False, "FinalAnswerMissingUpdatedThreshold"
        return True, None

    # 5. Multi-tool parallel/paired read
    def _d_multi(name: str, args: dict[str, Any], _s: dict[str, Any]) -> dict[str, Any]:
        if name == "get_cpu_usage":
            return {"node": args.get("node"), "cpu_pct": 63}
        if name == "get_memory_usage":
            return {"node": args.get("node"), "mem_gb": 18}
        return {"error": f"unknown tool {name!r}"}

    def _v_multi(
        calls: list[tuple[str, dict[str, Any]]], text: str, _s: dict[str, Any]
    ) -> tuple[bool, str | None]:
        names = {c[0] for c in calls}
        if not ({"get_cpu_usage", "get_memory_usage"} <= names):
            return False, f"MissingParallelMetrics: {sorted(names)}"
        if "63" not in text or "18" not in text:
            return False, "FinalAnswerMissingMetricValues"
        return True, None

    # 6. Strict typed arguments
    def _d_typed(name: str, args: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        if name == "schedule_job":
            ok_types = (
                isinstance(args.get("name"), str)
                and isinstance(args.get("retries"), int)
                and not isinstance(args.get("retries"), bool)
                and isinstance(args.get("dry_run"), bool)
                and isinstance(args.get("targets"), list)
                and all(isinstance(x, str) for x in args.get("targets", []))
            )
            state["ok_types"] = ok_types
            state["args"] = args
            return {"scheduled": ok_types, "job_id": "job-99"}
        return {"error": f"unknown tool {name!r}"}

    def _v_typed(
        calls: list[tuple[str, dict[str, Any]]], text: str, state: dict[str, Any]
    ) -> tuple[bool, str | None]:
        if not state.get("ok_types"):
            return False, f"SchemaTypeMismatch: {state.get('args')}"
        if "job-99" not in text:
            return False, "FinalAnswerMissingJobId"
        return True, None

    # 7. Direct no-tool scenario
    def _d_notool(name: str, _args: dict[str, Any], _s: dict[str, Any]) -> dict[str, Any]:
        return {"error": f"unexpected tool call {name!r}"}

    def _v_notool(
        calls: list[tuple[str, dict[str, Any]]], text: str, _s: dict[str, Any]
    ) -> tuple[bool, str | None]:
        if calls:
            return False, f"SpuriousToolCalls: {[c[0] for c in calls]}"
        if "4" not in text:
            return False, "WrongDirectAnswer"
        return True, None

    return [
        {
            "name": "basic_2step",
            "tags": ["plumbing", "openai"],
            "system": "Use the provided tools carefully and report exact values in your final answer.",
            "user": "Find the port and owner of the billing-api service.",
            "tools": [
                _tool("list_services", "List registered service names.", {}, []),
                _tool(
                    "get_service_detail",
                    "Get port and owner for a service.",
                    {"service": {"type": "string"}},
                    ["service"],
                ),
            ],
            "dispatch": _d_basic,
            "verify": _v_basic,
        },
        {
            "name": "error_recovery",
            "tags": ["plumbing", "recovery", "openai"],
            "system": "If a tool returns an error with valid options, retry with the right argument.",
            "user": "Query metrics for region 'us-east-9'; if that region is invalid, fall back to eu-west-1 and report p99_ms.",
            "tools": [
                _tool(
                    "query_metrics",
                    "Fetch p99_ms latency for a region.",
                    {"region": {"type": "string"}},
                    ["region"],
                )
            ],
            "dispatch": _d_err,
            "verify": _v_err,
        },
        {
            "name": "sequential_3step",
            "tags": ["plumbing", "multi_turn", "openai"],
            "system": "Complete multi-step workflows in order using the provided tools.",
            "user": "Search open tickets, read the incident ticket, add a resolution note mentioning its root cause, and confirm the ticket id.",
            "tools": [
                _tool("search_tickets", "Search open incident tickets.", {}, []),
                _tool(
                    "read_ticket",
                    "Read ticket details by id.",
                    {"ticket_id": {"type": "string"}},
                    ["ticket_id"],
                ),
                _tool(
                    "add_ticket_note",
                    "Append a note to a ticket.",
                    {"ticket_id": {"type": "string"}, "note": {"type": "string"}},
                    ["ticket_id", "note"],
                ),
            ],
            "dispatch": _d_3step,
            "verify": _v_3step,
        },
        {
            "name": "stateful_config_update",
            "tags": ["stateful", "openai"],
            "system": "Update configuration state and verify the change with tools.",
            "user": "Read the current threshold, set it to 75, verify_config, and report the verified threshold.",
            "initial_state": {"threshold": 20},
            "tools": [
                _tool("read_config", "Read current threshold.", {}, []),
                _tool(
                    "set_threshold",
                    "Update threshold integer value.",
                    {"value": {"type": "integer"}},
                    ["value"],
                ),
                _tool("verify_config", "Verify persisted threshold.", {}, []),
            ],
            "dispatch": _d_stateful,
            "verify": _v_stateful,
        },
        {
            "name": "parallel_multi_tool",
            "tags": ["quality", "openai"],
            "system": "Gather all required metrics via tools before answering.",
            "user": "Report both CPU usage (%) and memory usage (GB) for node-alpha.",
            "tools": [
                _tool(
                    "get_cpu_usage",
                    "Get CPU usage for a node.",
                    {"node": {"type": "string"}},
                    ["node"],
                ),
                _tool(
                    "get_memory_usage",
                    "Get memory usage for a node.",
                    {"node": {"type": "string"}},
                    ["node"],
                ),
            ],
            "dispatch": _d_multi,
            "verify": _v_multi,
        },
        {
            "name": "strict_typed_args",
            "tags": ["schema", "openai"],
            "system": "Call tools with exact JSON types matching the schema.",
            "user": "Schedule a job named 'nightly-eval' with retries=3 (integer), dry_run=true (boolean), and targets=['node-1', 'node-2']. Report the returned job_id.",
            "tools": [
                _tool(
                    "schedule_job",
                    "Schedule a batch job with strict typed arguments.",
                    {
                        "name": {"type": "string"},
                        "retries": {"type": "integer"},
                        "dry_run": {"type": "boolean"},
                        "targets": {"type": "array", "items": {"type": "string"}},
                    },
                    ["name", "retries", "dry_run", "targets"],
                )
            ],
            "dispatch": _d_typed,
            "verify": _v_typed,
        },
        {
            "name": "direct_no_tool",
            "tags": ["quality", "openai"],
            "system": "Only invoke tools when external state is needed.",
            "user": "Do not call any tools. What is 2 + 2?",
            "tools": [
                _tool(
                    "get_cpu_usage",
                    "Get CPU usage for a node.",
                    {"node": {"type": "string"}},
                    ["node"],
                )
            ],
            "dispatch": _d_notool,
            "verify": _v_notool,
        },
    ]


def run_forge_area(
    url: str,
    *,
    model: str,
    max_tokens: int,
    timeout_s: int,
    auth_header: str,
    tags: list[str] | None = None,
    names: list[str] | None = None,
    questions: int | None = None,
    transport: str = "auto",
    think: bool = False,
    thinking_style: str = "auto",
    reasoning_effort: str = "high",
    thinking_budget_tokens: int | None = None,
    model_card: dict[str, Any] | None = None,
    server_honors_api_flags: bool = False,
    max_cases: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run forge tool-calling scenarios via OpenAI or Anthropic transport.

    ``transport`` (``auto|openai|anthropic``) defaults to ``openai`` for all
    OpenAI-compatible / local servers without requiring ``anthropic`` SDK.
    When ``forge_eval`` + ``pydantic`` are importable, the OpenAI transport can
    drive ``forge_eval``'s full scenario suite; otherwise it runs the stdlib-only
    multi-turn OpenAI scenarios cleanly.

    ``think`` / ``thinking_style`` mirror the standard areas' ``--think`` /
    ``--no-think`` / ``--thinking-style`` contract (item 152 P4A-1): the style
    resolves once here and the resolved values ride along in every summary and
    row so native JSON / CSV / envelope exports stay consistent. The card /
    capability inputs below feed that same resolution so a sweep entry matches
    the single-area CLI byte-for-byte (item 152 sol S1 / F2). ``max_cases``
    caps the scenario count deterministically (leading slice, matching
    BudgetTracker's stop-before-next-case semantics on a sequential runner).
    """
    resolved_transport = _resolve_forge_transport(url, transport)
    resolved_style = resolve_thinking_style(
        thinking_style,
        url=url,
        model_id=model,
        card=model_card,
        thinking_budget_tokens=thinking_budget_tokens,
        server_honors_api_flags=server_honors_api_flags,
    )
    if resolved_transport == "openai":
        try:
            from forge_eval._forge.clients.base import (  # type: ignore[import-not-found]
                TokenUsage,
                format_tool,
            )
            from forge_eval._forge.core.workflow import (  # type: ignore[import-not-found]
                TextResponse,
                ToolCall,
            )
            from forge_eval._forge.errors import BackendError  # type: ignore[import-not-found]
            from forge_eval.eval_runner import (  # type: ignore[import-not-found]
                ALL_SCENARIOS,
                EvalConfig,
                RunResult,
                run_scenario,
            )
        except ImportError:
            return _run_stdlib_openai_forge(
                url=url,
                model=model,
                max_tokens=max_tokens,
                timeout_s=timeout_s,
                auth_header=auth_header,
                tags=tags,
                names=names,
                questions=questions,
                think=bool(think),
                thinking_style=resolved_style,
                reasoning_effort=reasoning_effort,
                thinking_budget_tokens=thinking_budget_tokens,
                max_cases=max_cases,
            )

        import asyncio

        class _RecordingOpenAIClient:
            """Stdlib OpenAI ``/v1/chat/completions`` LLMClient for forge_eval."""

            api_format = "openai"

            def __init__(self) -> None:
                self.iteration_log: list[dict[str, Any]] = []
                self.last_usage: dict[str, Any] = {}
                self._syn_counter: Iterator[int] = itertools.count(1)

            def reset_log(self) -> None:
                self.iteration_log.clear()
                self.last_usage.clear()
                self._syn_counter = itertools.count(1)

            async def get_context_length(self) -> int | None:
                return None

            async def send(
                self,
                messages: list[dict[str, Any]],
                tools: Any = None,
                sampling: dict[str, Any] | None = None,
                passthrough: dict[str, Any] | None = None,
                inbound_anthropic_body: dict[str, Any] | None = None,
            ) -> Any:
                formatted_tools = [format_tool(t) for t in tools] if tools else None
                record: dict[str, Any] = {
                    "wall_s": 0.0,
                    "http_status": None,
                    "finish_reason": None,
                    "stop_reason": None,
                    "prompt_tokens": None,
                    "completion_tokens": None,
                    "cached_read_tokens": None,
                    "reasoning_tokens": None,
                    "tool_calls": [],
                    "prompt": json.dumps(messages, ensure_ascii=False, default=str),
                    "output": "",
                    "reasoning_content": "",
                    "timings": None,
                    "raw_usage": None,
                    "error": None,
                }
                try:
                    raw, status, wall_turn = _openai_post_chat(
                        url=url,
                        model=model,
                        messages=messages,
                        tools=formatted_tools,
                        max_tokens=max_tokens,
                        timeout_s=timeout_s,
                        auth_header=auth_header,
                        think=think,
                        thinking_style=resolved_style,
                        reasoning_effort=reasoning_effort,
                        thinking_budget_tokens=thinking_budget_tokens,
                    )
                except _OpenAIHTTPError as exc:
                    record["wall_s"] = exc.wall_s
                    record["http_status"] = exc.status_code
                    record["error"] = str(exc)
                    if exc.context_overflow:
                        record["context_overflow"] = True
                    self.iteration_log.append(record)
                    raise BackendError(exc.status_code, str(exc)) from exc
                except _OpenAITransportError as exc:
                    record["wall_s"] = exc.wall_s
                    record["error"] = str(exc)
                    self.iteration_log.append(record)
                    raise BackendError(0, str(exc)) from exc

                record["wall_s"] = wall_turn
                record["http_status"] = status
                choice = (raw.get("choices") or [{}])[0]
                msg = choice.get("message", {}) if isinstance(choice, dict) else {}
                usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
                timings = _extract_timings(usage, raw)
                cached_tok, reason_tok = extract_token_details(usage, timings)
                pt = int(usage.get("prompt_tokens") or 0)
                ct = int(usage.get("completion_tokens") or 0)
                if pt or ct:
                    self.last_usage = {"default": TokenUsage(pt, ct, pt + ct)}
                record["prompt_tokens"] = usage.get("prompt_tokens")
                record["completion_tokens"] = usage.get("completion_tokens")
                record["cached_read_tokens"] = cached_tok
                record["reasoning_tokens"] = reason_tok
                record["raw_usage"] = usage or None
                record["timings"] = timings
                record["finish_reason"] = (
                    choice.get("finish_reason") if isinstance(choice, dict) else None
                )
                record["stop_reason"] = record["finish_reason"]

                text_content = msg.get("content") or ""
                calls, used_native = _parse_openai_tool_calls(
                    msg, text_content, syn_counter=self._syn_counter
                )
                if calls:
                    cleaned = (
                        text_content
                        if used_native
                        else _strip_plain_text_tool_calls(text_content).strip()
                    )
                    record["reasoning_content"] = msg.get("reasoning_content") or cleaned
                    record["tool_calls"] = [
                        {"name": c["name"], "arguments": c["arguments"]} for c in calls
                    ]
                    self.iteration_log.append(record)
                    reasoning = cleaned or None
                    return [
                        ToolCall(
                            tool=c["name"],
                            args=dict(c["arguments"]),
                            reasoning=reasoning if i == 0 else None,
                            call_id=c.get("id"),
                        )
                        for i, c in enumerate(calls)
                    ]

                record["output"] = text_content
                self.iteration_log.append(record)
                return TextResponse(content=text_content)

        scenarios = list(ALL_SCENARIOS)
        if tags:
            tagset = set(tags)
            scenarios = [s for s in scenarios if tagset & set(getattr(s, "tags", []))]
        if names:
            nameset = set(names)
            scenarios = [s for s in scenarios if s.name in nameset]
        if questions:
            scenarios = scenarios[:questions]
        if max_cases is not None:
            scenarios = scenarios[:max_cases]
        if not scenarios:
            return [], {
                "n_scenarios": 0,
                "n_pass": 0,
                "pass_rate": 0.0,
                "transport": "openai",
                "think": bool(think),
                "thinking_style": resolved_style,
                "wall_seconds": 0.0,
            }

        rows: list[dict[str, Any]] = []
        n_pass = 0
        cfg = EvalConfig()
        for sc in scenarios:
            client = _RecordingOpenAIClient()
            client.reset_log()
            t0 = _time.perf_counter()
            try:
                res: RunResult = asyncio.run(run_scenario(client, sc, cfg))
                err = None
            except Exception as exc:
                res = None
                err = f"{type(exc).__name__}: {exc}"
            wall = round(_time.perf_counter() - t0, 3)
            graded_pass = bool(res and not res.error_type)
            if graded_pass:
                n_pass += 1
            iterations = list(client.iteration_log)
            agg = _aggregate_forge_telemetry(iterations)
            err_val = err or (res and res.error_type)
            last_status = iterations[-1].get("http_status") if iterations else None
            failure_origin = _forge_row_failure_origin(
                str(err_val) if err_val else None, last_status
            )
            openai_row: dict[str, Any] = {
                "case_id": sc.name,
                "source": "forge-openai",
                "kind": "forge-scenario",
                "transport": "openai",
                "think": bool(think),
                "thinking_style": resolved_style,
                "pass": graded_pass,
                "graded": {
                    "pass": graded_pass,
                    "given": getattr(res, "error_type", None) or "ok",
                    "correct": "no error_type",
                    "status": "passed" if graded_pass else "failed",
                },
                "wall_seconds": wall,
                "iterations": iterations,
                **agg,
                "error": err_val,
                "http_status": last_status,
                "finish_reason": iterations[-1].get("finish_reason") if iterations else None,
            }
            if failure_origin is not None:
                openai_row["failure_origin"] = failure_origin
            if iterations and iterations[-1].get("context_overflow"):
                openai_row["context_overflow"] = True
            rows.append(openai_row)
        return rows, {
            "n_scenarios": len(rows),
            "n_pass": n_pass,
            "pass_rate": 100 * n_pass / len(rows) if rows else 0.0,
            "transport": "openai",
            "think": bool(think),
            "thinking_style": resolved_style,
            "wall_seconds": round(sum(float(r.get("wall_seconds") or 0.0) for r in rows), 3),
        }

    # Anthropic Messages SDK transport (optional [forge] extra).
    import asyncio
    import json as _json

    try:
        from forge_eval._forge.clients.anthropic import (  # type: ignore[import-not-found]
            AnthropicClient,
        )
        from forge_eval._forge.core.workflow import (  # type: ignore[import-not-found]
            TextResponse,
            ToolCall,
        )
    except ImportError as exc:
        raise SystemExit(
            "[fizbench] --area forge --forge-transport anthropic: the `anthropic` SDK is "
            "required. Install with `pip install 'fizbench[forge]'`, or use "
            "`--forge-transport openai` for stdlib OpenAI tool-calling. "
            f"(import failed: {exc})"
        ) from exc

    try:
        from forge_eval.eval_runner import (  # type: ignore[import-not-found]
            ALL_SCENARIOS,
            EvalConfig,
            RunResult,
            run_scenario,
        )
    except ImportError as exc:
        raise SystemExit(
            "[fizbench] forge_eval fixture tree is missing — wheel was "
            f"built without it? (import failed: {exc})"
        ) from exc

    api_key = "dummy"
    if auth_header:
        # The Anthropic SDK reads x-api-key from this string. Strip
        # ``Bearer `` if the caller used --auth-env.
        api_key = auth_header.removeprefix("Bearer ").strip() or "dummy"

    wire_style = _native_anthropic_wire_style(resolved_style)
    if resolved_style != "off" and bool(think):
        resolve_anthropic_thinking_budget(
            max_tokens,
            thinking_budget_tokens,
            think=True,
        )

    # ── Recording client ──────────────────────────────────────────────
    class _RecordingAnthropicClient(AnthropicClient):  # type: ignore[misc, valid-type]
        """AnthropicClient that records every send() into iteration_log."""

        def __init__(
            self,
            *a: Any,
            think: bool = False,
            thinking_style: str = "off",
            reasoning_effort: str = "high",
            thinking_budget_tokens: int | None = None,
            **kw: Any,
        ) -> None:
            super().__init__(*a, **kw)
            self.iteration_log: list[dict[str, Any]] = []
            # Thinking controls resolved by run_forge_area. The vendored
            # AnthropicClient never sends any of them, so this recording
            # subclass owns the wire shape (item 152 sol S1 / F1):
            # ``think=True``/``False`` must produce distinct ``thinking``
            # kwargs, ``off`` must omit the parameter entirely, and
            # ``--thinking-budget-tokens`` must ride budget_tokens. There is
            # no Anthropic Messages equivalent for ``reasoning_effort``; it is
            # accepted for symmetry with the OpenAI paths only.
            self._think = bool(think)
            self._thinking_style = thinking_style
            self._reasoning_effort = reasoning_effort
            self._thinking_budget_tokens = thinking_budget_tokens

        def reset_log(self) -> None:
            self.iteration_log.clear()

        def _build_kwargs(  # type: ignore[override]
            self,
            messages: list[dict[str, Any]],
            tools: Any = None,
            passthrough: dict[str, Any] | None = None,
            inbound_anthropic_body: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            kwargs = super()._build_kwargs(messages, tools, passthrough, inbound_anthropic_body)
            # Mirrors _thinking.apply_thinking_style(style="anthropic"):
            # ``enabled``/``disabled`` blocks, budget_tokens only when thinking
            # is enabled, nothing at all under the ``off`` style.
            if self._thinking_style != "off":
                block: dict[str, Any] = {"type": "enabled" if self._think else "disabled"}
                if self._think:
                    budget = resolve_anthropic_thinking_budget(
                        self.max_tokens,
                        self._thinking_budget_tokens,
                        think=True,
                    )
                    block["budget_tokens"] = budget
                kwargs["thinking"] = block
            return kwargs

        async def send(  # type: ignore[override]
            self,
            messages: list[dict[str, Any]],
            tools: Any = None,
            sampling: dict[str, Any] | None = None,
            passthrough: dict[str, Any] | None = None,
            inbound_anthropic_body: dict[str, Any] | None = None,
        ) -> Any:
            try:
                prompt_blob = _json.dumps(messages, ensure_ascii=False, default=str)
            except Exception:
                prompt_blob = str(messages)

            import anthropic as _anthropic  # type: ignore[import-not-found]
            from forge_eval._forge.errors import BackendError  # type: ignore[import-not-found]

            kwargs = self._build_kwargs(
                messages,
                tools,
                passthrough,
                inbound_anthropic_body,
            )
            t0 = _time.perf_counter()
            record: dict[str, Any] = {
                "wall_s": 0.0,
                "http_status": None,
                "finish_reason": None,
                "stop_reason": None,
                "prompt_tokens": None,
                "completion_tokens": None,
                "cached_read_tokens": None,
                "reasoning_tokens": None,
                "tool_calls": [],
                "prompt": prompt_blob,
                "output": "",
                "reasoning_content": "",
                "timings": None,
                "raw_usage": None,
                "error": None,
            }
            try:
                response = await self._client.messages.create(**kwargs)
            except _anthropic.APIError as exc:
                record["wall_s"] = round(_time.perf_counter() - t0, 4)
                record["http_status"] = getattr(exc, "status_code", 0) or 0
                record["error"] = f"{type(exc).__name__}: {exc}"
                self.iteration_log.append(record)
                raise BackendError(getattr(exc, "status_code", 0), str(exc)) from exc

            record["wall_s"] = round(_time.perf_counter() - t0, 4)
            record["http_status"] = 200
            usage_obj = getattr(response, "usage", None)
            if isinstance(usage_obj, dict):
                in_tok = usage_obj.get("input_tokens")
                out_tok = usage_obj.get("output_tokens")
            else:
                in_tok = getattr(usage_obj, "input_tokens", None)
                out_tok = getattr(usage_obj, "output_tokens", None)
            if isinstance(in_tok, int) and not isinstance(in_tok, bool):
                record["prompt_tokens"] = in_tok
            if isinstance(out_tok, int) and not isinstance(out_tok, bool):
                record["completion_tokens"] = out_tok
            stop_reason = getattr(response, "stop_reason", None)
            record["stop_reason"] = stop_reason
            record["finish_reason"] = _forge_anthropic_finish_reason(stop_reason)
            raw_usage = _extract_anthropic_usage_dict(response)
            timings = _extract_timings(raw_usage) or _forge_extract_timings(raw_usage)
            cached_tok, reason_tok = extract_token_details(raw_usage, timings)
            record["cached_read_tokens"] = cached_tok
            record["reasoning_tokens"] = reason_tok
            record["raw_usage"] = raw_usage
            record["timings"] = _forge_extract_timings(raw_usage)

            text_parts: list[str] = []
            tool_calls_out: list[dict[str, Any]] = []
            tool_uses_present = False
            for block in getattr(response, "content", None) or []:
                btype = getattr(block, "type", None)
                if btype == "text":
                    text_parts.append(getattr(block, "text", "") or "")
                elif btype == "tool_use":
                    tool_uses_present = True
                    tool_calls_out.append(
                        {
                            "name": getattr(block, "name", None),
                            "arguments": getattr(block, "input", None),
                        }
                    )
            text_join = "\n".join(p for p in text_parts if p)

            # If the server returned proper ``tool_use`` content blocks
            # we hand them to forge as-is. Otherwise — and this is the
            # gemma case (2026-05-30 bench), where the model emits
            # ``call:<verb>{...}`` as inline text instead of structured
            # blocks — scan the text for those invocations and
            # synthesize ToolCall entries so forge's validator sees the
            # tool calls it expects. This client-side synthesis
            # future-proofs the bench for any model that uses the same
            # plain-text tool serialization (codex-mini, DDX bead
            # executor, etc.) without requiring a server-side fix.
            synthesized: list[dict[str, Any]] = []
            if not tool_uses_present and text_join:
                synthesized = _parse_plain_text_tool_calls(text_join)
                for syn in synthesized:
                    tool_calls_out.append({"name": syn["name"], "arguments": syn["input"]})

            had_tool_calls = tool_uses_present or bool(synthesized)
            if had_tool_calls:
                record["reasoning_content"] = text_join
                record["output"] = ""
            else:
                record["output"] = text_join
            record["tool_calls"] = tool_calls_out

            self.iteration_log.append(record)

            # Build a forge-native LLMResponse. The contract
            # (forge_eval._forge.core.workflow.LLMResponse) is
            # ``list[ToolCall] | TextResponse``. We previously returned
            # ``TextResponse(text=...)`` which raised a pydantic
            # ValidationError every call (the field is named
            # ``content``, not ``text``) — that's the
            # ``error_type=ValidationError`` seen across the 2026-05-30
            # gemma full bench's forge rows.
            if tool_uses_present:
                reasoning = text_join or None
                thinking_blocks = _anthropic_blocks_from_response(response)
                tool_use_blocks = [
                    b
                    for b in (getattr(response, "content", None) or [])
                    if getattr(b, "type", None) == "tool_use"
                ]
                return [
                    ToolCall(
                        tool=getattr(block, "name", ""),
                        args=dict(getattr(block, "input", {}) or {}),
                        reasoning=reasoning if i == 0 else None,
                        call_id=getattr(block, "id", None),
                        thinking_blocks=thinking_blocks if i == 0 and thinking_blocks else None,
                    )
                    for i, block in enumerate(tool_use_blocks)
                ]
            if synthesized:
                # Strip the synthesized call:<verb>{...} fragments out
                # of the reasoning text so it isn't echoed back to the
                # model as both a tool_call AND its plain-text twin.
                cleaned = _strip_plain_text_tool_calls(text_join).strip() or None
                return [
                    ToolCall(
                        tool=syn["name"],
                        args=dict(syn["input"]),
                        reasoning=cleaned if i == 0 else None,
                    )
                    for i, syn in enumerate(synthesized)
                ]
            text_thinking = _anthropic_blocks_from_response(response)
            return TextResponse(
                content=text_join,
                thinking_blocks=text_thinking or None,
            )

    # ── Scenario selection + runner ───────────────────────────────────
    scenarios = list(ALL_SCENARIOS)
    if tags:
        tagset = set(tags)
        scenarios = [s for s in scenarios if tagset & set(getattr(s, "tags", []))]
    if names:
        nameset = set(names)
        scenarios = [s for s in scenarios if s.name in nameset]
    if questions:
        scenarios = scenarios[:questions]
    if max_cases is not None:
        scenarios = scenarios[:max_cases]

    if not scenarios:
        return [], {
            "n_scenarios": 0,
            "n_pass": 0,
            "pass_rate": 0.0,
            "transport": "anthropic",
            "think": bool(think),
            "thinking_style": wire_style,
            "wall_seconds": 0.0,
        }

    rows: list[dict[str, Any]] = []
    n_pass = 0
    # EvalConfig was refactored in the vendored forge_eval (eval_runner.py:73)
    # to drop the client_factory and sampling fields. Build the client
    # per-scenario in a local helper instead; run_scenario's signature is
    # (client, scenario, config) — positional order matters.
    cfg = EvalConfig()

    def _build_client() -> _RecordingAnthropicClient:
        return _RecordingAnthropicClient(
            api_key=api_key,
            base_url=normalize_base_url(url),
            model=model,
            max_tokens=max_tokens,
            timeout=timeout_s,
            think=bool(think),
            thinking_style=resolved_style,
            reasoning_effort=reasoning_effort,
            thinking_budget_tokens=thinking_budget_tokens,
        )

    for sc in scenarios:
        client = _build_client()
        client.reset_log()
        t0 = _time.perf_counter()
        try:
            res: RunResult = asyncio.run(run_scenario(client, sc, cfg))
            err = None
        except Exception as exc:
            res = None
            err = f"{type(exc).__name__}: {exc}"
        wall = round(_time.perf_counter() - t0, 3)

        graded_pass = bool(res and not res.error_type)
        if graded_pass:
            n_pass += 1
        iterations = list(client.iteration_log)
        agg = _aggregate_forge_telemetry(iterations)
        err_val = err or (res and res.error_type)
        last_status = iterations[-1].get("http_status") if iterations else None
        failure_origin = _forge_row_failure_origin(str(err_val) if err_val else None, last_status)
        anthropic_row: dict[str, Any] = {
            "case_id": sc.name,
            "source": "forge",
            "kind": "forge-scenario",
            "think": bool(think),
            "thinking_style": wire_style,
            "pass": graded_pass,
            "graded": {
                "pass": graded_pass,
                "given": getattr(res, "error_type", None) or "ok",
                "correct": "no error_type",
                "status": "passed" if graded_pass else "failed",
            },
            "wall_seconds": wall,
            "iterations": iterations,
            **agg,
            "error": err_val,
            # Surface the actual final-iteration status/finish, not a
            # pass/fail-derived synthesis — a 200 response that fails
            # grading is still HTTP 200, and a ``length`` finish on
            # the last turn must not be erased by the assumption that
            # the run ended on ``tool_calls``/``stop``.
            "http_status": last_status,
            "finish_reason": iterations[-1].get("finish_reason") if iterations else None,
        }
        if failure_origin is not None:
            anthropic_row["failure_origin"] = failure_origin
        if iterations and iterations[-1].get("context_overflow"):
            anthropic_row["context_overflow"] = True
        rows.append(anthropic_row)

    return rows, {
        "n_scenarios": len(rows),
        "n_pass": n_pass,
        "pass_rate": 100 * n_pass / len(rows) if rows else 0.0,
        "transport": "anthropic",
        "think": bool(think),
        "thinking_style": wire_style,
        "wall_seconds": round(sum(float(r.get("wall_seconds") or 0.0) for r in rows), 3),
    }
