"""Isolated subprocess unit-test execution grader for ``code`` / ``code-exec``.

Replaces syntax-only ``ast.parse`` grading with deterministic unit-test
execution in the grader process. Candidate code runs in a sanitized ``python -I``
subprocess with an empty working directory, wall/CPU timeouts, and network
and process-spawning restrictions.

Stdlib-only — zero third-party runtime dependencies.
"""

from __future__ import annotations

import ast
import io
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import tokenize
from collections.abc import Callable
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from typing import Any

from fizbench.areas._code_exec_worker import receive, send

GRADER_VERSION = 3
DEFAULT_EXEC_TIMEOUT_S = 5.0

_FENCE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)

#: Token types carrying no executable code (item 152 sol S2 / Finding #6).
_NON_CODE_TOKEN_TYPES = frozenset(
    {
        tokenize.COMMENT,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.ENCODING,
        tokenize.ENDMARKER,
    }
)


def _fragment_has_code(fragment: str) -> bool:
    """True when ``fragment`` holds at least one meaningful non-comment token.

    Comment-only completions (e.g. an indented ``# comment`` line followed by
    invalid prose that trims away) would otherwise assemble into a
    parseable-but-codeless program and grade ``wrong_answer`` with
    ``format_pass=True``. Tokens raising ``tokenize.TokenError``/
    ``IndentationError`` mid-fragment are treated leniently: real code seen
    before the error still counts, so truncated genuine code keeps flowing
    through normal compilation / ``syntax_error`` grading.
    """
    try:
        for tok in tokenize.generate_tokens(io.StringIO(fragment).readline):
            if tok.type not in _NON_CODE_TOKEN_TYPES:
                return True
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return False


def _strip_markdown_fences(text: str) -> str:
    """Extract inner code if the model wrapped its answer in markdown fences."""
    stripped = (text or "").strip()
    m = _FENCE_RE.search(stripped)
    if m:
        return m.group(1)
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2:
            inner = lines[1:]
            if inner and inner[-1].strip().startswith("```"):
                inner = inner[:-1]
            return "\n".join(inner)
    return text or ""


def _assemble_program(
    prompt: str,
    completion: str,
    *,
    kind: str = "code-completion",
    entry_point: str | None = None,
) -> tuple[str | None, bool]:
    """Build a syntactically valid Python program from ``prompt`` + ``completion``.

    Handles:
      * Markdown-fenced code emissions.
      * Full-function/module responses when the model repeats ``def <entry_point>``.
      * Mid-function continuations with progressive trailing-garbage trimming
        (up to 32 trailing lines) when chat templates leak post-body artifacts.

    Returns ``(program_source, nonempty)`` where ``program_source`` is ``None``
    when no prefix parses via ``ast.parse``.
    """
    raw = completion or ""
    cleaned = _strip_markdown_fences(raw)
    if not cleaned.strip():
        return None, False

    def _try_parse(src: str) -> bool:
        try:
            ast.parse(src)
            return True
        except (SyntaxError, ValueError):
            return False

    # Check if the completion is already a standalone module/function defining entry_point.
    if entry_point and (
        re.search(rf"^\s*(?:def|class)\s+{re.escape(entry_point)}\b", cleaned, re.MULTILINE)
        or kind == "code-exec"
    ):
        lines = cleaned.splitlines(keepends=True)
        for trim in range(min(32, len(lines)) + 1):
            cand = "".join(lines[: len(lines) - trim]) if trim else cleaned
            if cand.strip() and _try_parse(cand) and _fragment_has_code(cand):
                # If prompt has header imports/helpers and candidate lacks them,
                # check if prompt + candidate is cleaner or standalone works.
                if re.search(
                    rf"^\s*(?:def|class)\s+{re.escape(entry_point)}\b",
                    cand,
                    re.MULTILINE,
                ):
                    return cand, True
                break

    # Standard mid-function continuation: join prompt + separator + completion.
    comp_lines = cleaned.splitlines(keepends=True)
    budget = min(32, len(comp_lines))
    for trim in range(budget + 1):
        candidate = "".join(comp_lines[: len(comp_lines) - trim]) if trim else cleaned
        # Skip empty prefixes (same guard as the standalone branch above): a
        # completion whose every non-empty prefix fails to parse carries no
        # usable code, so it must fall through to ``syntax_error`` rather than
        # silently grading the bare prompt stub as ``wrong_answer`` with
        # ``format_pass=True`` (item 152 P4A-1 extraction fix).
        if not candidate.strip():
            continue
        # Reject comment-only/whitespace fragments (item 152 sol S2 / Finding
        # #6): they parse fine but carry zero code, so assembling them would
        # misclassify a codeless completion as ``wrong_answer`` with
        # ``format_pass=True`` instead of ``syntax_error``.
        if not _fragment_has_code(candidate):
            continue
        for sep in ("", " ", "\n"):
            joined = prompt + sep + candidate
            if _try_parse(joined):
                return joined, True

    return None, True


