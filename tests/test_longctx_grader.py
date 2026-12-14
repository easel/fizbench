"""Tests for the longctx area's Risk-prefix grader.

The 2026-05-30 qwen3.6-27b thinking-enabled benchmark exposed the
strict-prefix grader as too brittle: thinking models that emit a
short transition phrase before the required ``Risk:`` line were
graded as failures even though the response contained the required
prefix on a later line. The lenient variant accepts that pattern;
the strict metric is preserved alongside for regression detection.
"""

from __future__ import annotations

from fizbench.areas.longctx import grade_longctx, grade_longctx_case


def _row(content: str) -> dict[str, str]:
    return {"content": content}


def test_pure_prefix_passes_strict_and_lenient() -> None:
    """The instruction-compliant case: response opens with ``Risk:``."""
    g = grade_longctx("", "Risk: The server's tokenization layer leaks under load.")
    assert g["graded_pass"] is True
    assert g["strict_pass"] is True
    assert g["format_pass"] is True


def test_leading_whitespace_is_ok_in_strict() -> None:
    """``Risk:`` with leading whitespace still counts as strict-prefix."""
    g = grade_longctx("", "\n  Risk: details here.")
    assert g["strict_pass"] is True
    assert g["graded_pass"] is True


def test_thinking_preamble_passes_lenient_but_not_strict() -> None:
    """Regression for the qwen3.6 thinking-mode failure: model emits a
    transition phrase, then the required ``Risk:`` line. The lenient
    grader must accept this while strict_pass records the imperfection."""
    content = (
        "Considering the limited time by the user, I have to give the "
        "solution based on the thinking directly now.\n\n\n\n"
        "Risk: The server's reliance on parsing XML tool calls and "
        "emitting them in OpenAI format during SSE streaming creates a "
        "fragile compatibility layer."
    )
    g = grade_longctx("", content)
    assert g["graded_pass"] is True, "lenient grader must accept preamble + Risk: line"
    assert g["strict_pass"] is False, "strict grader must still note the preamble"
    assert g["format_pass"] is True


def test_no_risk_anywhere_fails() -> None:
    """Response mentions risk casually but never as a line-prefix → fail."""
    g = grade_longctx(
        "",
        "The server has some risks but I'd rather discuss the architecture overall.",
    )
    assert g["graded_pass"] is False
    assert g["strict_pass"] is False


def test_too_short_fails_even_with_risk() -> None:
    """An 8-char minimum gates trivial replies."""
    g = grade_longctx("", "Risk:")
    # "Risk:" is too short — fails the nonempty bar.
    assert g["graded_pass"] is False


def test_grade_longctx_case_surfaces_strict_pass() -> None:
    """The case-level wrapper exposes strict_pass for snapshot inspection."""
    content = "Considering ...\n\nRisk: a real risk."
    out = grade_longctx_case({"prompt": ""}, _row(content))
    assert "strict_pass" in out
    assert out["strict_pass"] is False
    assert out["pass"] is True


def test_grade_longctx_case_strict_pass_when_no_preamble() -> None:
    """When the model complies strictly, strict_pass and pass both True."""
    out = grade_longctx_case(
        {"prompt": ""},
        _row("Risk: tokenization layer leaks under load."),
    )
    assert out["strict_pass"] is True
    assert out["pass"] is True


def test_needle_case_32k_to_256k_tiers_and_quick_subset() -> None:
    """LONGCTX_CASES covers 32k/64k/128k/256k tiers and quick subset."""
    from fizbench.areas.longctx import (
        FRONTIER_TARGETS,
        LONGCTX_CASES,
        QUICK_TARGETS,
        load_longctx_cases,
    )

    assert FRONTIER_TARGETS == [32768, 65536, 131072, 262144]
    assert QUICK_TARGETS == [32768, 65536]
    assert {c["target_tokens"] for c in LONGCTX_CASES} == set(FRONTIER_TARGETS)
    quick = load_longctx_cases(tier="quick")
    assert {c["target_tokens"] for c in quick} == set(QUICK_TARGETS)
    for c in LONGCTX_CASES:
        for k, val in c["expected_facts"].items():
            assert f"{k}={val}" in c["prompt"]


def test_structured_needle_recall_pass_partial_and_decoy_fail() -> None:
    """Compact deterministic multi-depth needle case grades exact JSON and partial recall."""
    from fizbench.areas.longctx import build_needle_case

    case = build_needle_case(
        case_id="compact-multi",
        target_tokens=512,
        facts=[
            ("alpha_code", "FALCON-111", "svc-a", 0.15),
            ("beta_code", "OSPREY-222", "svc-b", 0.50),
            ("gamma_code", "KESTREL-333", "svc-c", 0.85),
        ],
    )
    assert "[verified-fact] service=svc-a alpha_code=FALCON-111" in case["prompt"]
    assert "[verified-fact] service=svc-b beta_code=OSPREY-222" in case["prompt"]
    assert "[verified-fact] service=svc-c gamma_code=KESTREL-333" in case["prompt"]

    # 1. Exact JSON match -> pass & strict_pass
    exact = '{"alpha_code": "FALCON-111", "beta_code": "OSPREY-222", "gamma_code": "KESTREL-333"}'
    g_ok = grade_longctx_case(case, _row(exact))
    assert g_ok["pass"] is True
    assert g_ok["strict_pass"] is True
    assert g_ok["recall"] == 1.0
    assert g_ok["given"] == "3/3"

    # 2. Fenced JSON with preamble -> pass True, strict_pass False
    fenced = (
        "Here are the extracted facts:\n```json\n"
        '{"alpha_code": "FALCON-111", "beta_code": "OSPREY-222", "gamma_code": "KESTREL-333"}\n'
        "```"
    )
    g_fenced = grade_longctx_case(case, _row(fenced))
    assert g_fenced["pass"] is True
    assert g_fenced["strict_pass"] is True  # _extract_mapping extracts fenced JSON cleanly

    # 3. Key-value text fallback -> pass True, strict_pass False
    kv_text = "alpha_code: FALCON-111\nbeta_code: OSPREY-222\ngamma_code: KESTREL-333\n"
    g_kv = grade_longctx_case(case, _row(kv_text))
    assert g_kv["pass"] is True
    assert g_kv["strict_pass"] is False

    # 4. Partial recall (2/3) -> fail with partial status
    partial = '{"alpha_code": "FALCON-111", "beta_code": "DECOY-0000-IGNORE", "gamma_code": "KESTREL-333"}'
    g_partial = grade_longctx_case(case, _row(partial))
    assert g_partial["pass"] is False
    assert g_partial["status"] == "partial"
    assert g_partial["matched_facts"] == 2
    assert g_partial["given"] == "2/3"

    # 5. Completely wrong / unparseable -> fail
    g_bad = grade_longctx_case(case, _row("I cannot find anything."))
    assert g_bad["pass"] is False
    assert g_bad["given"] == "parse_fail"
    assert g_bad["recall"] == 0.0
