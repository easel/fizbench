"""Run one case against an OpenAI-shape /v1/chat/completions endpoint.

Deliberately stdlib-only — urllib.request, no httpx/requests. Keeps
the install lean and the wire path obvious for debugging.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

from fizbench._thinking import (
    apply_thinking_style,
    maybe_inject_thinking_token,
    resolve_thinking_style,
)
from fizbench._urls import normalize_base_url

# SSE framing: OpenAI-shape streaming responses send "data: {…}\n\n" frames
# terminated by "data: [DONE]\n\n".
_SSE_DONE = "[DONE]"

# Visible-output cap for non-thinking cases (smoke MC, short recall, etc.).
# Per-case overrides win via `case["max_tokens"]`.
DEFAULT_MAX_TOKENS = 512

# Tier-2 client-thinking-budget defaults (see docs/client-thinking-budget.md).
_CLIENT_THINKING_DEFAULT_REPLY_RESERVE = 4096
_CLIENT_THINKING_DEFAULT_TERMINATOR = "</think>\n\n"


def _as_int(val: Any) -> int | None:
    """Return int if ``val`` is a genuine integer (excluding bool)."""
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    return None


def _first_int(*candidates: Any) -> int | None:
    """Return the first genuine integer among ``candidates`` (preserving 0)."""
    for candidate in candidates:
        val = _as_int(candidate)
        if val is not None:
            return val
    return None


def _extract_timings(
    usage: dict[str, Any] | None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Extract and normalize server-reported timings from ``usage`` or ``payload``.

    Supports both fizbench/lucebox keys (``prefill_ms``, ``decode_ms``,
    ``decode_tokens_per_sec``) and llama.cpp keys (``prompt_ms``,
    ``predicted_ms``, ``predicted_per_second``).
    """
    raw_timings: Any = None
    if isinstance(usage, dict) and isinstance(usage.get("timings"), dict):
        raw_timings = usage["timings"]
    elif isinstance(payload, dict) and isinstance(payload.get("timings"), dict):
        raw_timings = payload["timings"]
    if not isinstance(raw_timings, dict):
        return None
    out = dict(raw_timings)
    if out.get("prefill_ms") is None and isinstance(out.get("prompt_ms"), int | float):
        out["prefill_ms"] = out["prompt_ms"]
    if out.get("decode_ms") is None and isinstance(out.get("predicted_ms"), int | float):
        out["decode_ms"] = out["predicted_ms"]
    if out.get("decode_tokens_per_sec") is None and isinstance(
        out.get("predicted_per_second"), int | float
    ):
        out["decode_tokens_per_sec"] = out["predicted_per_second"]
    return out


def extract_token_details(
    usage: dict[str, Any] | None,
    timings: dict[str, Any] | None = None,
) -> tuple[int | None, int | None]:
    """Extract ``(cached_read_tokens, reasoning_tokens)`` from server usage/timings.

    Reads OpenAI ``prompt_tokens_details.cached_tokens`` /
    ``completion_tokens_details.reasoning_tokens``, Anthropic
    ``cache_read_input_tokens``, Responses ``input_tokens_details`` /
    ``output_tokens_details``, and common local server fields
    (``usage.cached_read_tokens``, ``usage.cached_tokens``,
    ``usage.reasoning_tokens``, ``usage.thinking_tokens``,
    ``timings.prompt_n_cached``, ``timings.cache_n``).
    """
    u = usage if isinstance(usage, dict) else {}
    t = timings if isinstance(timings, dict) else {}

    ctd = u.get("completion_tokens_details")
    ctd = ctd if isinstance(ctd, dict) else {}
    otd = u.get("output_tokens_details")
    otd = otd if isinstance(otd, dict) else {}
    reasoning_tokens = _first_int(
        ctd.get("reasoning_tokens"),
        otd.get("reasoning_tokens"),
        u.get("reasoning_tokens"),
        u.get("thinking_tokens"),
    )

    ptd = u.get("prompt_tokens_details")
    ptd = ptd if isinstance(ptd, dict) else {}
    itd = u.get("input_tokens_details")
    itd = itd if isinstance(itd, dict) else {}
    cached_read_tokens = _first_int(
        u.get("cached_read_tokens"),
        ptd.get("cached_tokens"),
        itd.get("cached_tokens"),
        u.get("cache_read_input_tokens"),
        u.get("cached_tokens"),
        u.get("prompt_cached_tokens"),
        t.get("prompt_n_cached"),
        t.get("cache_n"),
    )

    return cached_read_tokens, reasoning_tokens