_WORKER_PATH = Path(__file__).with_name("_code_exec_worker.py").resolve()


def _check_candidate(
    proc: subprocess.Popen[bytes], program: str, test_code: str, entry_point: str
) -> None:
    assert proc.stdin is not None and proc.stdout is not None
    failure: RuntimeError | None = None

    def exchange(message: list[Any], expected: str) -> tuple[str, Any]:
        nonlocal failure
        if failure is not None:
            raise failure
        try:
            send(proc.stdin, message)
            reply = receive(proc.stdout)
            if not isinstance(reply, list) or len(reply) != 2:
                raise ValueError("invalid candidate RPC reply")
            kind, value = reply
            if kind == "error":
                raise ValueError(str(value))
            if kind != expected and not (expected == "result" and kind == "value_error"):
                raise ValueError("invalid candidate RPC reply")
        except (EOFError, OSError, ValueError, TypeError, RecursionError) as exc:
            failure = RuntimeError(str(exc))
            raise failure from exc
        return kind, value

    def call(
        operation: str, instance: int | None, method: str | None, args: tuple, kwargs: dict
    ) -> Any:
        kind, value = exchange([operation, instance, method, args, kwargs], "result")
        if kind == "value_error":
            # The RPN and topological-order checks expect ValueError for invalid inputs.
            raise ValueError(value)
        return value

    class RemoteInstance:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.handle = call("construct", None, None, args, kwargs)

        def __getattr__(self, method: str) -> Callable[..., Any]:
            def invoke(*args: Any, **kwargs: Any) -> Any:
                return call("method", self.handle, method, args, kwargs)

            return invoke

    def remote_function(*args: Any, **kwargs: Any) -> Any:
        return call("call", None, None, args, kwargs)

    namespace: dict[str, Any] = {}
    exec(compile(test_code, "<code-exec tests>", "exec", dont_inherit=True, optimize=0), namespace)
    check = namespace.get("check")
    if not callable(check):
        raise RuntimeError("unit tests must define a callable check")

    _, is_class = exchange([program, entry_point], "ready")
    if not isinstance(is_class, bool):
        raise RuntimeError("candidate did not initialize")
    check(RemoteInstance if is_class else remote_function)
    if failure is not None:
        raise failure
    exchange(["finish", None, None, [], {}], "finished")
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError(f"candidate exited with code {proc.returncode}")


