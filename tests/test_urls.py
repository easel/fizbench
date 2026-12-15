"""Unit tests for shared base-URL normalization (item 152, polish P4A-1).

Phase 4A ran ``--url`` values in five equivalent shapes and naive suffix
appending produced doubled-up ``/v1/v1/chat/completions`` URLs. These tests
pin the single normalization rule every call site (runner, preflight, probe,
snapshot, forge, agent_recorded, cli error messages) now shares.
"""

from __future__ import annotations

import pytest

from fizbench._urls import normalize_base_url

# The five endpoint shapes operators paste in practice, with the exact
# normalized base each must collapse to. Callers append "/v1/..." themselves
# afterwards, so none of these may retain a trailing "/v1" segment.
_FIVE_SHAPES = [
    ("http://host:18440", "http://host:18440"),
    ("http://host:18440/", "http://host:18440"),
    ("http://host:18440/v1", "http://host:18440"),
    ("http://host:18440/v1/", "http://host:18440"),
    ("http://host:18440/proxy/v1", "http://host:18440/proxy"),
]


@pytest.mark.parametrize(("raw", "expected"), _FIVE_SHAPES)
def test_all_five_url_shapes_normalize(raw: str, expected: str) -> None:
    assert normalize_base_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "https://api.example.com/v1beta",
        "https://api.example.com/v11",
        "https://api.example.com/v10",
        "https://api.example.com/v2",
        "https://api.example.com/v1/chat",
        "https://gw.example.com/api/version1",
    ],
)
def test_non_v1_lookalikes_are_untouched(raw: str) -> None:
    """Only an exact trailing ``/v1`` segment strips — never lookalikes."""
    assert normalize_base_url(raw) == raw


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  http://host:18440/v1  ", "http://host:18440"),
        ("http://host:18440///", "http://host:18440"),
        ("http://host:18440/v1//", "http://host:18440"),
        ("http://host:18440//v1/", "http://host:18440"),
        ("http://host:18440/proxy/v1/", "http://host:18440/proxy"),
        ("", ""),
        (None, ""),
    ],
)
def test_whitespace_slashes_and_empty_inputs(raw: str | None, expected: str) -> None:
    assert normalize_base_url(raw) == expected


def test_idempotent_on_every_realistic_shape() -> None:
    """Normalizing an already-normalized URL (or any realistic input) is a
    no-op on the second pass — callers may safely re-normalize."""
    inputs = [raw for raw, _ in _FIVE_SHAPES] + [
        "https://api.example.com/v1beta",
        "https://api.example.com/v11",
        "  http://host:18440/v1/  ",
        "http://host:18440///",
        "",
    ]
    for raw in inputs:
        once = normalize_base_url(raw)
        assert normalize_base_url(once) == once, f"not idempotent for {raw!r}"


def test_appended_suffix_never_doubles_v1() -> None:
    """The end-to-end contract: appending the OpenAI suffix after
    normalization yields exactly one ``/v1`` segment for all five shapes."""
    for raw, _ in _FIVE_SHAPES:
        url = normalize_base_url(raw) + "/v1/chat/completions"
        assert url.count("/v1/") == 1, url
        assert "/v1/v1" not in url, url
