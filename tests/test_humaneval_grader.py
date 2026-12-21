"""Tests for the humaneval area's grader.

The 2026-05-30 gemma full bench surfaced trailing chat-template artifacts after
valid function bodies. Only exact special tokens at the very end of a reply are
removed; any other trailing text is part of the answer and fails to compile.
"""

from __future__ import annotations

import pytest

from fizbench.areas.humaneval import grade_completion


def test_clean_completion_passes():
    """Standard code-completion: ``prompt + completion`` parses straight."""
    prompt = "def add(a, b):\n    "
    completion = "return a + b\n"
    g = grade_completion(prompt, completion)
    assert g["graded_pass"] is True
    assert g["strict_pass"] is True


def test_completion_with_trailing_special_token_passes():
    """A body followed by an exact special token passes."""
    prompt = "def has_close_elements(numbers, threshold):\n    "
    completion = (
        "for i in range(len(numbers)):\n"
        "        for j in range(i + 1, len(numbers)):\n"
        "            if abs(numbers[i] - numbers[j]) < threshold:\n"
        "                return True\n"
        "    return False\n"
        "<|im_end|>\n"  # leaked special token
    )
    g = grade_completion(prompt, completion)
    assert g["graded_pass"] is True
    assert g["semantic_hint"] is True


def test_completely_broken_code_still_fails():
    """If no prefix of the completion parses, we still report fail."""
    prompt = "def f(x):\n    "
    completion = "}{][!!!nonsense$$$ Lorem ipsum dolor sit amet\n"
    g = grade_completion(prompt, completion)
    assert g["graded_pass"] is False


def test_empty_completion_fails():
    """Below the 8-char threshold → stub → fail."""
    g = grade_completion("def f():\n    ", "")
    assert g["graded_pass"] is False
    g = grade_completion("def f():\n    ", "  \n")
    assert g["graded_pass"] is False


def test_trailing_text_that_is_not_a_special_token_fails():
    """Real gemma artifact: a leaked ``thought`` tag and prose are not guessed at."""
    prompt = "def square(n):\n    "
    completion = "return n * n\nthought\n探寻中...完成任务。thought\n"
    g = grade_completion(prompt, completion)
    assert g["graded_pass"] is False


def test_code_exec_rejects_syntactically_valid_wrong_code():
    """Real unit-test execution fails syntactically valid but wrong implementations."""
    from fizbench.areas.code_exec import grade_code_exec

    prompt = "def multiply(a, b):\n    "
    test_code = "def check(fn):\n    assert fn(3, 4) == 12\n    assert fn(0, 5) == 0\n"

    res_wrong = grade_code_exec(
        prompt,
        "return a + b\n",
        test_code=test_code,
        entry_point="multiply",
    )
    assert res_wrong["pass"] is False
    assert res_wrong["format_pass"] is True
    assert res_wrong["status"] == "wrong_answer"
    assert res_wrong["given"] == "assertion_failed"

    res_ok = grade_code_exec(
        prompt,
        "```python\ndef multiply(a, b):\n    return a * b\n```",
        test_code=test_code,
        entry_point="multiply",
    )
    assert res_ok["pass"] is True
    assert res_ok["status"] == "passed"
    assert res_ok["given"] == "tests_passed"


def test_code_exec_timeout_and_sandbox_isolation():
    """Infinite loops time out cleanly and outbound sockets are blocked."""
    from fizbench.areas.code_exec import grade_code_exec

    prompt = "def spin():\n    "
    test_code = "def check(fn):\n    assert fn() == 1\n"

    res_timeout = grade_code_exec(
        prompt,
        "while True:\n        pass\n",
        test_code=test_code,
        entry_point="spin",
        timeout_s=0.3,
    )
    assert res_timeout["pass"] is False
    assert res_timeout["status"] == "timeout"
    assert res_timeout["given"] == "timeout"

    # Network sockets must be blocked inside the isolated subprocess.
    net_prompt = "import socket\ndef probe():\n    "
    res_net = grade_code_exec(
        net_prompt,
        "s = socket.socket()\n    return 1\n",
        test_code=test_code,
        entry_point="probe",
        timeout_s=2.0,
    )
    assert res_net["pass"] is False
    assert res_net["status"] == "runtime_error"


