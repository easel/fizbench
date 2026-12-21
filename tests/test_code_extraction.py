"""Grader v4: chat-formatted coding answers, and the reasoning-host cap.

All answers here are invented. Wrong solutions must keep failing however they
are formatted.
"""

from __future__ import annotations

import pytest

from fizbench import cli
from fizbench.areas import humaneval

PROMPT = (
    "from typing import List\n\n"
    "def total_positive(numbers: List[int]) -> int:\n"
    '    """Sum the positive numbers."""\n'
    "    total = 0\n"
    "    for n in"
)
TEST = (
    "def check(candidate):\n    assert candidate([]) == 0\n    assert candidate([1, -2, 3]) == 4\n"
)

# ``{op}`` is ``>`` in the right answer and ``<`` in the wrong one.
SHAPES = {
    "continuation": " numbers:\n        if n {op} 0:\n            total += n\n    return total",
    "restated_line": "for n in numbers:\n        if n {op} 0:\n            total += n\n    return total",
    "restated_lines": "total = 0\n    for n in numbers:\n        if n {op} 0:\n            total += n\n    return total",
    "restated_dedented": "for n in numbers:\n    if n {op} 0:\n        total += n\nreturn total",
    "body_dedented": "total = sum(\n    n for n in numbers if n {op} 0\n)\nreturn total",
    "body_first_line_stripped": "result = [n for n in numbers if n {op} 0]\n    return sum(result)",
    "body_indented": "    return sum(n for n in numbers if n {op} 0)",
    "fenced_body": "```python\n    total = 0\n    for n in numbers:\n        if n {op} 0:\n            total += n\n    return total\n```",
    "chat_full_function": "Here is the function:\n\n```python\ndef total_positive(numbers: List[int]) -> int:\n    return sum(n for n in numbers if n {op} 0)\n```\n\nIt skips the rest.",
    "unfenced_chat": "Sure, here you go:\n\ndef total_positive(numbers):\n    return sum(n for n in numbers if n {op} 0)\n",
    "later_block_corrects": "```python\ndef total_positive(numbers):\n    return 0\n```\nCorrected:\n```python\ndef total_positive(numbers):\n    return sum(n for n in numbers if n {op} 0)\n```",
    "usage_block_after": "```python\ndef total_positive(numbers):\n    return sum(n for n in numbers if n {op} 0)\n```\nUsage:\n```python\nprint(total_positive([1]))\n```",
}


def _grade(completion: str, prompt: str = PROMPT) -> dict:
    return humaneval.grade_completion(
        prompt, completion, test_code=TEST, entry_point="total_positive"
    )


@pytest.mark.parametrize("shape", SHAPES)
def test_right_answer_passes_in_any_shape(shape: str) -> None:
    result = _grade(SHAPES[shape].format(op=">"))
    assert result["ok"], result


@pytest.mark.parametrize("shape", SHAPES)
def test_wrong_answer_fails_in_any_shape(shape: str) -> None:
    assert not _grade(SHAPES[shape].format(op="<"))["ok"]


@pytest.mark.parametrize(
    "completion",
    [
        # Omits the rest of the unfinished line: the grader must not invent it.
        "        if n > 0:\n            total += n\n    return total",
        # Indentation that has no single reading.
        "if not numbers:\n    return 0\n    return sum(n for n in numbers if n > 0)",
        "I cannot help with that.",
        "```python\n```",
    ],
)
def test_unrecoverable_answer_fails(completion: str) -> None:
    assert not _grade(completion)["ok"]


def test_keyword_stub_is_not_glued_to_the_answer() -> None:
    prompt = "def total_positive(numbers):\n    return"
    assert _grade("sum(n for n in numbers if n > 0)", prompt)["ok"]
    assert not _grade("sum(numbers)", prompt)["ok"]


def test_grader_version_recorded_for_coding_only() -> None:
    assert cli._grader_version("code") == f"code={humaneval.GRADER_VERSION}"
    assert humaneval.GRADER_VERSION == 4
    assert cli._grader_version("gsm8k") is None


def _runner(first: dict):
    calls: list[int] = []

    def run(**kwargs):
        calls.append(kwargs["max_tokens"])
        if len(calls) == 1:
            return dict(first)
        return {"content": "ok", "finish_reason": "stop"}

    return run, calls


CUT_OFF = {"content": "", "finish_reason": "length", "reasoning_tokens": 2048}


def test_cut_off_reasoning_reply_is_retried_and_recorded() -> None:
    run, calls = _runner(CUT_OFF)
    row = cli._run_case_with_reasoning_cap(run, "code", 8192, max_tokens=2048, think=False)
    assert calls == [2048, 8192]
    assert row["max_tokens"] == 8192
    assert row["max_tokens_escalated"] is True
    assert row["first_attempt"]["reasoning_tokens"] == 2048


@pytest.mark.parametrize(
    ("first", "area", "cap", "think"),
    [
        (CUT_OFF, "code", None, False),
        (CUT_OFF, "gsm8k", 8192, False),
        (CUT_OFF, "code", 8192, True),
        ({"content": "x", "finish_reason": "stop", "reasoning_tokens": 9}, "code", 8192, False),
        ({"content": "x = 1", "finish_reason": "length"}, "code", 8192, False),
    ],
)
def test_no_retry_otherwise(first: dict, area: str, cap: int | None, think: bool) -> None:
    run, calls = _runner(first)
    cli._run_case_with_reasoning_cap(run, area, cap, max_tokens=2048, think=think)
    assert calls == [2048]
