"""Coding grader: chat-formatted coding answers, and the reasoning-host cap.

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
    "chat_full_function": "Here is the function:\n\n```python\ndef total_positive(numbers: List[int]) -> int:\n    return sum(n for n in numbers if n {op} 0)\n```",
    "unfenced_chat": "Sure, here you go:\n\ndef total_positive(numbers):\n    return sum(n for n in numbers if n {op} 0)\n",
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
    assert humaneval.GRADER_VERSION == 9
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


GOOD_DEF = "def total_positive(numbers):\n    return sum(n for n in numbers if n > 0)\n"
BAD_DEF = "def total_positive(numbers):\n    return 0\n"


def _fence(code: str) -> str:
    return f"```python\n{code}\n```"


@pytest.mark.parametrize(
    "completion",
    [
        # A wrong answer, then an explicitly excluded right one.
        _fence("0") + "\nFor comparison only; use the first block.\n" + _fence(GOOD_DEF),
        # A right example, then an incomplete final answer.
        GOOD_DEF + "\nFinal answer:\n\n" + _fence("def total_positive(numbers):\n"),
        _fence(GOOD_DEF) + "\nFinal answer:\n" + _fence("def total_positive(numbers):\n"),
        GOOD_DEF + "\nFinal answer:\n\ndef total_positive(numbers):\n",
        # Conflicting definitions, in either order.
        _fence(GOOD_DEF) + "\nCorrected:\n" + _fence(BAD_DEF),
        _fence(BAD_DEF) + "\nCorrected:\n" + _fence(GOOD_DEF),
        GOOD_DEF + "\n" + BAD_DEF,
        # A raw continuation with a competing fenced implementation.
        " numbers:\n        pass\n    return total\nAlternative:\n" + _fence(GOOD_DEF),
        # A raw continuation that restates a different final answer after prose.
        " numbers:\n        if n > 0:\n            total += n\n    return total\n"
        "No, the final answer is:\n    return 0\n",
    ],
)
def test_conflicting_answers_fail(completion: str) -> None:
    assert not _grade(completion)["ok"]


@pytest.mark.parametrize(
    "completion",
    [
        # The name inside a string or nested scope is not a second definition.
        _fence(
            GOOD_DEF.replace("    return", '    """\ndef total_positive(x):\n    """\n    return')
        ),
        "Here is the function:\n" + _fence(GOOD_DEF) + "\n<|im_end|>",
    ],
)
def test_single_answer_with_harmless_extras_passes(completion: str) -> None:
    assert _grade(completion)["ok"], _grade(completion)


@pytest.mark.parametrize(
    "block",
    [
        'EXAMPLE = """\ndef total_positive(numbers):\n"""',
        "def wrapper():\n    def total_positive(numbers):\n        return 0",
    ],
)
def test_quoted_or_nested_name_is_not_the_answer_block(block: str) -> None:
    # Two different blocks are ambiguous, and neither of these answers alone.
    assert not _grade(_fence(block) + "\n" + _fence(GOOD_DEF))["ok"]
    assert not _grade(_fence(block))["ok"]


@pytest.mark.parametrize("annotation", ["list", "List[int]"])
def test_future_import_module_still_runs(annotation: str) -> None:
    module = f"from __future__ import annotations\n\n{GOOD_DEF}".replace(
        "(numbers)", f"(numbers: {annotation})"
    )
    result = _grade(_fence(module))
    assert result["ok"], result


def test_truncate_number_rejects_rounding() -> None:
    case = next(c for c in humaneval.load_humaneval_cases() if c["id"] == "truncate_number")
    grade = humaneval.grade_humaneval_case
    assert grade(case, {"content": " number % 1.0"})["pass"]
    assert not grade(case, {"content": " round(number % 1.0, 3)"})["pass"]


@pytest.mark.parametrize(
    "completion",
    [
        _fence(GOOD_DEF) + "\nFinal answer:\nreturn 0",
        _fence(GOOD_DEF) + "\nFinal answer:\n0",
        _fence(GOOD_DEF) + "\nFinal answer:\n```python\n0",
        _fence(GOOD_DEF) + "\n" + _fence("total_positive = lambda numbers: 0"),
        _fence(GOOD_DEF) + "\n" + _fence("assert total_positive([1]) == 1"),
        _fence(GOOD_DEF) + "\n```text\nreturn 0\n```",
        GOOD_DEF + "\nFinal answer:\n    return 0",
        GOOD_DEF + "\nFinal answer:\nreturn 0",
        GOOD_DEF + "\nFinal answer:\n0",
        "return 0\nOr, as a comparison:\n" + GOOD_DEF,
    ],
)
def test_no_example_is_credited_over_the_final_answer(completion: str) -> None:
    assert not _grade(completion)["ok"]


def test_only_exact_special_tokens_at_the_end_are_removed() -> None:
    body = SHAPES["continuation"].format(op=">")
    assert _grade(body + "\n<|im_end|>")["ok"]
    assert _grade(body + "</s> <eos>\n")["ok"]
    for tail in ("\n<|im_end|> more", "\n```", "\nthought", "\n<|made up|>", "\nDone."):
        result = _grade(body + tail)
        # ``thought`` is valid Python, so it stays in the program that runs.
        assert result["ok"] is False, (tail, result)


@pytest.mark.parametrize(
    "final",
    [
        "[\n]",
        "```python\n[\n]\n```",
        "```\n[\n]\n```",
        "```python\n# TODO: implement\n```",
        "```python\nreturn (\n```",
        "```python\n```",
        "return (",
        "result = sum(\n    value for value in",
    ],
)
@pytest.mark.parametrize("fenced_example", [True, False])
def test_multiline_or_incomplete_final_answer_is_not_discarded(
    final: str, fenced_example: bool
) -> None:
    example = _fence(GOOD_DEF) if fenced_example else GOOD_DEF
    assert not _grade(f"Example:\n{example}\nFinal answer:\n{final}")["ok"]


def test_multiline_empty_list_after_shipped_example_fails() -> None:
    case = next(c for c in humaneval.load_humaneval_cases() if c["id"] == "filter_by_substring")
    example = _fence(
        "def filter_by_substring(strings, substring):\n"
        "    return [s for s in strings if substring in s]"
    )
    grade = humaneval.grade_humaneval_case
    assert grade(case, {"content": example})["pass"]
    assert not grade(case, {"content": f"Example:\n{example}\nFinal answer:\n[\n]"})["pass"]


@pytest.mark.parametrize("fenced", [False, True])
@pytest.mark.parametrize("marker", ["thought", "<|im_end|>", "</s>"])
def test_code_after_a_marker_is_not_discarded(marker: str, fenced: bool) -> None:
    case = next(c for c in humaneval.load_humaneval_cases() if c["id"] == "filter_by_substring")
    module = (
        "def filter_by_substring(strings, substring):\n"
        "    return [s for s in strings if substring in s]\n\n"
        f"thought = None\n{marker}\n"
        "filter_by_substring = lambda strings, substring: []"
    )
    content = _fence(module) if fenced else module
    assert not humaneval.grade_humaneval_case(case, {"content": content})["pass"]


FILTER = (
    "def filter_by_substring(strings, substring):\n"
    '''    """Keep matches.\n\n    Example:\n```\nfilter_by_substring(["ab"], "a")\n```\n    """\n'''
    "    return [s for s in strings if substring in s]"
)
WRONG_FILTER = FILTER.replace("substring in s]", "substring not in s]")


def _grade_filter(content: str) -> bool:
    case = next(c for c in humaneval.load_humaneval_cases() if c["id"] == "filter_by_substring")
    return humaneval.grade_humaneval_case(case, {"content": content})["pass"]


@pytest.mark.parametrize(
    ("opening", "closing"),
    [("~~~python", "~~~"), ("````python", "````"), ("~~~~", "~~~~~"), ("   ~~~ py title", "~~~")],
)
def test_commonmark_fences(opening: str, closing: str) -> None:
    for code, expected in ((FILTER, True), (WRONG_FILTER, False)):
        reply = f"Here is the function:\n{opening}\n{code}\n{closing}"
        assert _grade_filter(reply) is expected


@pytest.mark.parametrize(
    ("opening", "not_closing"),
    [("````python", "```"), ("~~~python", "```"), ("```python", "~~~")],
)
def test_other_or_shorter_delimiter_does_not_close(opening: str, not_closing: str) -> None:
    # The would-be closer and the text after it stay inside the block.
    reply = f"{opening}\n{FILTER}\n{not_closing}\nreturn 0"
    assert not _grade_filter(reply)


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_second_block_of_either_kind_is_ambiguous(fence: str) -> None:
    reply = f"```python\n{FILTER}\n```\n{fence}python\nreturn 0\n{fence}"
    assert not _grade_filter(reply)
