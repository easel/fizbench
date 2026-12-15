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


def test_longctx_matching_is_case_sensitive_and_budget_reserves_wrapper() -> None:
    """P2-4: Wrong-case recall fails and wrapper/needle chars fit within target budget."""
    from fizbench.areas.longctx import CHARS_PER_TOKEN, LONGCTX_CASES, build_needle_case

    case = build_needle_case(
        case_id="case-sensitive-check",
        target_tokens=512,
        facts=[("rotation_code", "KESTREL-7492-NORTH", "cobalt-router", 0.50)],
    )
    assert case["prompt_chars"] == len(case["prompt"])
    assert case["prompt_chars"] == 512 * CHARS_PER_TOKEN

    wrong_case = '{"rotation_code": "kestrel-7492-north"}'
    g_wrong = grade_longctx_case(case, _row(wrong_case))
    assert g_wrong["pass"] is False
    assert g_wrong["matched_facts"] == 0
    assert g_wrong["status"] == "failed"

    exact_case = '{"rotation_code": "KESTREL-7492-NORTH"}'
    g_right = grade_longctx_case(case, _row(exact_case))
    assert g_right["pass"] is True
    assert g_right["strict_pass"] is True

    for frontier_case in LONGCTX_CASES:
        assert frontier_case["prompt_chars"] == len(frontier_case["prompt"])
        assert frontier_case["prompt_chars"] == frontier_case["target_tokens"] * CHARS_PER_TOKEN


def test_longctx_skipped_ctx_limit_discovery_and_pass_rate_exclusion() -> None:
    """P1-3: max_ctx discovery + skipped_ctx_limit excluded from normalize/report/regrade denominators."""
    from fizbench._preflight import extract_max_ctx_from_props, resolve_endpoint_max_ctx
    from fizbench._thinking import verify_thinking_control
    from fizbench.areas.longctx import build_skipped_ctx_limit_row, load_longctx_cases
    from fizbench.normalize import normalize_result
    from fizbench.regrade import regrade_result
    from fizbench.report import _row_stats

    assert extract_max_ctx_from_props({"n_ctx": 32768}) == (32768, "props.n_ctx")
    assert extract_max_ctx_from_props({"max_model_len": 65536}) == (65536, "props.max_model_len")
    assert extract_max_ctx_from_props({"default_generation_settings": {"n_ctx": 16384}}) == (
        16384,
        "props.default_generation_settings.n_ctx",
    )
    assert extract_max_ctx_from_props({"runtime": {"max_ctx": 32768}}) == (
        32768,
        "props.runtime.max_ctx",
    )
    assert resolve_endpoint_max_ctx(cli_max_ctx=4096, props={"n_ctx": 32768}) == (4096, "cli")

    cases = load_longctx_cases(tier="quick")
    c32 = next(c for c in cases if c["target_tokens"] == 32768)
    c64 = next(c for c in cases if c["target_tokens"] == 65536)

    skipped_row = build_skipped_ctx_limit_row(
        c64,
        effective_max_ctx=32768,
        max_ctx_source="props.n_ctx",
    )
    assert skipped_row["status"] == "skipped_ctx_limit"
    assert skipped_row["graded"]["status"] == "skipped_ctx_limit"
    assert skipped_row["max_ctx"] == 32768
    assert skipped_row["max_ctx_source"] == "props.n_ctx"
    assert skipped_row["pass"] is False

    import json

    passed_row = {
        "case_id": c32["id"],
        "source": c32["source"],
        "kind": c32["kind"],
        "content": json.dumps(c32["expected_facts"]),
        "wall_seconds": 1.0,
        "reasoning_tokens": 5,
        "graded": {"pass": True, "strict_pass": True, "format_pass": True, "status": "passed"},
    }

    honored, contradicting = verify_thinking_control([passed_row, skipped_row], "think")
    assert honored is True
    assert contradicting == 0

    canon = normalize_result(
        {
            "fizbench_version": "0.3.0",
            "area": "longctx",
            "pass_rate": 100.0,
            "rows": [passed_row, skipped_row],
        }
    )
    assert canon.n == 1
    assert canon.strict_pass_rate == 1.0
    assert canon.metrics["skipped_ctx_limit"] == 1

    stats = _row_stats(canon)
    assert stats["n"] == 1
    assert stats["pass"] == 1
    assert stats["rate"] == 100.0

    regraded = regrade_result(canon)
    assert regraded.n == 1
    assert regraded.strict_pass_rate == 1.0
    assert regraded.rows[1].graded["status"] == "skipped_ctx_limit"
