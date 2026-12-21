"""Regression test: judge invocation failures must not be cached as
permanent verdicts.

A transient outage (timeout, HTTP 529, CLI error) used to be written to
the on-disk cache as ``{"pass": false, "verdict": "off_track", "error": ...}``
and replayed forever via cache hits, permanently failing affected cases
even after the judge recovered.
"""

from __future__ import annotations


def test_judge_invocation_error_is_not_cached(tmp_path):
    from fizbench.grading import llm_judge

    state = {"fail": True}

    class _FakeBlock:
        def __init__(self, text):
            self.text = text

    class _FakeResp:
        def __init__(self, text):
            self.content = [_FakeBlock(text)]

    class _FakeMessagesAPI:
        def create(self, **kwargs):
            if state["fail"]:
                raise RuntimeError("529 Overloaded")  # transient outage
            return _FakeResp('{"verdict": "suitable_match", "rationale": "ok"}')

    class _FakeClient:
        def __init__(self):
            self.messages = _FakeMessagesAPI()

    messages = [{"role": "user", "content": "x"}]
    reference = "a"
    candidate = "b"
    kwargs = dict(
        case_id="t-err-cache",
        messages=messages,
        reference_response=reference,
        candidate_response=candidate,
        cache_root=tmp_path,
        _client_factory=_FakeClient,
    )

    # First call: the judge raises. The verdict surfaces as off_track with
    # an error string, but nothing may be persisted for it.
    v1 = llm_judge.judge_response(**kwargs)
    assert v1.passed is False
    assert v1.verdict == "off_track"
    assert v1.error is not None
    assert list(tmp_path.iterdir()) == [], (
        "errored judge verdicts must not be written to the cache"
    )

    # Plant a stale errored entry at the production cache path to prove
    # existing poisoned caches are treated as misses too.
    user_msg = llm_judge._build_judge_user_message(
        messages=messages,
        reference_response=reference,
        candidate_response=candidate,
    )
    key = llm_judge._stable_hash(
        f"backend=anthropic\n{user_msg}", reference, candidate
    )
    fname = f"{llm_judge._safe_case_id('t-err-cache')}__{key}.json"
    (tmp_path / fname).write_text(
        '{"pass": false, "verdict": "off_track", "rationale": "stale",'
        ' "cached": false, "model": "claude", "error": "RuntimeError: 529"}'
    )

    # Judge recovered: the healthy response must actually run — neither the
    # suppressed write above nor the planted errored entry may short-circuit it.
    state["fail"] = False
    v2 = llm_judge.judge_response(**kwargs)
    assert v2.cached is False
    assert v2.passed is True
    assert v2.verdict == "suitable_match"