def _stop_candidate(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "posix":
        try:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except PermissionError:
                # macOS can report EPERM while the session leader is exiting.
                proc.wait(timeout=0.1)
                os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        proc.kill()
    proc.wait()


def execute_python_tests(
    program_source: str,
    test_code: str,
    *,
    entry_point: str | None = None,
    timeout_s: float = DEFAULT_EXEC_TIMEOUT_S,
) -> dict[str, Any]:
    """Run trusted checks in the grader and candidate code in a separate interpreter."""
    t0 = time.perf_counter()
    status, given, error = "runtime_error", "runtime_error", "missing entry_point"
    if entry_point and entry_point.strip():
        with tempfile.TemporaryDirectory(prefix="fizbench_code_exec_") as tmpdir:
            cpu_limit = max(1, math.ceil(timeout_s) + 1)
            proc = subprocess.Popen(
                [sys.executable, "-I", "-S", "-B", str(_WORKER_PATH), str(cpu_limit)],
                cwd=tmpdir,
                env={"PATH": os.defpath},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=os.name == "posix",
            )
            outcome: SimpleQueue[tuple[str, str, str | None]] = SimpleQueue()

            def grade() -> None:
                # This thread owns the RPC streams so the caller can enforce a wall
                # deadline even if the candidate stops reading or replying.
                assert proc.stdin is not None and proc.stdout is not None
                try:
                    with proc.stdin, proc.stdout:
                        _check_candidate(proc, program_source, test_code, entry_point)
                except AssertionError as exc:
                    outcome.put(("wrong_answer", "assertion_failed", str(exc) or "AssertionError"))
                except Exception as exc:
                    outcome.put(("runtime_error", "runtime_error", str(exc) or type(exc).__name__))
                else:
                    outcome.put(("passed", "tests_passed", None))

            try:
                Thread(target=grade, daemon=True).start()
                remaining = max(0, timeout_s - (time.perf_counter() - t0))
                status, given, error = outcome.get(timeout=remaining)
            except Empty:
                status, given, error = (
                    "timeout",
                    "timeout",
                    f"execution exceeded {timeout_s}s timeout",
                )
            finally:
                _stop_candidate(proc)

    return {
        "passed": status == "passed",
        "status": status,
        "given": given,
        "error": error[:300] if error else None,
        "wall_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


def grade_code_exec(
    prompt: str,
    completion: str,
    *,
    test_code: str,
    entry_point: str | None = None,
    kind: str = "code-completion",
    timeout_s: float = DEFAULT_EXEC_TIMEOUT_S,
) -> dict[str, Any]:
    """Parse, assemble, and execute unit tests for one coding case."""
    program, nonempty = _assemble_program(
        prompt,
        completion,
        kind=kind,
        entry_point=entry_point,
    )
    if not nonempty:
        return {
            "pass": False,
            "strict_pass": False,
            "format_pass": False,
            "semantic_hint": False,
            "status": "empty",
            "given": "empty",
            "correct": "unit-tests-pass",
            "error": "empty completion",
            "exec_wall_ms": 0.0,
        }
    if program is None:
        return {
            "pass": False,
            "strict_pass": False,
            "format_pass": False,
            "semantic_hint": "return" in (completion or "") or "yield" in (completion or ""),
            "status": "syntax_error",
            "given": "syntax_error",
            "correct": "unit-tests-pass",
            "error": "failed ast.parse",
            "exec_wall_ms": 0.0,
        }

    exec_res = execute_python_tests(
        program,
        test_code,
        entry_point=entry_point,
        timeout_s=timeout_s,
    )
    passed = bool(exec_res["passed"])
    return {
        "pass": passed,
        "strict_pass": passed,
        "format_pass": True,
        "semantic_hint": "return" in program or "yield" in program,
        "status": exec_res["status"],
        "given": exec_res["given"],
        "correct": "unit-tests-pass",
        "error": exec_res["error"],
        "exec_wall_ms": exec_res["wall_ms"],
    }


def grade_code_exec_case(case: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """Grader entrypoint matching ``fizbench.cli`` ``grade_*(case, row)``."""
    completion = row.get("content") or ""
    test_code = case.get("test")
    if not isinstance(test_code, str) or not test_code.strip():
        raise ValueError(f"code-exec case {case.get('id')!r} is missing unit test code")
    return grade_code_exec(
        case["prompt"],
        completion,
        test_code=test_code,
        entry_point=case.get("entry_point"),
        kind=case.get("kind", "code-completion"),
        timeout_s=float(case.get("timeout_s", DEFAULT_EXEC_TIMEOUT_S)),
    )


# Harder discriminating coding tasks executed via unit tests in addition to
# the 10 HumanEval cases.
HARD_CODE_EXEC_CASES: list[dict[str, Any]] = [
    {
        "area": "code",
        "source": "code-exec-hard",
        "id": "merge_intervals_with_gaps",
        "kind": "code-completion",
        "entry_point": "merge_intervals",
        "prompt": (
            "from typing import List, Tuple\n\n"
            "def merge_intervals(intervals: List[Tuple[int, int]], min_gap: int = 0) -> List[Tuple[int, int]]:\n"
            '    """Merge intervals [start, end] (inclusive) when overlapping or separated\n'
            "    by <= min_gap (i.e. next_start <= cur_end + min_gap). Input may be unsorted.\n"
            "    Return sorted disjoint tuples.\n"
            '    """\n'
            "    if"
        ),
        "test": (
            "def check(candidate):\n"
            "    assert candidate([]) == []\n"
            "    assert candidate([(5, 5)]) == [(5, 5)]\n"
            "    assert candidate([(8, 10), (1, 3), (2, 6)]) == [(1, 6), (8, 10)]\n"
            "    assert candidate([(1, 2), (4, 5), (7, 8)], min_gap=2) == [(1, 8)]\n"
            "    assert candidate([(1, 2), (5, 6)], min_gap=2) == [(1, 2), (5, 6)]\n"
            "    assert candidate([(-10, -5), (-5, -1), (0, 2)], min_gap=1) == [(-10, 2)]\n"
        ),
        "answer": None,
        "domain": "code",
        "title": "merge_intervals_with_gaps",
    },
    {
        "area": "code",
        "source": "code-exec-hard",
        "id": "eval_rpn_strict",
        "kind": "code-completion",
        "entry_point": "eval_rpn",
        "prompt": (
            "from typing import List\n\n"
            "def eval_rpn(tokens: List[str]) -> int:\n"
            '    """Evaluate Reverse Polish Notation with +, -, *, / (truncating toward zero).\n'
            "    Raise ValueError on empty input, insufficient operands, leftover stack, or /0.\n"
            '    """\n'
            "    stack:"
        ),
        "test": (
            "def check(candidate):\n"
            "    assert candidate(['2', '1', '+', '3', '*']) == 9\n"
            "    assert candidate(['4', '13', '5', '/', '+']) == 6\n"
            "    assert candidate(['7', '-3', '/']) == -2\n"
            "    assert candidate(['-7', '3', '/']) == -2\n"
            "    assert candidate(['10', '6', '9', '3', '+', '-11', '*', '/', '*', '17', '+', '5', '+']) == 22\n"
            "    for bad in ([], ['+'], ['1', '2'], ['1', '0', '/'], ['1', 'x', '+']):\n"
            "        try:\n"
            "            candidate(bad)\n"
            "            raise AssertionError(f'expected ValueError for {bad!r}')\n"
            "        except ValueError:\n"
            "            pass\n"
        ),
        "answer": None,
        "domain": "code",
        "title": "eval_rpn_strict",
    },
    {
        "area": "code",
        "source": "code-exec-hard",
        "id": "topological_sort_kahn",
        "kind": "code-completion",
        "entry_point": "topo_order",
        "prompt": (
            "import heapq\n"
            "from typing import Dict, List\n\n"
            "def topo_order(graph: Dict[str, List[str]]) -> List[str]:\n"
            '    """Return lexicographically smallest topological ordering of nodes where\n'
            "    graph[u] lists nodes v that depend on u (u -> v). Include nodes that appear\n"
            "    only as targets. Raise ValueError if any cycle (including self-loop) exists.\n"
            '    """\n'
            "    indeg:"
        ),
        "test": (
            "def check(candidate):\n"
            "    assert candidate({}) == []\n"
            "    assert candidate({'b': ['c'], 'a': ['c'], 'c': []}) == ['a', 'b', 'c']\n"
            "    assert candidate({'a': ['b', 'd'], 'c': ['b']}) == ['a', 'c', 'b', 'd']\n"
            "    for cyc in ({'a': ['a']}, {'a': ['b'], 'b': ['a']}, {'a': ['b'], 'b': ['c'], 'c': ['b']}):\n"
            "        try:\n"
            "            candidate(cyc)\n"
            "            raise AssertionError(f'expected ValueError for {cyc!r}')\n"
            "        except ValueError:\n"
            "            pass\n"
        ),
        "answer": None,
        "domain": "code",
        "title": "topological_sort_kahn",
    },
    {
        "area": "code",
        "source": "code-exec-hard",
        "id": "lru_ttl_cache",
        "kind": "code-exec",
        "entry_point": "LRUTTLCache",
        "prompt": (
            "Implement a Python class `LRUTTLCache` with:\n"
            "- `__init__(self, capacity: int, ttl: float)` (raise ValueError if capacity <= 0 or ttl <= 0)\n"
            "- `get(self, key, now: float)` -> value or None (expired entries with `now >= expires_at` are evicted)\n"
            "- `put(self, key, value, now: float)` -> inserts/updates key with `expires_at = now + ttl`, marks MRU, evicts expired first then LRU if over capacity.\n"
            "Output ONLY valid Python code."
        ),
        "test": (
            "def check(cls):\n"
            "    c = cls(2, 10.0)\n"
            "    c.put('a', 1, 0.0)\n"
            "    c.put('b', 2, 1.0)\n"
            "    assert c.get('a', 2.0) == 1\n"
            "    c.put('c', 3, 3.0)  # 'b' is LRU\n"
            "    assert c.get('b', 4.0) is None\n"
            "    assert c.get('a', 9.9) == 1\n"
            "    assert c.get('a', 10.0) is None  # expired at now >= 10.0\n"
            "    c.put('d', 4, 11.0)\n"
            "    assert c.get('c', 12.0) == 3\n"
            "    assert c.get('d', 12.0) == 4\n"
        ),
        "answer": None,
        "domain": "code",
        "title": "lru_ttl_cache",
    },
    {
        "area": "code",
        "source": "code-exec-hard",
        "id": "parse_semver_sort",
        "kind": "code-completion",
        "entry_point": "sort_semver",
        "prompt": (
            "from typing import List\n\n"
            "def sort_semver(versions: List[str]) -> List[str]:\n"
            '    """Sort SemVer 2.0 strings (MAJOR.MINOR.PATCH[-prerelease][+build]) ascending.\n'
            "    Prerelease < release; numeric prerelease ids compare numerically and < lexical ids;\n"
            "    build metadata (+...) is ignored for ordering (preserve original string).\n"
            '    """\n'
            "    def"
        ),
        "test": (
            "def check(candidate):\n"
            "    inp = ['1.0.0', '1.0.0-alpha', '1.0.0-alpha.1', '1.0.0-1', '1.0.0-alpha.beta', '1.0.0-beta', '1.0.0-rc.1', '2.0.0', '1.0.0+build.9']\n"
            "    out = candidate(inp)\n"
            "    assert out[:6] == ['1.0.0-1', '1.0.0-alpha', '1.0.0-alpha.1', '1.0.0-alpha.beta', '1.0.0-beta', '1.0.0-rc.1']\n"
            "    assert set(out[6:8]) == {'1.0.0', '1.0.0+build.9'}\n"
            "    assert out[8] == '2.0.0'\n"
            "    assert candidate(['0.10.0', '0.2.0', '0.2.1']) == ['0.2.0', '0.2.1', '0.10.0']\n"
        ),
        "answer": None,
        "domain": "code",
        "title": "parse_semver_sort",
    },
    {
        "area": "code",
        "source": "code-exec-hard",
        "id": "token_bucket_limiter",
        "kind": "code-exec",
        "entry_point": "TokenBucket",
        "prompt": (
            "Implement a Python class `TokenBucket` with:\n"
            "- `__init__(self, capacity: float, refill_rate: float, now: float = 0.0)` (starts full at `capacity`; raise ValueError if capacity <= 0 or refill_rate < 0)\n"
            "- `allow(self, tokens: float, now: float) -> bool`: refills `(now - last_ts) * refill_rate` clamped to `capacity` (raise ValueError if `now < last_ts` or `tokens < 0`), deducts `tokens` and returns True if available, else leaves tokens unchanged (post-refill) and returns False.\n"
            "Output ONLY valid Python code."
        ),
        "test": (
            "def check(cls):\n"
            "    tb = cls(5.0, 2.0, 0.0)\n"
            "    assert tb.allow(3.0, 0.0) is True\n"
            "    assert tb.allow(3.0, 0.0) is False\n"
            "    assert tb.allow(2.0, 0.0) is True\n"
            "    assert tb.allow(1.0, 0.25) is False  # 0.5 tokens refilled\n"
            "    assert tb.allow(1.0, 0.5) is True   # 1.0 tokens available\n"
            "    assert tb.allow(5.0, 100.0) is True # clamped to capacity=5.0\n"
            "    assert tb.allow(1.0, 100.0) is False\n"
        ),
        "answer": None,
        "domain": "code",
        "title": "token_bucket_limiter",
    },
]