def _compute_timing_split(
    *,
    timings: dict[str, Any] | None,
    ttft_s: float | None,
    wall_raw_s: float,
    completion_tokens: int | None,
) -> tuple[float | None, float | None, float | None, str]:
    """Resolve ``(prefill_ms, decode_ms, decode_tokens_per_sec, timing_source)``.

    Prefers server-reported ``timings`` when present; otherwise derives
    client-side prefill (``ttft``) and decode (``wall - ttft``) splits on
    streaming runs.
    """
    t = timings if isinstance(timings, dict) else {}
    s_prefill = t.get("prefill_ms")
    s_decode = t.get("decode_ms")
    s_tps = t.get("decode_tokens_per_sec")

    if isinstance(s_prefill, int | float) or isinstance(s_decode, int | float):
        prefill_ms = (
            round(float(s_prefill), 3)
            if isinstance(s_prefill, int | float)
            else (round(ttft_s * 1000, 3) if ttft_s is not None else None)
        )
        decode_ms = (
            round(float(s_decode), 3)
            if isinstance(s_decode, int | float)
            else (round(max(wall_raw_s - ttft_s, 0.0) * 1000, 3) if ttft_s is not None else None)
        )
        decode_tps = round(float(s_tps), 2) if isinstance(s_tps, int | float) else None
        if (
            decode_tps is None
            and isinstance(completion_tokens, int)
            and completion_tokens > 0
            and isinstance(decode_ms, float)
            and decode_ms > 0
        ):
            decode_tps = round(completion_tokens / (decode_ms / 1000.0), 2)
        return prefill_ms, decode_ms, decode_tps, "server"

    if ttft_s is not None:
        prefill_ms = round(ttft_s * 1000, 3)
        decode_s = max(wall_raw_s - ttft_s, 0.0)
        decode_ms = round(decode_s * 1000, 3)
        decode_tps = (
            round(completion_tokens / decode_s, 2)
            if isinstance(completion_tokens, int) and completion_tokens > 0 and decode_s > 0
            else (round(float(s_tps), 2) if isinstance(s_tps, int | float) else None)
        )
        return prefill_ms, decode_ms, decode_tps, "stream_ttft"

    decode_tps = round(float(s_tps), 2) if isinstance(s_tps, int | float) else None
    return None, None, decode_tps, "none"


def _estimate_reasoning_tokens(reasoning_text: str) -> int:
    """Approximate reasoning-token count from accumulated text (char/4)."""
    return len(reasoning_text) // 4


def _resolve_terminator(card: dict[str, Any] | None) -> str:
    """Pick the force-close phrase: card hint if present, else `</think>`."""
    if isinstance(card, dict):
        hint = card.get("thinking_terminator_hint")
        if isinstance(hint, str) and hint:
            return hint
    return _CLIENT_THINKING_DEFAULT_TERMINATOR


def _resolve_reply_reserve(card: dict[str, Any] | None) -> int:
    """Reply `max_tokens` for the continuation: card budget else 4096."""
    if isinstance(card, dict):
        reserve = card.get("hard_limit_reply_budget")
        if isinstance(reserve, int) and reserve > 0:
            return reserve
    return _CLIENT_THINKING_DEFAULT_REPLY_RESERVE


DEFAULT_SYSTEM_PROMPT = (
    "You are solving a hard benchmark question. Reason carefully. "
    "The final answer must follow the requested format exactly."
)


def build_prompt(case: dict[str, Any]) -> str:
    """Render the user-message text for a case."""
    if case.get("kind") == "code-completion":
        return (
            "Continue the following Python code. Output ONLY the function "
            "body — no markdown, no explanation, no extra prose:\n\n" + case["prompt"]
        )
    if case.get("kind") == "code-exec":
        return case["prompt"]
    if case.get("kind") == "longctx-frontier":
        return case["prompt"]
    if case.get("kind") == "agent-prompt":
        return case["user_message"]
    if case.get("kind") == "smoke":
        return case["prompt"]
    if case.get("kind") in {"math-word-problem", "multiple-choice"}:
        return case["prompt"]
    parts = [case["question"]]
    choices = case.get("choices") or []
    if choices:
        parts.append("\nChoices:")
        for idx, choice in enumerate(choices):
            parts.append(f"{chr(ord('A') + idx)}. {choice}")
        parts.append(
            "\nSolve the question. At the end, write exactly one final line in "
            "this format and do not write anything after it:\nAnswer: <letter>"
        )
    elif case.get("kind") in {"line", "compsec"}:
        parts.append(
            "\nAt the end, write exactly one final line in this format and do "
            "not write anything after it:\n"
            "Answer: <line number or comma-separated line numbers>"
        )
    else:
        parts.append(
            "\nSolve the problem. At the end, write exactly one final line in "
            "this format and do not write anything after it:\nAnswer: <integer>"
        )
    return "\n".join(parts)


