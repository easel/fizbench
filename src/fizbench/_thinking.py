"""Thinking-style dispatch and client-side thinking-control fallback.

Why this exists
---------------
Different inference providers accept different thinking/reasoning control
parameters:

  * ``qwen``      — ``chat_template_kwargs: {"enable_thinking": bool}``
                    (vLLM / SGLang / llama.cpp / ds4 / QEngine)
  * ``openai``    — ``reasoning_effort: "low"|"medium"|"high"|"none"``
                    (OpenAI / OpenRouter)
  * ``anthropic`` — ``thinking: {"type": "enabled"|"disabled", ...}``
                    (Anthropic / Claude-compatible gateways)
  * ``off``       — omit all thinking parameters (strict non-thinking endpoints)
  * ``auto``      — resolve one of the above from model card, budget flags,
                    endpoint URL, model id, and `/props` capability flags.

Sending all three API parameters simultaneously causes HTTP 400 errors on
strict endpoints. ``resolve_thinking_style`` + ``apply_thinking_style`` ensure
each request sends only the single parameter shape appropriate for the target.

Additionally, provider gateways may silently ignore API flags.
``maybe_inject_thinking_token`` provides optional prompt-level injection
(e.g. ``/think`` / ``/no_think`` for Qwen3.x), and ``verify_thinking_control``
checks post-run whether ``reasoning_tokens`` / ``reasoning_content`` honored the
requested mode.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

THINKING_STYLES = ("auto", "openai", "anthropic", "qwen", "off")

# In-band tokens documented by upstream model cards. Add new entries
# alphabetically; longest-prefix wins so ``qwen3.6`` resolves before
# ``qwen3``. Keep the keys lowercase — ``_detect_family`` lowercases the
# model id before lookup.
FAMILY_TOKENS: dict[str, dict[str, str]] = {
    "qwen3": {"think": "/think", "nothink": "/no_think"},
    "qwen3.5": {"think": "/think", "nothink": "/no_think"},
    "qwen3.6": {"think": "/think", "nothink": "/no_think"},
}

# Slack allowed on the contradiction count before we declare a run
# "not honored". 5% covers the occasional 1-2 rows where a non-thinking
# model still emits a few reasoning tokens without flipping on noise alone.
_VERIFY_SLACK = 0.05

_OPENAI_MODEL_PREFIXES = ("o1", "o3", "o4", "gpt-5", "gpt-6")
_OPENAI_NON_REASONING_PREFIXES = ("gpt-4", "gpt-3.5", "chatgpt-4o")
_QWEN_STYLE_MARKERS = (
    "qwen",
    "deepseek",
    "gemma",
    "ds4",
    "dflash",
    "laguna",
    "llama",
    "mistral",
    "phi",
)


def resolve_thinking_style(
    thinking_style: str = "auto",
    *,
    url: str = "",
    model_id: str = "",
    card: dict[str, Any] | None = None,
    thinking_budget_tokens: int | None = None,
    server_honors_api_flags: bool = False,
) -> str:
    """Resolve ``auto|openai|anthropic|qwen|off`` into a concrete wire style.

    Explicit non-``auto`` values are validated and returned verbatim.
    When ``thinking_style == "auto"``, resolution checks:
      1. Explicit ``card["thinking_style"]`` or ``card["thinking_control"]["style"]``.
      2. URL/model heuristics for Anthropic and OpenAI reasoning models.
         Non-reasoning OpenAI models on OpenAI and OpenRouter resolve to ``"off"``.
      3. Local/open-weight servers (``server_honors_api_flags`` or model
         family markers like ``qwen`` / ``gemma`` / ``deepseek``) → ``"qwen"``.
      4. Local loopback URLs → ``"qwen"``; remote gateways → ``"openai"``.
    """
    style = (thinking_style or "auto").strip().lower()
    if style in {"openai", "anthropic", "qwen", "off"}:
        return style
    if style != "auto":
        raise ValueError(f"unknown thinking_style {thinking_style!r}; expected {THINKING_STYLES}")

    if isinstance(card, dict):
        card_style = card.get("thinking_style")
        if not card_style and isinstance(card.get("thinking_control"), dict):
            card_style = card["thinking_control"].get("style")
        if isinstance(card_style, str):
            norm = card_style.strip().lower()
            if norm in {"openai", "anthropic", "qwen", "off"}:
                return norm

    url_l = (url or "").lower()
    model_l = (model_id or "").lower()

    if "anthropic.com" in url_l or "claude" in model_l or model_l.startswith("anthropic/"):
        return "anthropic"

    model_name = model_l.rsplit("/", 1)[-1]
    if model_name.startswith(_OPENAI_MODEL_PREFIXES):
        return "openai"

    host = urlsplit(url_l).hostname
    if host == "api.openai.com":
        return "off"
    if host == "openrouter.ai":
        if model_l.startswith("openai/") or model_name.startswith(_OPENAI_NON_REASONING_PREFIXES):
            return "off"
        return "openai"

    if server_honors_api_flags or any(m in model_l for m in _QWEN_STYLE_MARKERS):
        return "qwen"

    if "localhost" in url_l or "127.0.0.1" in url_l or "[::1]" in url_l:
        return "qwen"

    return "openai"


def resolve_anthropic_thinking_budget(
    max_tokens: int,
    thinking_budget_tokens: int | None,
    *,
    think: bool,
) -> int | None:
    """Resolve or validate Anthropic extended-thinking ``budget_tokens``.

    Native Messages API requires ``1024 <= budget_tokens < max_tokens`` when
    thinking is enabled. When ``think`` is false, the budget is not attached
    and this returns ``thinking_budget_tokens`` unchanged.
    """
    if not think:
        return thinking_budget_tokens
    if max_tokens <= 1024:
        raise ValueError(f"native Anthropic thinking requires max_tokens > 1024 (got {max_tokens})")
    if thinking_budget_tokens is None:
        budget = max(1024, min(4096, max_tokens // 2))
        if budget >= max_tokens:
            budget = max_tokens - 1
        return budget
    budget = int(thinking_budget_tokens)
    if budget < 1024:
        raise ValueError(f"native Anthropic thinking requires budget_tokens >= 1024 (got {budget})")
    if budget >= max_tokens:
        raise ValueError(
            f"native Anthropic thinking requires budget_tokens < max_tokens "
            f"(got budget_tokens={budget}, max_tokens={max_tokens})"
        )
    return budget


def apply_thinking_style(
    body: dict[str, Any],
    *,
    style: str,
    think: bool,
    reasoning_effort: str = "high",
    thinking_budget_tokens: int | None = None,
) -> dict[str, Any]:
    """Attach the single provider-appropriate thinking parameter to ``body``.

    Mutates and returns ``body``. ``style`` must be one of
    ``"openai"``, ``"anthropic"``, ``"qwen"``, or ``"off"``.
    """
    if style == "qwen":
        body["chat_template_kwargs"] = {"enable_thinking": bool(think)}
    elif style == "openai":
        body["reasoning_effort"] = reasoning_effort if think else "none"
    elif style == "anthropic":
        block: dict[str, Any] = {"type": "enabled" if think else "disabled"}
        if think and thinking_budget_tokens is not None:
            block["budget_tokens"] = int(thinking_budget_tokens)
        body["thinking"] = block
    elif style == "off":
        pass
    else:
        raise ValueError(f"unsupported resolved thinking style: {style!r}")
    return body


def _detect_family(model_id: str) -> str | None:
    """Longest-prefix family match on a lowercased model id."""
    if not isinstance(model_id, str) or not model_id:
        return None
    needle = model_id.lower()
    for fam in sorted(FAMILY_TOKENS.keys(), key=len, reverse=True):
        if fam in needle:
            return fam
    return None


def _resolve_tokens(
    model_id: str,
    card: dict[str, Any] | None,
) -> tuple[dict[str, str] | None, str]:
    """Pick the {think, nothink} token pair for this run."""
    if isinstance(card, dict):
        tc = card.get("thinking_control")
        if isinstance(tc, dict):
            think_tok = tc.get("think_prompt_token")
            nothink_tok = tc.get("nothink_prompt_token")
            if isinstance(think_tok, str) and isinstance(nothink_tok, str):
                return (
                    {"think": think_tok, "nothink": nothink_tok},
                    "card",
                )
    fam = _detect_family(model_id)
    if fam is not None:
        return FAMILY_TOKENS[fam], "family_map"
    return None, "none"


def maybe_inject_thinking_token(
    messages: list[dict[str, Any]],
    *,
    mode: str,
    model_id: str,
    card: dict[str, Any] | None,
    control_flag: str,
    server_honors_api_flags: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return ``(messages, info)`` with the family/card token injected."""
    info_inactive = {"active": False, "token": None, "source": "none"}

    if control_flag not in {"auto", "on", "off"}:
        return list(messages), info_inactive

    if control_flag == "off":
        return list(messages), info_inactive

    if control_flag == "auto" and server_honors_api_flags:
        return list(messages), info_inactive

    if mode not in {"think", "nothink"}:
        return list(messages), info_inactive

    tokens, source = _resolve_tokens(model_id, card)
    if tokens is None:
        return list(messages), info_inactive

    token = tokens.get(mode)
    if not isinstance(token, str) or not token:
        return list(messages), info_inactive

    if not messages:
        return list(messages), info_inactive

    new_messages = list(messages)
    last_user_idx: int | None = None
    for i in range(len(new_messages) - 1, -1, -1):
        m = new_messages[i]
        if isinstance(m, dict) and m.get("role") == "user":
            last_user_idx = i
            break
    if last_user_idx is None:
        return new_messages, info_inactive

    last_msg = dict(new_messages[last_user_idx])
    content = last_msg.get("content")
    if not isinstance(content, str):
        return new_messages, info_inactive

    stripped = content.rstrip()
    if stripped.endswith(token):
        new_messages[last_user_idx] = last_msg
        last_msg["content"] = content
        return new_messages, {"active": True, "token": token, "source": source}

    last_msg["content"] = content + " " + token if content else token
    new_messages[last_user_idx] = last_msg
    return new_messages, {"active": True, "token": token, "source": source}


