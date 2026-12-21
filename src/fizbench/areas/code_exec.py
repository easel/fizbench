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
import keyword
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import tokenize
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from typing import Any

from fizbench.areas._code_exec_worker import receive, send

GRADER_VERSION = 5
DEFAULT_EXEC_TIMEOUT_S = 5.0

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


_FENCE_OPEN_RE = re.compile(r"^([ \t]*)```+[ \t]*([\w+.-]*)[ \t]*$")
_FENCE_CLOSE_RE = re.compile(r"^[ \t]*```+[ \t]*$")
_PYTHON_LANGS = frozenset({"", "python", "py", "python3"})


def _split_fences(text: str) -> tuple[list[str], str]:
    """``(python_blocks, text_outside_fences)``; blocks are unlabelled or Python.

    An unclosed fence counts only when it opens the answer; a stray fence
    leaked after raw code is left for the trailing-line trimming to drop.
    """
    lines = text.split("\n")
    blocks: list[str] = []
    outside: list[str] = []
    i = 0
    while i < len(lines):
        opened = _FENCE_OPEN_RE.match(lines[i].rstrip("\r"))
        if not opened:
            outside.append(lines[i])
            i += 1
            continue
        end = i + 1
        while end < len(lines) and not _FENCE_CLOSE_RE.match(lines[end].rstrip("\r")):
            end += 1
        if end == len(lines) and "\n".join(lines[:i]).strip():
            break
        if opened.group(2).lower() in _PYTHON_LANGS:
            indent = opened.group(1)
            blocks.append("".join(f"{ln.removeprefix(indent)}\n" for ln in lines[i + 1 : end]))
        i = end + 1
    return blocks, "\n".join(outside)


def _definitions_lines(source: str, name: str) -> list[str]:
    """Unindented ``def`` / ``class`` lines for ``name``."""
    pattern = rf"^(?:async\s+)?(?:def|class)\s+{re.escape(name)}\b.*"
    return re.findall(pattern, source, re.MULTILINE)


def _definitions(source: str, name: str) -> list[str]:
    """Distinct top-level definitions of ``name``.

    Names inside strings or nested scopes do not count. Source that does not
    parse is judged by its unindented ``def`` / ``class`` lines.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return _definitions_lines(source, name)
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    found = [ast.dump(n) for n in tree.body if isinstance(n, kinds) and n.name == name]
    return list(dict.fromkeys(found))


def _defines(source: str, name: str) -> bool:
    return bool(_definitions(source, name))


def _is_usage_example(block: str, name: str) -> bool:
    """True for a block that only calls ``name`` and so cannot be the answer."""
    try:
        tree = ast.parse(block)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    banned = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Return, ast.Yield)
    if any(isinstance(n, banned) for n in ast.walk(tree)):
        return False
    return bool(tree.body) and all(
        isinstance(statement, (ast.Import, ast.ImportFrom))
        or any(isinstance(n, ast.Name) and n.id == name for n in ast.walk(statement))
        for statement in tree.body
    )


def _has_other_answer(text: str, entry_point: str | None) -> bool:
    """True when discarded ``text`` holds code that competes with the answer."""
    if entry_point and _definitions_lines(text, entry_point):
        return True
    return bool(re.search(r"^[ \t]+(?:return|yield)\b", text, re.MULTILINE))


def _tail_competes(tail: str, entry_point: str | None) -> bool:
    """True when trimmed lines hold a second answer, not merely leaked junk.

    That is another definition, or more body code introduced by a sentence.
    """
    lines = tail.splitlines()
    for i, line in enumerate(lines):
        if re.match(r"[A-Za-z]\S*(?:\s+\S+){2,}", line) and not _compiles(line):
            return _has_other_answer("\n".join(lines[i:]), entry_point)
    return bool(entry_point) and bool(_definitions_lines(tail, entry_point))


def _answer_source(text: str, entry_point: str | None = None) -> str | None:
    """The one source in a reply that is its answer, or ``None`` if ambiguous.

    A fenced reply is judged on its single answer block: usage examples are
    ignored, and two different blocks, or code outside the fences, make the
    reply ambiguous. Unfenced text is returned unchanged.
    """
    blocks, outside = _split_fences(text)
    if not blocks:
        source = text
    else:
        name = entry_point or ""
        answers = [b for b in blocks if not _is_usage_example(b, name)]
        unique = list({b.strip(): b for b in answers}.values())
        if len(unique) > 1 or _has_other_answer(outside, entry_point):
            return None
        source = unique[0] if unique else blocks[0]
    if entry_point and len(_definitions(source, entry_point)) > 1:
        return None
    return source


def _compiles(source: str) -> bool:
    """Full compile, so ``return`` outside a function is rejected too."""
    try:
        compile(source, "<candidate>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return True


def _indent_of(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _min_indent(lines: list[str]) -> int | None:
    return min((len(_indent_of(ln)) for ln in lines if ln.strip()), default=None)


def _indented(lines: list[str], indent: str) -> str:
    return "\n".join(indent + ln if ln.strip() else ln for ln in lines)


def _body_start(prompt_lines: list[str]) -> int | None:
    """Index of the first body line after the function docstring."""
    closing = [i for i, ln in enumerate(prompt_lines) if ln.rstrip().endswith('"""')]
    if not closing or closing[-1] + 1 >= len(prompt_lines):
        return None
    return closing[-1] + 1