def _iter_sse_frames(resp: Any):
    """Yield decoded JSON payloads from a streamed SSE response."""
    buf: list[str] = []
    for raw_line in resp:
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
        if line == "":
            if not buf:
                continue
            frame = "\n".join(buf)
            buf = []
            if frame.startswith("data:"):
                payload = frame[5:].lstrip()
            else:
                payload = frame
            if payload == _SSE_DONE:
                return
            try:
                yield json.loads(payload)
            except ValueError:
                continue
        else:
            buf.append(line)
    if buf:
        frame = "\n".join(buf)
        if frame.startswith("data:"):
            payload = frame[5:].lstrip()
            if payload != _SSE_DONE:
                try:
                    yield json.loads(payload)
                except ValueError:
                    pass


def _format_run_case_transport_error(
    exc: BaseException,
) -> tuple[str, int | None, bool]:
    """Return ``(error_message, http_status, context_overflow_hint)`` for transport failures."""
    if isinstance(exc, urllib.error.HTTPError):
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
        return f"HTTPError: HTTP {exc.code}: {reason}", exc.code, context_overflow
    return f"{type(exc).__name__}: {exc}", None, False


def run_case(
    url: str,
    case: dict[str, Any],
    *,
    timeout_s: int = 300,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    think: bool = False,
    model: str = "default",
    auth_header: str = "",
    temperature: float | None = None,
    top_p: float | None = None,
    top_k: int | None = None,
    min_p: float | None = None,
    presence_penalty: float | None = None,
    repetition_penalty: float | None = None,
    sampling_source: str | None = None,
    extra_body: dict[str, Any] | None = None,
    stream: bool = False,
    thinking_style: str = "auto",
    thinking_control_flag: str = "off",
    model_card: dict[str, Any] | None = None,
    server_honors_api_flags: bool = True,
    reasoning_effort: str = "high",
    thinking_budget_tokens: int | None = None,
    client_thinking_budget: int | None = None,
    card_source: str | None = None,
    card_stem: str | None = None,
) -> dict[str, Any]:
    """Send one case to the server, return a normalized row dict.

    ``stream`` defaults to ``False`` (single-shot POST). Pass ``stream=True``
    (or ``--stream`` on the CLI) to stream SSE chunks, capture ``ttft_seconds``,
    and compute client-side prefill vs decode timing when server ``timings``
    are absent.

    ``thinking_style`` (``auto|openai|anthropic|qwen|off``) ensures only the
    single provider-appropriate thinking parameter is emitted per request.
    """
    prompt = build_prompt(case)
    request_max_tokens = int(case.get("max_tokens", max_tokens))
    resolved_style = resolve_thinking_style(
        thinking_style,
        url=url,
        model_id=model,
        card=model_card,
        thinking_budget_tokens=thinking_budget_tokens,
        server_honors_api_flags=server_honors_api_flags,
    )
    client_thinking_active = (
        client_thinking_budget is not None and client_thinking_budget > 0 and think
    )
    effective_stream = bool(stream or client_thinking_active)
    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": case.get("system_prompt", DEFAULT_SYSTEM_PROMPT)},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": request_max_tokens,
        "stream": effective_stream,
    }
    apply_thinking_style(
        body,
        style=resolved_style,
        think=think,
        reasoning_effort=reasoning_effort,
        thinking_budget_tokens=thinking_budget_tokens,
    )
    if effective_stream:
        body["stream_options"] = {"include_usage": True}

    sampling_sent: dict[str, Any] = {}
    if temperature is not None:
        sampling_sent["temperature"] = float(temperature)
    if top_p is not None:
        sampling_sent["top_p"] = float(top_p)
    if top_k is not None and top_k > 0:
        sampling_sent["top_k"] = int(top_k)
    if min_p is not None:
        sampling_sent["min_p"] = float(min_p)
    if presence_penalty is not None:
        sampling_sent["presence_penalty"] = float(presence_penalty)
    if repetition_penalty is not None:
        sampling_sent["repetition_penalty"] = float(repetition_penalty)
        sampling_sent["repeat_penalty"] = float(repetition_penalty)
    body.update(sampling_sent)
    if extra_body:
        body.update(extra_body)

    mode = "think" if think else "nothink"
    new_messages, injection_info = maybe_inject_thinking_token(
        body["messages"],
        mode=mode,
        model_id=model,
        card=model_card,
        control_flag=thinking_control_flag,
        server_honors_api_flags=server_honors_api_flags,
    )
    body["messages"] = new_messages

    headers = {"Content-Type": "application/json"}
    if effective_stream:
        headers["Accept"] = "text/event-stream"
    if auth_header:
        headers["Authorization"] = auth_header
    req = urllib.request.Request(
        normalize_base_url(url) + "/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers=headers,
    )

    off_block: dict[str, Any] = {
        "mode": "client_abort" if client_thinking_active else "off",
        "requested_budget": client_thinking_budget if client_thinking_active else None,
        "engaged": False,
        "marking": "unmarked",
        "reasoning_tokens_at_abort": 0,
        "continuation": "skipped",
        "answer_started_before_abort": False,
    }

    t0 = time.perf_counter()
    if not effective_stream:
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read())
                http_status = resp.status
        except Exception as e:
            err_msg, status, context_overflow = _format_run_case_transport_error(e)
            fail_row: dict[str, Any] = {
                "case_id": case.get("id"),
                "source": case.get("source"),
                "pass": False,
                "error": err_msg,
                "wall_seconds": round(time.perf_counter() - t0, 3),
                "ttft_seconds": None,
                "prefill_ms": None,
                "decode_ms": None,
                "decode_tokens_per_sec": None,
                "timing_source": "none",
                "http_status": status,
                "streaming": False,
                "cached_read_tokens": None,
                "reasoning_tokens": None,
                "thinking_style": resolved_style,
                "think": bool(think),
                "card_source": card_source,
                "card_stem": card_stem,
                "sampling_source": sampling_source,
                "sampling": sampling_sent,
                "client_thinking": off_block,
                "_thinking_injection": injection_info,
                "failure_origin": "infra",
            }
            if context_overflow:
                fail_row["context_overflow"] = True
            return fail_row
        wall_raw = time.perf_counter() - t0
        wall = round(wall_raw, 3)

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message", {}) if isinstance(choice, dict) else {}
        usage = data.get("usage", {}) or {}
        finish_details = choice.get("finish_details") or msg.get("finish_details") or {}
        timings = _extract_timings(usage, data)
        cached_read_tokens, reasoning_tokens = extract_token_details(usage, timings)
        prefill_ms, decode_ms, decode_tps, timing_source = _compute_timing_split(
            timings=timings,
            ttft_s=None,
            wall_raw_s=wall_raw,
            completion_tokens=_as_int(usage.get("completion_tokens")),
        )

        return {
            "case_id": case.get("id"),
            "source": case.get("source"),
            "kind": case.get("kind"),
            "wall_seconds": wall,
            "ttft_seconds": None,
            "prefill_ms": prefill_ms,
            "decode_ms": decode_ms,
            "decode_tokens_per_sec": decode_tps,
            "timing_source": timing_source,
            "streaming": False,
            "http_status": http_status,
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "cached_read_tokens": cached_read_tokens,
            "reasoning_tokens": reasoning_tokens,
            "thinking_style": resolved_style,
            "think": bool(think),
            "content": msg.get("content"),
            "reasoning_content": msg.get("reasoning_content") or msg.get("reasoning"),
            "finish_reason": choice.get("finish_reason"),
            "finish_details": finish_details,
            "timings": timings,
            "card_source": card_source,
            "card_stem": card_stem,
            "sampling_source": sampling_source,
            "sampling": sampling_sent,
            "client_thinking": off_block,
            "_response": data,
            "_thinking_injection": injection_info,
        }

    # ── Streaming path ──────────────────────────────────────────────
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    ttft: float | None = None
    finish_reason: str | None = None
    finish_details: dict[str, Any] = {}
    usage: dict[str, Any] = {}
    model_id: str | None = None
    last_chunk: dict[str, Any] = {}
    http_status: int | None = None
    marking = "unmarked"
    aborted = False
    answer_started_before_abort = False
    reasoning_tokens_at_abort = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            http_status = resp.status
            for chunk in _iter_sse_frames(resp):
                last_chunk = chunk
                if not isinstance(chunk, dict):
                    continue
                if model_id is None:
                    model_id = chunk.get("model")
                if isinstance(chunk.get("usage"), dict):
                    usage.update(chunk["usage"])
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0] if isinstance(choices[0], dict) else {}
                delta = choice.get("delta") or {}
                if not isinstance(delta, dict):
                    delta = {}
                piece_content = delta.get("content") or ""
                piece_reason = delta.get("reasoning_content") or delta.get("reasoning") or ""
                if (piece_content or piece_reason) and ttft is None:
                    ttft = time.perf_counter() - t0
                if piece_content:
                    content_parts.append(piece_content)
                if piece_reason:
                    reasoning_parts.append(piece_reason)
                fr = choice.get("finish_reason")
                if fr:
                    finish_reason = fr
                fd = choice.get("finish_details") or {}
                if fd:
                    finish_details = fd

                if not client_thinking_active:
                    continue
                if piece_reason:
                    marking = "reasoning_content"
                if marking == "reasoning_content":
                    reasoning_text = "".join(reasoning_parts)
                    if piece_content:
                        answer_started_before_abort = True
                elif "<think>" in "".join(content_parts):
                    marking = "think_tags"
                    joined = "".join(content_parts)
                    start = joined.find("<think>") + len("<think>")
                    end = joined.find("</think>", start)
                    if end == -1:
                        reasoning_text = joined[start:]
                    else:
                        reasoning_text = joined[start:end]
                        after = joined[end + len("</think>") :]
                        if after.strip():
                            answer_started_before_abort = True
                else:
                    continue

                est = _estimate_reasoning_tokens(reasoning_text)
                if est > (client_thinking_budget or 0):
                    reasoning_tokens_at_abort = est
                    aborted = True
                    break
    except Exception as e:
        err_msg, status, context_overflow = _format_run_case_transport_error(e)
        if status is not None:
            http_status = status
        stream_fail: dict[str, Any] = {
            "case_id": case.get("id"),
            "source": case.get("source"),
            "pass": False,
            "error": err_msg,
            "wall_seconds": round(time.perf_counter() - t0, 3),
            "ttft_seconds": round(ttft, 4) if ttft is not None else None,
            "prefill_ms": round(ttft * 1000, 3) if ttft is not None else None,
            "decode_ms": None,
            "decode_tokens_per_sec": None,
            "timing_source": "stream_ttft" if ttft is not None else "none",
            "streaming": True,
            "http_status": http_status,
            "cached_read_tokens": None,
            "reasoning_tokens": None,
            "thinking_style": resolved_style,
            "think": bool(think),
            "card_source": card_source,
            "card_stem": card_stem,
            "sampling_source": sampling_source,
            "sampling": sampling_sent,
            "client_thinking": off_block,
            "_thinking_injection": injection_info,
            "failure_origin": "infra",
        }
        if context_overflow:
            stream_fail["context_overflow"] = True
        return stream_fail

    if aborted:
        partial_reasoning = "".join(reasoning_parts) if marking == "reasoning_content" else None
        if partial_reasoning is None:
            joined = "".join(content_parts)
            start = joined.find("<think>") + len("<think>")
            end = joined.find("</think>", start)
            partial_reasoning = joined[start:] if end == -1 else joined[start:end]
        cont_content, cont_ok = _client_thinking_continuation(
            url=url,
            base_messages=new_messages,
            partial_reasoning=partial_reasoning,
            terminator=_resolve_terminator(model_card),
            reply_reserve=_resolve_reply_reserve(model_card),
            model=model,
            auth_header=auth_header,
            timeout_s=timeout_s,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            min_p=min_p,
            presence_penalty=presence_penalty,
            repetition_penalty=repetition_penalty,
            extra_body=extra_body,
            thinking_style=resolved_style,
        )
        wall = round(time.perf_counter() - t0, 3)
        client_thinking_block: dict[str, Any] = {
            "mode": "client_abort",
            "requested_budget": client_thinking_budget,
            "engaged": True,
            "marking": marking,
            "reasoning_tokens_at_abort": reasoning_tokens_at_abort,
            "continuation": "ok" if cont_ok else "unsupported",
            "answer_started_before_abort": answer_started_before_abort,
        }
        return {
            "case_id": case.get("id"),
            "source": case.get("source"),
            "kind": case.get("kind"),
            "wall_seconds": wall,
            "ttft_seconds": round(ttft, 4) if ttft is not None else None,
            "prefill_ms": round(ttft * 1000, 3) if ttft is not None else None,
            "decode_ms": None,
            "decode_tokens_per_sec": None,
            "timing_source": "stream_ttft" if ttft is not None else "none",
            "streaming": True,
            "http_status": http_status,
            "prompt_tokens": None,
            "completion_tokens": None,
            "cached_read_tokens": None,
            "reasoning_tokens": reasoning_tokens_at_abort,
            "thinking_style": resolved_style,
            "think": bool(think),
            "content": cont_content if cont_ok else ("".join(content_parts) or None),
            "reasoning_content": partial_reasoning or None,
            "finish_reason": finish_reason,
            "finish_details": finish_details,
            "timings": None,
            "card_source": card_source,
            "card_stem": card_stem,
            "sampling_source": sampling_source,
            "sampling": sampling_sent,
            "client_thinking": client_thinking_block,
            "_response": last_chunk,
            "_thinking_injection": injection_info,
        }

    wall_raw = time.perf_counter() - t0
    wall = round(wall_raw, 3)

    timings = _extract_timings(usage, last_chunk)
    cached_read_tokens, reasoning_tokens = extract_token_details(usage, timings)
    completion_tokens = _as_int(usage.get("completion_tokens"))
    prefill_ms, decode_ms, decode_tps, timing_source = _compute_timing_split(
        timings=timings,
        ttft_s=ttft,
        wall_raw_s=wall_raw,
        completion_tokens=completion_tokens,
    )

    content = "".join(content_parts) if content_parts else None
    reasoning = "".join(reasoning_parts) if reasoning_parts else None

    if client_thinking_active:
        client_thinking_final = dict(off_block)
        client_thinking_final["marking"] = marking
    else:
        client_thinking_final = off_block

    return {
        "case_id": case.get("id"),
        "source": case.get("source"),
        "kind": case.get("kind"),
        "wall_seconds": wall,
        "ttft_seconds": round(ttft, 4) if ttft is not None else None,
        "prefill_ms": prefill_ms,
        "decode_ms": decode_ms,
        "decode_tokens_per_sec": decode_tps,
        "timing_source": timing_source,
        "streaming": True,
        "http_status": http_status,
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "cached_read_tokens": cached_read_tokens,
        "reasoning_tokens": reasoning_tokens,
        "thinking_style": resolved_style,
        "think": bool(think),
        "content": content,
        "reasoning_content": reasoning,
        "finish_reason": finish_reason,
        "finish_details": finish_details,
        "timings": timings,
        "card_source": card_source,
        "card_stem": card_stem,
        "sampling_source": sampling_source,
        "sampling": sampling_sent,
        "client_thinking": client_thinking_final,
        "_response": last_chunk,
        "_thinking_injection": injection_info,
    }