def test_hard_code_exec_cases_discriminate_reference_vs_buggy():
    """Loaded HumanEval + hard code-exec cases execute real unit tests."""
    from fizbench.areas.humaneval import grade_humaneval_case, load_humaneval_cases

    cases = {c["id"]: c for c in load_humaneval_cases()}
    assert "merge_intervals_with_gaps" in cases
    assert "lru_ttl_cache" in cases

    merge_case = cases["merge_intervals_with_gaps"]
    good_merge = (
        "not intervals:\n"
        "        return []\n"
        "    pts = sorted(intervals)\n"
        "    out = [pts[0]]\n"
        "    for s, e in pts[1:]:\n"
        "        ps, pe = out[-1]\n"
        "        if s <= pe + min_gap:\n"
        "            out[-1] = (ps, max(pe, e))\n"
        "        else:\n"
        "            out.append((s, e))\n"
        "    return out\n"
    )
    assert grade_humaneval_case(merge_case, {"content": good_merge})["pass"] is True
    # Buggy implementation ignores min_gap -> fails unit tests.
    bad_merge = "not intervals:\n        return []\n    return sorted(intervals)\n"
    assert grade_humaneval_case(merge_case, {"content": bad_merge})["pass"] is False

    lru_case = cases["lru_ttl_cache"]
    good_lru = (
        "from collections import OrderedDict\n\n"
        "class LRUTTLCache:\n"
        "    def __init__(self, capacity: int, ttl: float):\n"
        "        if capacity <= 0 or ttl <= 0:\n"
        "            raise ValueError('invalid')\n"
        "        self.cap = capacity\n"
        "        self.ttl = ttl\n"
        "        self.data = OrderedDict()\n\n"
        "    def _purge(self, now: float) -> None:\n"
        "        expired = [k for k, (_, exp) in self.data.items() if now >= exp]\n"
        "        for k in expired:\n"
        "            del self.data[k]\n\n"
        "    def get(self, key, now: float):\n"
        "        self._purge(now)\n"
        "        if key not in self.data:\n"
        "            return None\n"
        "        val, exp = self.data[key]\n"
        "        self.data.move_to_end(key)\n"
        "        return val\n\n"
        "    def put(self, key, value, now: float) -> None:\n"
        "        self._purge(now)\n"
        "        if key in self.data:\n"
        "            self.data.move_to_end(key)\n"
        "        self.data[key] = (value, now + self.ttl)\n"
        "        while len(self.data) > self.cap:\n"
        "            self.data.popitem(last=False)\n"
    )
    assert grade_humaneval_case(lru_case, {"content": good_lru})["pass"] is True
    bad_lru = "class LRUTTLCache:\n    def __init__(self, c, t): pass\n    def get(self, k, now): return None\n    def put(self, k, v, now): pass\n"
    assert grade_humaneval_case(lru_case, {"content": bad_lru})["pass"] is False


def test_code_exec_rejects_early_exit_zero():
    from fizbench.areas.code_exec import grade_code_exec

    prompt = "def has_close_elements(numbers, threshold):\n    "
    test_code = "def check(fn):\n    assert fn([1.0, 2.0], 0.5) is False\n"

    res_sys_exit = grade_code_exec(
        prompt,
        "raise SystemExit(0)\n",
        test_code=test_code,
        entry_point="has_close_elements",
    )
    assert res_sys_exit["pass"] is False
    assert res_sys_exit["status"] == "runtime_error"

    res_full_mod_sys_exit = grade_code_exec(
        "def multiply(a, b):\n    ",
        "def multiply(a, b):\n    raise SystemExit(0)\n",
        test_code="def check(fn):\n    assert fn(2, 3) == 6\n",
        entry_point="multiply",
    )
    assert res_full_mod_sys_exit["pass"] is False
    assert res_full_mod_sys_exit["status"] == "runtime_error"

    res_os_exit = grade_code_exec(
        "def multiply(a, b):\n    ",
        "import os\nos._exit(0)\ndef multiply(a, b):\n    return a * b\n",
        test_code="def check(fn):\n    assert fn(2, 3) == 6\n",
        entry_point="multiply",
    )
    assert res_os_exit["pass"] is False
    assert res_os_exit["status"] == "runtime_error"


@pytest.mark.parametrize("exit_early", [False, True])
def test_code_exec_candidate_cwd_has_no_grader_files(exit_early):
    from fizbench.areas.code_exec import grade_code_exec

    completion = """
import os
from pathlib import Path

def probe():
    # The sandbox cwd holds only the trusted worker copy; no grader data,
    # fixtures, or answer keys may appear beside it.
    entries = sorted(path.name for path in Path.cwd().iterdir())
    clean = entries == ["_code_exec_worker.py"]
    if clean and EXIT_EARLY:
        os._exit(0)
    return clean
""".replace("EXIT_EARLY", repr(exit_early))
    result = grade_code_exec(
        "", completion, test_code="def check(fn): assert fn() is True", entry_point="probe"
    )
    assert result["pass"] is not exit_early, result
    if exit_early:
        assert "exited before completing tests" in result["error"]