def verify_thinking_control(
    rows: list[dict[str, Any]],
    requested_mode: str,
) -> tuple[bool, int]:
    """Post-run sanity check: did the server honor the requested mode?"""
    if requested_mode not in {"think", "nothink"}:
        return True, 0
    if not rows:
        return True, 0

    scored_rows = [
        r
        for r in rows
        if isinstance(r, dict)
        and r.get("status") != "skipped_ctx_limit"
        and not (
            isinstance(r.get("graded"), dict) and r["graded"].get("status") == "skipped_ctx_limit"
        )
    ]
    if not scored_rows:
        return True, 0

    contradicting = 0
    for r in scored_rows:
        tokens = r.get("reasoning_tokens")
        if tokens is None:
            tokens = r.get("thinking_tokens")
        text = r.get("reasoning_content")
        has_reasoning_tokens = isinstance(tokens, int) and tokens > 0
        has_reasoning_text = isinstance(text, str) and bool(text.strip())
        if requested_mode == "nothink":
            if has_reasoning_tokens or has_reasoning_text:
                contradicting += 1
        else:
            if not has_reasoning_tokens and not has_reasoning_text:
                contradicting += 1

    fraction = contradicting / len(scored_rows)
    honored = fraction < _VERIFY_SLACK
    return honored, contradicting


__all__ = [
    "FAMILY_TOKENS",
    "THINKING_STYLES",
    "apply_thinking_style",
    "maybe_inject_thinking_token",
    "resolve_anthropic_thinking_budget",
    "resolve_thinking_style",
    "verify_thinking_control",
]
