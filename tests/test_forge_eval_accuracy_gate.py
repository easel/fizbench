"""Tests for the forge_eval pass gate: a wrong terminal answer must not pass.

Regression test for the audit finding "forge_eval passes a wrong terminal
answer": ``run_scenario`` returns ``completeness=True, accuracy=False,
error_type=None`` when the workflow completes but ``validate`` rejects the
final report, and both forge paths used to record ``pass: true`` because they
only checked ``error_type``.
"""

from fizbench.areas.forge import _forge_row_graded_pass


class _FakeRunResult:
    """Stand-in for ``forge_eval.eval_runner.RunResult``."""

    def __init__(self, completeness: bool, accuracy, error_type=None) -> None:
        self.completeness = completeness
        self.accuracy = accuracy
        self.error_type = error_type


def test_wrong_terminal_answer_does_not_pass() -> None:
    # Workflow finished (no error) but validate rejected the findings:
    # previously graded as pass; must now be a failure.
    wrong_answer = _FakeRunResult(completeness=True, accuracy=False, error_type=None)
    assert _forge_row_graded_pass(wrong_answer) is False

    # Control cases that must still pass.
    correct = _FakeRunResult(completeness=True, accuracy=True, error_type=None)
    no_validate = _FakeRunResult(completeness=True, accuracy=None, error_type=None)
    assert _forge_row_graded_pass(correct) is True
    assert _forge_row_graded_pass(no_validate) is True

    # Errors and incomplete runs keep failing.
    errored = _FakeRunResult(completeness=False, accuracy=None, error_type="TimeoutError")
    assert _forge_row_graded_pass(errored) is False
    assert _forge_row_graded_pass(None) is False