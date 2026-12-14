"""Tests for the humaneval area's parse-pass grader.

The 2026-05-30 gemma full bench surfaced the trailing-garbage failure
mode: gemma produced valid Python function bodies but appended
chat-template artifacts (``return Falsestring``, leaked stop tokens,
hallucinated tails). ``ast.parse`` on the prompt + full completion
choked on the garbage and the grader marked the row failed even
though the actual code was correct. Pass rate on the snapshot lifts
1/10 → 8/10 once the grader tries progressive trim-from-end before
giving up.
"""

from __future__ import annotations

from fizbench.areas.humaneval import grade_completion


def test_clean_completion_passes():
    """Standard code-completion: ``prompt + completion`` parses straight."""
    prompt = "def add(a, b):\n    "
    completion = "return a + b\n"
    g = grade_completion(prompt, completion)
    assert g["graded_pass"] is True
    assert g["strict_pass"] is True


def test_completion_with_trailing_garbage_passes_after_trim():
    """Regression for the 2026-05-30 gemma run: valid function body
    followed by junk (``return Falsestring\n`` — a leaked stop token /
    chat-template artifact). The grader must trim from the end and
    pass on the prefix that parses."""
    prompt = "def has_close_elements(numbers, threshold):\n    "
    completion = (
        "for i in range(len(numbers)):\n"
        "        for j in range(i + 1, len(numbers)):\n"
        "            if abs(numbers[i] - numbers[j]) < threshold:\n"
        "                return True\n"
        "    return False\n"
        "  return Falsestring\n"  # trailing garbage with bad indent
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


def test_trailing_chat_template_tag_passes():
    """Real gemma artifact: function body + a leaked ``thought\\n`` tag."""
    prompt = "def square(n):\n    "
    completion = "return n * n\nthought\n探寻中...完成任务。thought\n"
    g = grade_completion(prompt, completion)
    assert g["graded_pass"] is True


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


def test_code_exec_sentinel_rejects_early_exit_zero():
    """P1-1: SystemExit(0) and os._exit(0) fail closed because sentinel is never written."""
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


def test_code_exec_timeout_kills_process_group_grandchildren(monkeypatch, tmp_path):
    """P1-2: Timeout kills the entire process group so forked/spawned grandchildren are reaped."""
    import os
    import time

    from fizbench.areas import code_exec

    if os.name != "posix":
        return

    pid_file = tmp_path / "sleeper.pid"
    # Spawn a grandchild inside the child session BEFORE the sandbox locks down
    # subprocess, then spin so the parent hits TimeoutExpired and must killpg.
    injected = (
        "import subprocess as _test_sp, pathlib as _test_pl, sys as _test_sys\n"
        "_test_child = _test_sp.Popen([_test_sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"_test_pl.Path({repr(str(pid_file))}).write_text(str(_test_child.pid), encoding='utf-8')\n"
        + code_exec._HARNESS_TEMPLATE
    )
    monkeypatch.setattr(code_exec, "_HARNESS_TEMPLATE", injected)

    res = code_exec.execute_python_tests(
        "def spin():\n    while True:\n        pass\n",
        "def check(fn):\n    fn()\n",
        entry_point="spin",
        timeout_s=0.3,
    )
    assert res["passed"] is False
    assert res["status"] == "timeout"

    sleeper_pid = int(pid_file.read_text(encoding="utf-8").strip())
    deadline = time.monotonic() + 2.0
    alive = True
    while time.monotonic() < deadline:
        try:
            os.kill(sleeper_pid, 0)
        except ProcessLookupError:
            alive = False
            break
        time.sleep(0.05)
    assert alive is False, f"grandchild sleeper pid {sleeper_pid} survived killpg"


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


def test_code_exec_harness_survives_missing_resource_module(tmp_path):
    """P2-7: Guarded `import resource` works when resource raises ImportError."""
    import subprocess
    import sys

    from fizbench.areas.code_exec import _HARNESS_TEMPLATE

    sentinel_name = ".sentinel_no_resource"
    sentinel_token = "tok123"
    harness_src = _HARNESS_TEMPLATE.format(
        cpu_limit=2,
        sentinel_name_repr=repr(sentinel_name),
        sentinel_token_repr=repr(sentinel_token),
        test_code_repr=repr("def check(fn):\n    assert fn(2) == 4\n"),
        entry_point_repr=repr("sq"),
    )
    (tmp_path / "solution.py").write_text("def sq(x):\n    return x * x\n", encoding="utf-8")
    (tmp_path / "_harness.py").write_text(harness_src, encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; sys.modules['resource'] = None; exec(open('_harness.py').read(), {'__file__': '_harness.py'})",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / sentinel_name).read_text(encoding="utf-8") == sentinel_token
