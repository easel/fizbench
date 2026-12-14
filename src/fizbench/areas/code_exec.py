"""Isolated subprocess unit-test execution grader for ``code`` / ``code-exec``.

Replaces syntax-only ``ast.parse`` grading with deterministic unit-test
execution in an isolated temporary directory and sanitized ``python -I``
subprocess with wall/CPU timeouts and network socket blocking.

Stdlib-only — zero third-party runtime dependencies.
"""

from __future__ import annotations

import ast
import math
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

GRADER_VERSION = 2
DEFAULT_EXEC_TIMEOUT_S = 5.0

_FENCE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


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
            if cand.strip() and _try_parse(cand):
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
        for sep in ("", " ", "\n"):
            joined = prompt + sep + candidate
            if _try_parse(joined):
                return joined, True

    return None, True


_HARNESS_TEMPLATE = """\
import _socket
import importlib.util
import os
import pathlib
import socket
import subprocess
import sys

try:
    import resource
except ImportError:
    resource = None

# Soft CPU cap (best-effort on POSIX) so tight infinite loops fail fast.
if resource is not None:
    try:
        cpu_lim = {cpu_limit}
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_lim, cpu_lim))
    except Exception:
        pass

# Block outbound/inbound network sockets and subprocess/process spawning before loading solution.
def _blocked_network(*_a, **_kw):
    raise PermissionError("network access disabled in fizbench code-exec sandbox")

def _blocked_proc(*_a, **_kw):
    raise PermissionError("process spawning disabled in fizbench code-exec sandbox")

_socket.socket = _blocked_network
socket.socket = _blocked_network
socket.create_connection = _blocked_network

for _sp_attr in ("Popen", "run", "call", "check_call", "check_output"):
    setattr(subprocess, _sp_attr, _blocked_proc)

for _os_attr in ("system", "popen", "fork", "forkpty", "posix_spawn", "posix_spawnp"):
    if hasattr(os, _os_attr):
        setattr(os, _os_attr, _blocked_proc)

_open_fn = open
_sentinel_file = pathlib.Path(__file__).with_name({sentinel_name_repr})
_sentinel_token = {sentinel_token_repr}

_sol_path = pathlib.Path(__file__).with_name("solution.py")
_spec = importlib.util.spec_from_file_location("solution", _sol_path)
solution = importlib.util.module_from_spec(_spec)
sys.modules["solution"] = solution
_spec.loader.exec_module(solution)

TEST_CODE = {test_code_repr}
ENTRY_POINT = {entry_point_repr}

ns = dict(vars(solution))
exec(compile(TEST_CODE, "<tests>", "exec"), ns)
if "check" in ns and ENTRY_POINT:
    if ENTRY_POINT not in ns:
        raise NameError(f"entry_point {{ENTRY_POINT!r}} not defined in solution")
    ns["check"](ns[ENTRY_POINT])

with _open_fn(_sentinel_file, "w", encoding="utf-8") as _sf:
    _sf.write(_sentinel_token)
"""


def execute_python_tests(
    program_source: str,
    test_code: str,
    *,
    entry_point: str | None = None,
    timeout_s: float = DEFAULT_EXEC_TIMEOUT_S,
) -> dict[str, Any]:
    """Execute ``program_source`` against ``test_code`` in an isolated subprocess."""
    cpu_limit = max(1, math.ceil(timeout_s) + 1)
    sentinel_name = f".fizbench_sentinel_{secrets.token_hex(8)}"
    sentinel_token = secrets.token_hex(32)
    harness_src = _HARNESS_TEMPLATE.format(
        cpu_limit=cpu_limit,
        sentinel_name_repr=repr(sentinel_name),
        sentinel_token_repr=repr(sentinel_token),
        test_code_repr=repr(test_code),
        entry_point_repr=repr(entry_point),
    )

    clean_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONIOENCODING": "utf-8",
    }

    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="fizbench_code_exec_") as tmpdir:
        tmp = Path(tmpdir)
        sentinel_path = tmp / sentinel_name
        (tmp / "solution.py").write_text(program_source, encoding="utf-8")
        (tmp / "_harness.py").write_text(harness_src, encoding="utf-8")
        popen_kwargs: dict[str, Any] = {
            "cwd": tmp,
            "env": clean_env,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
        }
        if os.name == "posix":
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(
            [sys.executable, "-I", "_harness.py"],
            **popen_kwargs,
        )
        try:
            stdout, stderr_out = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            try:
                proc.communicate(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            wall_ms = round((time.perf_counter() - t0) * 1000, 1)
            return {
                "passed": False,
                "status": "timeout",
                "given": "timeout",
                "error": f"execution exceeded {timeout_s}s timeout",
                "wall_ms": wall_ms,
            }

        sentinel_ok = False
        try:
            sentinel_ok = (
                proc.returncode == 0
                and sentinel_path.is_file()
                and sentinel_path.read_text(encoding="utf-8") == sentinel_token
            )
        except OSError:
            sentinel_ok = False

    wall_ms = round((time.perf_counter() - t0) * 1000, 1)
    if proc.returncode == 0 and sentinel_ok:
        return {
            "passed": True,
            "status": "passed",
            "given": "tests_passed",
            "error": None,
            "wall_ms": wall_ms,
        }

    stderr = (stderr_out or stdout or "").strip()
    if proc.returncode == 0 and not sentinel_ok:
        last_line = (
            stderr.splitlines()[-1]
            if stderr
            else "process exited early without completing tests (missing sentinel)"
        )
    else:
        last_line = stderr.splitlines()[-1] if stderr else f"exit code {proc.returncode}"
    if "AssertionError" in stderr:
        status = "wrong_answer"
        given = "assertion_failed"
    else:
        status = "runtime_error"
        given = "runtime_error"
    return {
        "passed": False,
        "status": status,
        "given": given,
        "error": last_line[:300],
        "wall_ms": wall_ms,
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