def _restated_variants(prompt_lines: list[str], lines: list[str], start: int) -> Iterator[str]:
    """Programs for an answer that begins by repeating the prompt's last lines.

    The answer must repeat every prompt line from some body line through the
    unfinished last one; those prompt lines are then replaced by the answer.
    """
    stub = prompt_lines[-1].strip()
    if not stub:
        return
    for k in range(len(prompt_lines) - 1, start - 1, -1):
        n = len(prompt_lines) - k
        if n > len(lines) or not prompt_lines[k].strip():
            continue
        if any(lines[i].strip() != prompt_lines[k + i].strip() for i in range(n - 1)):
            continue
        last = lines[n - 1].strip()
        if not last.startswith(stub):
            continue
        rest = last[len(stub) :]
        if (
            rest
            and (stub[-1].isalnum() or stub[-1] == "_")
            and (rest[0].isalnum() or rest[0] == "_")
        ):
            continue
        indent = _indent_of(prompt_lines[k])
        head = "\n".join(prompt_lines[:k]) + "\n"
        yield head + "\n".join([indent + lines[0].lstrip(), *lines[1:]])
        # The whole answer lost its indentation: shift it as one block.
        if not _indent_of(lines[0]) and _min_indent(lines[1:]) == 0:
            yield head + _indented(lines, indent)


def _continuation_variants(prompt: str, candidate: str) -> Iterator[str]:
    """Ways to join a code-completion answer to its prompt, most specific first.

    Every variant is determined by the two texts alone; unit-test results never
    influence which one is chosen.
    """
    prompt_lines = prompt.split("\n")
    start = _body_start(prompt_lines)
    lines = candidate.rstrip().split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)

    if start is not None:
        yield from _restated_variants(prompt_lines, lines, start)

    words = re.findall(r"\w+$", prompt)
    glued = bool(words) and keyword.iskeyword(words[0]) and re.match(r"\w", candidate)
    for sep in (" ", "\n") if glued else ("", " ", "\n"):
        yield prompt + sep + candidate
    if prompt.endswith(":") and candidate.startswith(":"):
        yield prompt + candidate[1:]

    # The answer is a whole function body that does not repeat the prompt.
    if start is None:
        return
    body_indent = _indent_of(prompt_lines[start])
    head = "\n".join(prompt_lines[:start]) + "\n"
    width = len(body_indent)
    first = _indent_of(lines[0])
    if len(first) == width and _min_indent(lines) == width:
        yield head + "\n".join(lines)
    elif len(first) < width and _min_indent(lines[1:]) == width:
        yield head + "\n".join([body_indent + lines[0].lstrip(), *lines[1:]])
    elif not first and _min_indent(lines) == 0:
        yield head + _indented(lines, body_indent)


