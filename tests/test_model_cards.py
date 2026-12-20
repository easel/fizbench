"""Card-registry unit tests — normalization, resolution, capability gate.

Pins the contract of ``fizbench.model_cards``:

  * ``normalize_model_card_stem`` corpus (the doc's required corpus:
    ``qwen/qwen3.6-27b:free``, provider prefixes, version/quant suffixes,
    aliases, unknown → its own stem).
  * ``resolve_card`` precedence: props > bundled > none.
  * ``card_is_thinking_capable`` gate: thinking_control / terminator_hint
    → capable; bare card → not.

The bundled-lookup test depends on ``qwen3.6-27b.json`` being present under
``fizbench/_model_cards/``. If package data is absent, lookup degrades to
``"none"`` and the bundled-hit assertion is skipped.
"""

from __future__ import annotations

import pytest

from fizbench.model_cards import (
    _bundled_cards,
    card_is_thinking_capable,
    normalize_model_card_stem,
    resolve_card,
)

# ────────────────────────────────────────────────────────────────────
# Normalization corpus — mirrors docs/client-thinking-budget.md
# ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # OpenRouter route: provider prefix + :free suffix.
        ("qwen/qwen3.6-27b:free", "qwen3.6-27b"),
        # HF org/repo with mixed case.
        ("Qwen/Qwen3.6-27B", "qwen3.6-27b"),
        # Bare HF id.
        ("qwen3.6-27b", "qwen3.6-27b"),
        # Display-name shape: spaces → '-', lowercased.
        ("Qwen3.6 27B", "qwen3.6-27b"),
        # Underscores and tabs → '-'.
        ("Qwen3.6_27B", "qwen3.6-27b"),
        # Other route/quant suffixes after the colon.
        ("qwen/qwen3.6-27b:nitro", "qwen3.6-27b"),
        ("qwen3.6-27b:Q4_K_M", "qwen3.6-27b"),
        # Punctuation that isn't [a-z0-9.-] is dropped.
        ("Gemma-4 (26B)!", "gemma-4-26b"),
        # Unknown model keeps its own normalized stem (no card guess).
        ("mystery-model-7b", "mystery-model-7b"),
        ("Unknown_Model 13B", "unknown-model-13b"),
        # Deep provider path keeps only the final segment.
        ("openrouter/qwen/qwen3.6-27b:free", "qwen3.6-27b"),
        # Non-string / empty.
        ("", ""),
    ],
)
def test_normalize_corpus(raw: str, expected: str) -> None:
    assert normalize_model_card_stem(raw) == expected


def test_normalize_non_string() -> None:
    assert normalize_model_card_stem(None) == ""  # type: ignore[arg-type]


# ────────────────────────────────────────────────────────────────────
# resolve_card precedence: props > bundled > none
# ────────────────────────────────────────────────────────────────────


def _props_card() -> dict:
    return {"name": "From Props", "thinking_terminator_hint": "</think>\n\n"}


def test_resolve_props_beats_bundled() -> None:
    """A /props card wins even when the id also matches a bundled stem."""
    card, source = resolve_card("qwen/qwen3.6-27b:free", _props_card())
    assert source == "props"
    assert card == _props_card()


def test_resolve_bundled_when_no_props() -> None:
    """No props card → bundled registry lookup by normalized stem."""
    card, source = resolve_card("qwen/qwen3.6-27b:free", None)
    if "qwen3.6-27b" in _bundled_cards():
        assert source == "bundled"
        assert isinstance(card, dict)
        # Canonical qwen card carries enough metadata to enable thinking control.
        assert card_is_thinking_capable(card)
    else:
        # No packaged cards in this checkout — degrades to none.
        assert source == "none"
        assert card is None


def test_resolve_none_for_unknown() -> None:
    card, source = resolve_card("some-unknown-model-99b", None)
    assert source == "none"
    assert card is None


def test_resolve_empty_props_dict_falls_through() -> None:
    """An empty {} props card is not authoritative — fall to bundled/none."""
    card, source = resolve_card("some-unknown-model-99b", {})
    assert source == "none"
    assert card is None


# ────────────────────────────────────────────────────────────────────
# Capability gate
# ────────────────────────────────────────────────────────────────────


def test_capable_with_thinking_control() -> None:
    assert card_is_thinking_capable({"thinking_control": {"think_prompt_token": "/think"}})


def test_capable_with_terminator_hint() -> None:
    assert card_is_thinking_capable({"thinking_terminator_hint": "</think>\n\n"})


def test_not_capable_bare_card() -> None:
    assert not card_is_thinking_capable({"name": "Plain Model", "max_tokens": 4096})


def test_not_capable_none() -> None:
    assert not card_is_thinking_capable(None)


def test_not_capable_empty_thinking_control() -> None:
    assert not card_is_thinking_capable({"thinking_control": {}})
    assert not card_is_thinking_capable({"thinking_terminator_hint": ""})


# ────────────────────────────────────────────────────────────────────
# Qwen4-35B-A3B bundled card
# ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("model_id", ["qwen4-35b-a3b", "Qwen/Qwen4-35B-A3B", "qwen4-35b-a3b:q4"])
def test_qwen4_35b_a3b_card_resolves(model_id: str) -> None:
    card, source = resolve_card(model_id)
    assert source == "bundled"
    assert card is not None
    assert card["name"] == "Qwen4 35B A3B"
    for key in ("name", "source", "verified_at", "max_tokens"):
        assert key in card
    assert card_is_thinking_capable(card)
    assert card["thinking_control"]["style"] == "qwen"
    assert card["max_tokens"] <= 131072
    assert card["sampling"]["top_k"] == 20


def test_qwen4_35b_a3b_card_selects_qwen_style() -> None:
    from fizbench._thinking import resolve_thinking_style

    card, _ = resolve_card("qwen4-35b-a3b")
    assert resolve_thinking_style("auto", model_id="qwen4-35b-a3b", card=card) == "qwen"


def test_qwen4_35b_a3b_non_thinking_sampling_is_mode_aware() -> None:
    from fizbench.cli import resolve_sampling
    from fizbench.model_cards import card_sampling

    card, _ = resolve_card("qwen4-35b-a3b")
    assert card_sampling(card)["temperature"] == 1.0
    assert card_sampling(card, True)["presence_penalty"] == 0.0
    assert card_sampling(card, None)["temperature"] == 1.0
    off = card_sampling(card, False)
    assert (off["temperature"], off["top_p"], off["presence_penalty"]) == (0.7, 0.8, 1.5)
    sampling, source = resolve_sampling(
        card=card,
        no_card_sampling=False,
        cli_temperature=None,
        cli_top_p=None,
        cli_top_k=None,
        think=False,
    )
    assert sampling["temperature"] == 0.7 and source == "card"


def test_card_without_non_thinking_block_keeps_one_recipe() -> None:
    from fizbench.model_cards import card_sampling

    card, _ = resolve_card("qwen3.6-27b")
    assert card_sampling(card, False) == card_sampling(card)
