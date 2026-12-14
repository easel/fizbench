"""Code-execution cases + real unit-test grader for ``--area code`` / ``code-exec``.

Loads the 10 HumanEval-style cases (upgraded with deterministic unit tests)
plus 6 harder discriminating algorithmic/systems coding tasks, and grades every
completion by isolated subprocess execution against unit tests.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fizbench.areas.code_exec import (
    DEFAULT_EXEC_TIMEOUT_S,
    HARD_CODE_EXEC_CASES,
    _assemble_program,
    grade_code_exec,
    grade_code_exec_case,
)

# Bumped from 1 -> 2 when code grading moved from syntax-only ast.parse to
# isolated subprocess unit-test execution.
GRADER_VERSION = 2

SCRIPT_DIR = Path(__file__).resolve().parent.parent
FIXTURE_PATH = SCRIPT_DIR / "fixtures" / "humaneval" / "cases.json"


def load_humaneval_cases(path: Path = FIXTURE_PATH) -> list[dict[str, Any]]:
    """Load the vendored HumanEval + hard code-exec case set."""
    payload = json.loads(path.read_text())
    raw_list = payload.get("humaneval_prompts") or payload.get("cases") or []
    out: list[dict[str, Any]] = []
    for raw in raw_list:
        out.append(
            {
                "area": "code",
                "source": "HumanEval-port",
                "id": raw["id"],
                "kind": raw.get("kind", "code-completion"),
                "entry_point": raw.get("entry_point", raw["id"]),
                "prompt": raw["prompt"],
                "test": raw.get("test"),
                "answer": None,
                "domain": "code",
                "title": raw["id"],
            }
        )
    if path == FIXTURE_PATH:
        out.extend(dict(c) for c in HARD_CODE_EXEC_CASES)
    return out


def load_autotune_preflight_prompts(path: Path = FIXTURE_PATH) -> list[tuple[str, str]]:
    """Load the autotune preflight prompt(s) — name/text tuples."""
    payload = json.loads(path.read_text())
    return [(p["id"], p["prompt"]) for p in (payload.get("autotune_preflight_prompts") or [])]


HE_CASES = load_humaneval_cases()
PROMPTS: list[tuple[str, str]] = [(c["id"], c["prompt"]) for c in HE_CASES]
AUTOTUNE_PREFLIGHT_PROMPTS: list[tuple[str, str]] = load_autotune_preflight_prompts()


def grade_completion(
    prompt: str,
    completion: str,
    *,
    test_code: str | None = None,
    entry_point: str | None = None,
    kind: str = "code-completion",
    timeout_s: float = DEFAULT_EXEC_TIMEOUT_S,
) -> dict[str, Any]:
    """Grade ``completion`` via unit-test execution when ``test_code`` is given.

    Falls back to syntax-only ``ast.parse`` verification only when a synthetic
    caller invokes ``grade_completion(prompt, completion)`` with no tests.
    """
    if test_code:
        res = grade_code_exec(
            prompt,
            completion,
            test_code=test_code,
            entry_point=entry_point,
            kind=kind,
            timeout_s=timeout_s,
        )
        return {
            "graded_pass": res["pass"],
            "strict_pass": res["strict_pass"],
            "format_pass": res["format_pass"],
            "semantic_pass": res["pass"],
            "semantic_hint": res["semantic_hint"],
            "status": res["status"],
            "given": res["given"],
            "error": res.get("error"),
            "exec_wall_ms": res.get("exec_wall_ms"),
            "ok": res["pass"],
        }

    program, nonempty = _assemble_program(prompt, completion, kind=kind, entry_point=entry_point)
    parse_pass = program is not None
    return {
        "graded_pass": parse_pass and nonempty,
        "strict_pass": parse_pass and nonempty,
        "format_pass": nonempty,
        "semantic_pass": parse_pass and nonempty,
        "semantic_hint": "return" in (completion or "") or "yield" in (completion or ""),
        "status": "passed" if (parse_pass and nonempty) else "failed",
        "ok": parse_pass and nonempty,
    }


def grade_humaneval_case(case: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """Grade one coding case using isolated unit-test execution."""
    if case.get("test"):
        return grade_code_exec_case(case, row)
    completion = row.get("content") or ""
    graded = grade_completion(case["prompt"], completion)
    return {
        "pass": graded["graded_pass"],
        "given": "parse_ok" if graded["strict_pass"] else "parse_fail",
        "correct": "parses-as-python",
        "status": graded["status"],
        "format_pass": graded["format_pass"],
        "semantic_hint": graded["semantic_hint"],
    }