def _trimmed(text: str, entry_point: str | None = None) -> Iterator[str]:
    """``text``, then ``text`` with up to 32 trailing lines removed.

    Trimming stops before it would discard a second answer.
    """
    lines = text.splitlines(keepends=True)
    for trim in range(min(32, len(lines)) + 1):
        candidate = "".join(lines[: len(lines) - trim]) if trim else text
        if trim and _tail_competes("".join(lines[len(lines) - trim :]), entry_point):
            return
        # Comment-only and whitespace fragments carry no code (item 152).
        if candidate.strip() and _fragment_has_code(candidate):
            yield candidate


def _with_prompt_imports(prompt: str, module: str) -> str:
    """``module``, plus any prompt import it uses but does not bind itself."""
    nodes = list(ast.walk(ast.parse(module)))
    used = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    bound = {
        alias.asname or alias.name.split(".")[0]
        for n in nodes
        if isinstance(n, (ast.Import, ast.ImportFrom))
        for alias in n.names
    }
    missing = []
    for line in prompt.split("\n"):
        if not re.match(r"(?:from\s+[\w.]+\s+)?import\s+[\w*]", line):
            continue
        try:
            statement = ast.parse(line).body[0]
        except SyntaxError:
            continue
        names = {a.asname or a.name.split(".")[0] for a in statement.names}
        if (names - bound) & used:
            missing.append(line + "\n")
    if not missing:
        return module
    lines = module.splitlines(keepends=True)
    # ``from __future__`` imports must stay first.
    at = max(
        (
            n.end_lineno or 0
            for n in nodes
            if isinstance(n, ast.ImportFrom) and n.module == "__future__"
        ),
        default=0,
    )
    combined = "".join(lines[:at] + missing + lines[at:])
    return combined if _compiles(combined) else module


def _standalone_program(prompt: str, code: str, entry_point: str) -> str | None:
    """A full definition of ``entry_point`` in the answer, or ``None``."""
    sources = [code]
    # Unfenced chat prose ahead of the code: drop it only if it is not Python.
    lines = code.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if re.match(r"(?:from\s|import\s|def\s|class\s|@)", line):
            if i and not _compiles("".join(lines[:i])):
                sources.append("".join(lines[i:]))
            break
    for source in sources:
        for candidate in _trimmed(source, entry_point):
            if _compiles(candidate):
                if not _defines(candidate, entry_point):
                    break
                # A restated function often omits the prompt's imports.
                return _with_prompt_imports(prompt, candidate)
    return None


def _assemble_program(
    prompt: str,
    completion: str,
    *,
    kind: str = "code-completion",
    entry_point: str | None = None,
) -> tuple[str | None, bool]:
    """Build a compilable Python program from ``prompt`` + ``completion``.

    Handles:
      * Fenced or chat-formatted answers with one unambiguous answer source.
      * Full-function/module responses when the model repeats ``def <entry_point>``.
      * Continuations that repeat the prompt's last lines or lose indentation
        where only one reading is possible.
      * Progressive trailing-garbage trimming (up to 32 lines).

    Returns ``(program_source, nonempty)`` where ``program_source`` is ``None``
    when the reply is ambiguous or nothing compiles.
    """
    code = _answer_source(completion or "", entry_point)
    if code is None:
        return None, True
    if not code.strip():
        return None, False

    if entry_point and (kind == "code-exec" or _defines(code, entry_point)):
        program = _standalone_program(prompt, code, entry_point)
        if program is not None:
            return program, True
    for candidate in _trimmed(code, entry_point):
        if kind == "code-exec":
            variants: Iterable[str] = (prompt + sep + candidate for sep in ("", " ", "\n"))
        else:
            variants = _continuation_variants(prompt, candidate)
        for program in variants:
            if _compiles(program):
                return program, True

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
            "error": "ambiguous answer or failed to compile",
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