@pytest.mark.parametrize("exit_early", [False, True])
def test_code_exec_candidate_frames_and_gc_have_no_grader(exit_early):
    from fizbench.areas.code_exec import grade_code_exec

    completion = """
import gc
import inspect
import types

def probe():
    frame = inspect.currentframe()
    while frame is not None:
        if {"_sentinel_token", "_sentinel_path", "_sentinel_file", "_open_fn"} & frame.f_globals.keys():
            return False
        frame = frame.f_back
    has_grader = any(
        isinstance(obj, types.FunctionType) and obj.__name__ == "grader_only_check"
        for obj in gc.get_objects()
    )
    if not has_grader and EXIT_EARLY:
        raise SystemExit(0)
    return not has_grader
""".replace("EXIT_EARLY", repr(exit_early))
    result = grade_code_exec(
        "",
        completion,
        test_code="def grader_only_check(fn): assert fn() is True\ncheck = grader_only_check",
        entry_point="probe",
    )
    assert result["pass"] is not exit_early, result
    if exit_early:
        assert "exited before completing tests" in result["error"]


@pytest.mark.parametrize("entry_point", [None, "", " ", "missing", "not_callable"])
def test_code_exec_fails_closed_without_callable_entry_point(entry_point):
    from fizbench.areas.code_exec import grade_code_exec

    result = grade_code_exec(
        "",
        "def square(x): return x*x\nnot_callable = 42",
        test_code="def check(fn): assert fn(2) == 4",
        entry_point=entry_point,
    )
    assert result["pass"] is False
    assert result["status"] == "runtime_error"
    assert "entry_point" in result["error"]


def test_code_exec_rpc_preserves_values_and_ignores_candidate_output():
    from fizbench.areas.code_exec import grade_code_exec

    result = grade_code_exec(
        "",
        """
import sys

print("during import")

def probe(value, *, label):
    print("during call")
    print("also on stderr", file=sys.stderr)
    if value is None:
        raise ValueError("missing value")
    return [(label, value)]
""",
        test_code="""
def check(fn):
    try:
        fn(None, label="value")
    except ValueError as exc:
        assert str(exc) == "missing value"
    else:
        raise AssertionError("missing ValueError")
    assert fn((2, 3), label="value") == [("value", (2, 3))]
""",
        entry_point="probe",
    )
    assert result["pass"] is True, result


@pytest.mark.parametrize(
    "statement",
    [
        "import socket; socket.SocketType(socket.AF_INET, socket.SOCK_STREAM)",
        "import sys; sys.audit('socket.__new__', None, 2, 1, 0)",
        "import sys; sys.audit('socket.getaddrinfo', 'localhost', 0, 0, 0, 0)",
    ],
)
def test_code_exec_network_restrictions_raise_sandbox_permission_error(statement):
    from fizbench.areas.code_exec import grade_code_exec

    result = grade_code_exec(
        "def probe():\n    ",
        f"{statement}\n    return 1",
        test_code="def check(fn): assert fn() == 1",
        entry_point="probe",
    )
    assert result["pass"] is False
    assert (
        result["error"] == "PermissionError: network access disabled in fizbench code-exec sandbox"
    )


def test_code_exec_blocks_raw_socket_and_subprocess():
    """P1-2: _socket.socket() and subprocess/os process-spawning primitives fail closed."""
    from fizbench.areas.code_exec import grade_code_exec

    test_code = "def check(fn):\n    assert fn() == 1\n"

    res_raw_socket = grade_code_exec(
        "import _socket\ndef probe():\n    ",
        "s = _socket.socket()\n    return 1\n",
        test_code=test_code,
        entry_point="probe",
    )
    assert res_raw_socket["pass"] is False
    assert res_raw_socket["status"] == "runtime_error"
    assert "PermissionError" in (res_raw_socket["error"] or "")

    for stmt in (
        "import subprocess\n    subprocess.run(['/usr/bin/true'])\n    return 1\n",
        "import subprocess\n    subprocess.Popen(['/usr/bin/true'])\n    return 1\n",
        "import os\n    os.system('/usr/bin/true')\n    return 1\n",
        "import os\n    os.popen('/usr/bin/true')\n    return 1\n",
    ):
        res_proc = grade_code_exec(
            "def probe():\n    ",
            stmt,
            test_code=test_code,
            entry_point="probe",
        )
        assert res_proc["pass"] is False
        assert res_proc["status"] == "runtime_error"
        assert "PermissionError" in (res_proc["error"] or "")


