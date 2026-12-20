"""End-to-end smoke tests against an in-process HTTP fixture server.

Exercises the full CLI path through a real socket-level OpenAI-shape
server — driven via ``subprocess`` so we catch packaging /
console-script / argparse regressions that unit tests with mocked
urlopen would miss.

The fixture server is defined in ``conftest.py``.
"""

from __future__ import annotations

import json
import subprocess
import sys


def _run_cli(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Invoke `python -m fizbench.cli ...` and capture stdout/stderr."""
    cmd = [sys.executable, "-m", "fizbench.cli", *args]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=60,
        env={**({} if env is None else env)},
    )


def _run_cli_passthrough(*args: str) -> subprocess.CompletedProcess:
    """Same as _run_cli but inherits the parent env (for $PATH / $HOME)."""
    import os

    env = {k: v for k, v in os.environ.items()}
    return _run_cli(*args, env=env)


def test_single_area_smoke(mock_openai_server, tmp_path):
    """`fizbench --area code` against the mock server produces a JSON-out row."""
    url, captured, _ = mock_openai_server
    out_json = tmp_path / "code.json"
    result = _run_cli_passthrough(
        "--area",
        "code",
        "--base-url",
        url,
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--timeout",
        "10",
        "--json-out",
        str(out_json),
    )
    assert result.returncode == 0, f"stderr: {result.stderr}\nstdout: {result.stdout}"
    assert out_json.exists()

    data = json.loads(out_json.read_text())
    assert data["area"] == "code"
    assert data["n"] == 1
    assert len(data["rows"]) == 1
    row = data["rows"][0]
    # Mock server returned content "42\nAnswer: 42"; the row should carry it.
    assert "42" in (row.get("content") or "")
    assert row["prompt_tokens"] == 10
    assert row["completion_tokens"] == 5
    # Server populated timings — they should flow through to the row.
    assert row["timings"]["decode_tokens_per_sec"] == 100.0

    # The server saw exactly one POST to /v1/chat/completions.
    posts = [c for c in captured if c["path"] == "/v1/chat/completions"]
    assert len(posts) == 1
    assert posts[0]["body"]["model"] == "mock-model"


def test_v1_models_autoresolve(mock_openai_server, tmp_path):
    """`--model default` should hit /v1/models and pick the single exposed model."""
    url, captured, _ = mock_openai_server
    out_json = tmp_path / "code.json"
    result = _run_cli_passthrough(
        "--area",
        "code",
        "--base-url",
        url,
        # NOTE: not passing --model → CLI defaults to "default" → /v1/models hit.
        "--questions",
        "1",
        "--timeout",
        "10",
        "--json-out",
        str(out_json),
    )
    assert result.returncode == 0, f"stderr: {result.stderr}"
    # Stdout/stderr should mention the autoresolve. Wording differs by
    # how many models the server exposes; the chosen id always appears
    # in a "→ 'mock-model'" autoresolve line.
    assert "→ 'mock-model'" in (result.stdout + result.stderr)
    # And the actual POST should ship the resolved model id.
    posts = [c for c in captured if c["path"] == "/v1/chat/completions"]
    assert posts[0]["body"]["model"] == "mock-model"


def test_sweep_smoke(mock_openai_server, tmp_path):
    """`--areas all` writes per-area JSON + _summary files."""
    url, _captured, _ = mock_openai_server
    out_dir = tmp_path / "snapshots"
    result = _run_cli_passthrough(
        "--areas",
        "all",
        "--name",
        "ci-smoke",
        "--base-url",
        url,
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--timeout",
        "10",
        "--out-dir",
        str(out_dir),
    )
    assert result.returncode == 0, f"stderr: {result.stderr}\nstdout: {result.stdout}"

    snap = out_dir / "ci-smoke"
    assert snap.exists()
    # All five stdlib areas should have written a per-area JSON (forge is
    # gated by [forge] extra and skipped when anthropic isn't installed).
    expected_areas = ["smoke", "ds4-eval", "code", "longctx", "agent"]
    for area in expected_areas:
        f = snap / f"{area}.json"
        assert f.exists(), f"missing {f}"
        data = json.loads(f.read_text())
        assert data["area"] == area
        assert data["n"] == 1
    # Cost-containment guarantee: agent_recorded is OMITTED from --areas all
    # because it bills real Anthropic API spend. It must never be swept.
    assert not (snap / "agent_recorded.json").exists()
    # Combined summary files.
    assert (snap / "_summary.json").exists()
    summary = json.loads((snap / "_summary.json").read_text())
    assert summary["name"] == "ci-smoke"
    # ...and it must not appear in the combined summary either.
    assert all("agent_recorded" not in a.get("area", "") for a in summary["areas"])
    # Forge MAY be in here if [forge] extra is installed; check >= len-without-forge.
    assert len(summary["areas"]) >= len(expected_areas)
    assert (snap / "_summary.md").exists()
    md = (snap / "_summary.md").read_text()
    assert "ci-smoke" in md
    assert "| ds4-eval |" in md
    assert "| smoke |" in md


def test_preflight_aborts_on_unreachable(tmp_path):
    """Preflight aborts (exit 4) before any case runs when the URL is dead.

    v0.2.5 added a pre-run liveness check so a typo'd --url surfaces in
    ~50ms instead of after 92 timeouts. Exit code 4 = preflight bail.
    """
    out_dir = tmp_path / "snapshots"
    result = _run_cli_passthrough(
        "--areas",
        "all",
        "--name",
        "preflight-bail",
        "--base-url",
        "http://127.0.0.1:1",  # Reserved / closed in practice
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--timeout",
        "5",
        "--out-dir",
        str(out_dir),
    )
    assert result.returncode == 4, (
        f"expected exit 4 (preflight bail), got {result.returncode}\nstderr: {result.stderr}"
    )
    assert "not reachable" in result.stderr or "preflight" in result.stdout


def test_sweep_fail_fast_on_unreachable_when_preflight_skipped(tmp_path):
    """With --no-preflight, the legacy fail-fast guard still fires (exit 3)."""
    out_dir = tmp_path / "snapshots"
    result = _run_cli_passthrough(
        "--areas",
        "all",
        "--no-preflight",
        "--name",
        "fail-fast-smoke",
        "--base-url",
        "http://127.0.0.1:1",
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--timeout",
        "5",
        "--out-dir",
        str(out_dir),
    )
    assert result.returncode == 3, (
        f"expected exit 3 (fail-fast), got {result.returncode}\nstderr: {result.stderr}"
    )
    assert "appears" in result.stderr or "unreachable" in result.stderr


def test_no_fail_fast_keeps_going(tmp_path):
    """`--no-fail-fast` + `--no-preflight` lets the sweep run to completion.

    Every row is an error row; exit code 0 because pass_n == 0 isn't
    itself a failure signal.
    """
    out_dir = tmp_path / "snapshots"
    result = _run_cli_passthrough(
        "--areas",
        "all",
        "--no-preflight",
        "--name",
        "no-ff-smoke",
        "--base-url",
        "http://127.0.0.1:1",
        "--model",
        "mock-model",
        "--no-fail-fast",
        "--questions",
        "1",
        "--timeout",
        "5",
        "--out-dir",
        str(out_dir),
    )
    assert result.returncode == 0, f"stderr: {result.stderr}"
    # Stdlib area files exist with error rows (forge is gated by [forge] extra).
    snap = out_dir / "no-ff-smoke"
    for area in ("smoke", "ds4-eval", "code", "longctx", "agent"):
        data = json.loads((snap / f"{area}.json").read_text())
        assert data["n"] == 1
        assert data["pass"] == 0
        assert data["rows"][0]["error"]


def test_phase1b_cli_areas_code_exec_longctx_quick_and_forge_openai(mock_openai_server, tmp_path):
    """E2E CLI smoke for --areas code-exec, --areas longctx --longctx-tier quick, and --areas forge."""
    url, _captured, _set = mock_openai_server

    # 1. --areas code-exec runs isolated unit-test execution
    out_code = tmp_path / "code_exec.json"
    res_code = _run_cli_passthrough(
        "--areas",
        "code-exec",
        "--base-url",
        url,
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--json-out",
        str(out_code),
    )
    assert res_code.returncode == 0, res_code.stderr
    code_data = json.loads(out_code.read_text())
    assert code_data["n"] == 1
    assert code_data["rows"][0]["graded"]["correct"] == "unit-tests-pass"

    # 2. --areas longctx --longctx-tier quick selects 32k/64k tier subset
    out_lctx = tmp_path / "longctx.json"
    res_lctx = _run_cli_passthrough(
        "--areas",
        "longctx",
        "--longctx-tier",
        "quick",
        "--base-url",
        url,
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--json-out",
        str(out_lctx),
    )
    assert res_lctx.returncode == 0, res_lctx.stderr
    lctx_data = json.loads(out_lctx.read_text())
    assert lctx_data["rows"][0]["source"] == "longctx-32k"

    # 3. --areas forge --forge-transport openai runs without anthropic SDK
    out_forge = tmp_path / "forge.json"
    res_forge = _run_cli_passthrough(
        "--areas",
        "forge",
        "--forge-transport",
        "openai",
        "--base-url",
        url,
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--json-out",
        str(out_forge),
    )
    assert res_forge.returncode == 0, res_forge.stderr
    forge_data = json.loads(out_forge.read_text())
    assert forge_data["transport"] == "openai"
    assert forge_data["n_scenarios"] == 1
    assert len(forge_data["rows"]) == 1


def test_longctx_skipped_ctx_limit_cli_and_props_e2e(mock_openai_server, tmp_path):
    """P1-3 E2E: cases exceeding --max-ctx or /props n_ctx emit skipped_ctx_limit & exclude from pass_rate."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from fizbench.areas.longctx import load_longctx_cases

    cases_by_id = {c["id"]: c for c in load_longctx_cases(tier="quick")}
    expected_32k_multi = json.dumps(cases_by_id["needle-32k-multi"]["expected_facts"])
    expected_32k_d50 = json.dumps(cases_by_id["needle-32k-d50"]["expected_facts"])

    # 1. Single-area CLI with explicit --max-ctx 32768
    url, captured, set_response = mock_openai_server

    def answer_32k(body: dict) -> dict:
        prompt_text = body["messages"][-1]["content"]
        content = expected_32k_multi if "rotation_code=" in prompt_text else expected_32k_d50
        return {
            "id": "chatcmpl-lctx",
            "object": "chat.completion",
            "model": body.get("model") or "mock-model",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }

    set_response(answer_32k)
    out_cli = tmp_path / "longctx_cli_max_ctx.json"
    res = _run_cli_passthrough(
        "--areas",
        "longctx",
        "--longctx-tier",
        "quick",
        "--max-ctx",
        "32768",
        "--base-url",
        url,
        "--model",
        "mock-model",
        "--json-out",
        str(out_cli),
    )
    assert res.returncode == 0, res.stderr
    data = json.loads(out_cli.read_text())
    assert data["n"] == 2
    assert data["n_total"] == 4
    assert data["skipped_ctx_limit"] == 2
    assert data["pass"] == 2
    assert data["pass_rate"] == 100.0
    assert data["max_ctx"] == 32768
    assert data["max_ctx_source"] == "cli"
    posts = [c for c in captured if c["path"] == "/v1/chat/completions"]
    assert len(posts) == 2  # 64k cases were never sent to the server
    skipped_rows = [r for r in data["rows"] if r.get("status") == "skipped_ctx_limit"]
    assert len(skipped_rows) == 2
    assert all(r["max_ctx_source"] == "cli" and r["target_tokens"] == 65536 for r in skipped_rows)

    # 2. Sweep + /props n_ctx discovery (without --max-ctx)
    sweep_posts: list[dict] = []

    class PropsHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            return

        def _json(self, payload: dict, status: int = 200) -> None:
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/v1/models":
                self._json({"object": "list", "data": [{"id": "mock-model"}]})
                return
            if self.path == "/props":
                self._json({"n_ctx": 32768})
                return
            self._json({"error": "not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) if n else b"{}")
            sweep_posts.append(body)
            self._json(answer_32k(body))

    srv = HTTPServer(("127.0.0.1", 0), PropsHandler)
    thr = threading.Thread(target=srv.serve_forever, daemon=True)
    thr.start()
    try:
        props_url = f"http://127.0.0.1:{srv.server_port}"
        out_dir = tmp_path / "snapshots"
        res_sweep = _run_cli_passthrough(
            "--areas",
            "smoke,longctx",
            "--longctx-tier",
            "quick",
            "--name",
            "props-ctx-gate",
            "--base-url",
            props_url,
            "--model",
            "mock-model",
            "--out-dir",
            str(out_dir),
        )
        assert res_sweep.returncode == 0, res_sweep.stderr
        lctx_sweep = json.loads((out_dir / "props-ctx-gate" / "longctx.json").read_text())
        assert lctx_sweep["n"] == 2
        assert lctx_sweep["n_total"] == 4
        assert lctx_sweep["skipped_ctx_limit"] == 2
        assert lctx_sweep["pass"] == 2
        assert lctx_sweep["pass_rate"] == 100.0
        assert lctx_sweep["max_ctx"] == 32768
        assert lctx_sweep["max_ctx_source"] == "props.n_ctx"
        skipped_sweep = [r for r in lctx_sweep["rows"] if r.get("status") == "skipped_ctx_limit"]
        assert len(skipped_sweep) == 2
        assert all(r["max_ctx_source"] == "props.n_ctx" for r in skipped_sweep)
        # smoke (3 cases) + 2 longctx 32k cases = 5 POSTs total
        assert len(sweep_posts) == 5
    finally:
        srv.shutdown()
        thr.join(timeout=2)
        srv.server_close()


def _chat_bodies(captured):
    return [c["body"] for c in captured if c["path"] == "/v1/chat/completions"]


def test_default_think_off_run_uses_non_thinking_card_sampler(mock_openai_server, tmp_path):
    """Single-area run, mode left to the area default (code = think off)."""
    url, captured, _ = mock_openai_server
    result = _run_cli_passthrough(
        "--area", "code", "--base-url", url, "--model", "qwen4-35b-a3b",
        "--questions", "1", "--timeout", "10", "--json-out", str(tmp_path / "o.json"),
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    (body,) = _chat_bodies(captured)
    assert (body["temperature"], body["top_p"], body["presence_penalty"]) == (0.7, 0.8, 1.5)


def test_explicit_think_uses_thinking_card_sampler(mock_openai_server, tmp_path):
    url, captured, _ = mock_openai_server
    result = _run_cli_passthrough(
        "--area", "code", "--base-url", url, "--model", "qwen4-35b-a3b", "--think",
        "--questions", "1", "--timeout", "10", "--json-out", str(tmp_path / "o.json"),
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    (body,) = _chat_bodies(captured)
    assert (body["temperature"], body["top_p"], body["presence_penalty"]) == (1.0, 0.95, 0.0)


def test_sweep_samples_per_area_mode(mock_openai_server, tmp_path):
    """Sweep: ds4-eval defaults to think on, code to think off; each gets its own recipe."""
    url, captured, _ = mock_openai_server
    result = _run_cli_passthrough(
        "--areas", "ds4-eval,code", "--base-url", url, "--model", "qwen4-35b-a3b",
        "--questions", "1", "--timeout", "10", "--name", "t", "--out-dir", str(tmp_path),
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    temps = [b["temperature"] for b in _chat_bodies(captured)]
    assert temps == [1.0, 0.7]