def _client_thinking_continuation(
    *,
    url: str,
    base_messages: list[dict[str, Any]],
    partial_reasoning: str,
    terminator: str,
    reply_reserve: int,
    model: str,
    auth_header: str,
    timeout_s: int,
    temperature: float | None,
    top_p: float | None,
    top_k: int | None,
    min_p: float | None = None,
    presence_penalty: float | None = None,
    repetition_penalty: float | None = None,
    extra_body: dict[str, Any] | None,
    thinking_style: str = "qwen",
) -> tuple[str | None, bool]:
    """Tier-2 forced-`</think>` re-prompt — a fresh, non-streamed request."""
    messages = list(base_messages) + [
        {"role": "assistant", "content": partial_reasoning + terminator}
    ]
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": int(reply_reserve),
        "stream": False,
    }
    apply_thinking_style(body, style=thinking_style, think=False)
    if temperature is not None:
        body["temperature"] = float(temperature)
    if top_p is not None:
        body["top_p"] = float(top_p)
    if top_k is not None and top_k > 0:
        body["top_k"] = int(top_k)
    if min_p is not None:
        body["min_p"] = float(min_p)
    if presence_penalty is not None:
        body["presence_penalty"] = float(presence_penalty)
    if repetition_penalty is not None:
        body["repetition_penalty"] = float(repetition_penalty)
    if extra_body:
        body.update(extra_body)

    headers = {"Content-Type": "application/json"}
    if auth_header:
        headers["Authorization"] = auth_header
    req = urllib.request.Request(
        normalize_base_url(url) + "/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read())
    except Exception:
        return None, False
    if not isinstance(data, dict):
        return None, False
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message", {}) if isinstance(choice, dict) else {}
    content = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(content, str) or not content.strip():
        return None, False
    return content, True