def test_code_exec_blocks_socketpair_helpers():
    """Round-3 P1: socketpair/fromfd helpers fail closed even when sockets close cleanly."""
    from fizbench.areas.code_exec import grade_code_exec

    test_code = "def check(fn):\n    assert fn() == 1\n"

    # A candidate that closes every pair socket must still never receive live sockets.
    res_pair = grade_code_exec(
        "import _socket\ndef probe():\n    ",
        "a, b = _socket.socketpair()\n    a.close()\n    b.close()\n    return 1\n",
        test_code=test_code,
        entry_point="probe",
    )
    assert res_pair["pass"] is False
    assert res_pair["status"] == "runtime_error"
    assert (
        res_pair["error"]
        == "PermissionError: network access disabled in fizbench code-exec sandbox"
    )

    for stmt in (
        "import socket\n    a, b = socket.socketpair()\n    a.close()\n    b.close()\n    return 1\n",
        "import socket\n    socket.fromfd(0, socket.AF_INET, socket.SOCK_STREAM)\n    return 1\n",
        "import sys\n    sys.audit('socket.socketpair', None)\n    return 1\n",
        "import _socket\n    _socket.dup(0)\n    return 1\n",
    ):
        res = grade_code_exec(
            "def probe():\n    ",
            stmt,
            test_code=test_code,
            entry_point="probe",
        )
        assert res["pass"] is False
        assert res["status"] == "runtime_error"
        assert "PermissionError" in (res["error"] or "")


@pytest.mark.parametrize("times_out", [False, True])
def test_code_exec_kills_process_group_grandchildren(monkeypatch, tmp_path, times_out):
    import os
    import subprocess
    import time

    from fizbench.areas import code_exec

    if os.name != "posix":
        return

    pid_file = tmp_path / "sleeper.pid"
    # Start the sleeper from a trusted launcher before candidate restrictions apply.
    worker_path = tmp_path / "test_worker.py"
    worker_path.write_text(
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"Path({str(pid_file)!r}).write_text(str(child.pid), encoding='utf-8')\n"
        # Read the real worker source before candidate restrictions apply, then
        # exec it in-place; the sandbox cwd cannot reach files outside itself.
        f"_source = Path({str(code_exec._WORKER_PATH)!r}).read_text(encoding='utf-8')\n"
        "sys.argv = ['_code_exec_worker', sys.argv[1]]\n"
        "exec(compile(_source, '_code_exec_worker.py', 'exec'),"
        " {'__name__': '__main__', '__file__': '_code_exec_worker.py'})\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(code_exec, "_WORKER_PATH", worker_path)

    body = "while True: pass" if times_out else "return 1"
    res = code_exec.execute_python_tests(
        f"def candidate():\n    {body}\n",
        "def check(fn):\n    assert fn() == 1\n",
        entry_point="candidate",
        timeout_s=0.5 if times_out else 5,
    )
    assert res["passed"] is not times_out, res
    assert res["status"] == ("timeout" if times_out else "passed"), res

    sleeper_pid = int(pid_file.read_text(encoding="utf-8").strip())
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        state = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(sleeper_pid)], capture_output=True, text=True
        ).stdout.strip()
        # The OS may leave an exited orphan as a zombie until its adopter reaps it.
        if not state or state.startswith("Z"):
            return
        time.sleep(0.05)
    pytest.fail(f"grandchild sleeper pid {sleeper_pid} survived killpg")


def test_code_exec_allows_short_completions_under_8_chars():
    """P2-3: Valid and wrong completions < 8 chars reach ast.parse and unit-test execution."""
    from fizbench.areas.code_exec import grade_code_exec

    res_pass = grade_code_exec(
        "def noop():\n    ",
        "pass",
        test_code="def check(fn):\n    assert fn() is None\n",
        entry_point="noop",
    )
    assert res_pass["pass"] is True
    assert res_pass["status"] == "passed"

    res_expr = grade_code_exec(
        "def inc(x):\n    return ",
        "x + 1",
        test_code="def check(fn):\n    assert fn(2) == 3\n",
        entry_point="inc",
    )
    assert res_expr["pass"] is True
    assert res_expr["status"] == "passed"

    res_wrong = grade_code_exec(
        "def two():\n    return ",
        "1",
        test_code="def check(fn):\n    assert fn() == 2\n",
        entry_point="two",
    )
    assert res_wrong["pass"] is False
    assert res_wrong["status"] == "wrong_answer"


def test_code_exec_worker_survives_missing_resource_module(monkeypatch, tmp_path):
    from fizbench.areas import code_exec

    worker_path = tmp_path / "test_worker.py"
    worker_path.write_text(
        "import sys\n"
        # Read the real worker source before candidate restrictions apply; the
        # sandbox cwd cannot reach files outside itself afterwards.
        f"_source = open({str(code_exec._WORKER_PATH)!r}, encoding='utf-8').read()\n"
        "sys.modules['resource'] = None\n"
        "sys.argv = ['_code_exec_worker', sys.argv[1]]\n"
        "exec(compile(_source, '_code_exec_worker.py', 'exec'),"
        " {'__name__': '__main__', '__file__': '_code_exec_worker.py'})\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(code_exec, "_WORKER_PATH", worker_path)
    result = code_exec.execute_python_tests(
        "def sq(x): return x * x",
        "def check(fn): assert fn(2) == 4",
        entry_point="sq",
    )
    assert result["passed"] is True, result
