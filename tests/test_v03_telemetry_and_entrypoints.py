"""v0.3 modernization tests: streaming, cache/reasoning telemetry, thinking-style, and CLI entrypoints."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import warnings
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 has no stdlib tomllib
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        tomllib = None

import fizbench
from fizbench import report
from fizbench.normalize import normalize_result

# --- Minimal stdlib TOML fallback ---------------------------------------------
# Used only when neither tomllib (3.11+) nor tomli is available, i.e. plain
# Python 3.10. It covers the subset this repo's pyproject.toml uses: table
# headers, dotted keys, comments, basic/literal strings, booleans, integers,
# floats, arrays, inline tables, and multi-line array/table literals. It is
# not a full TOML implementation: no datetimes, no array-of-tables ([[...]]),
# and no escape decoding inside triple-quoted strings.

_TOML_SIMPLE_ESCAPES = {
    "\\": "\\",
    '"': '"',
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


def _decode_toml_basic_string(body: str) -> str:
    """Decode escapes in a TOML basic (double-quoted) string body."""
    out: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        nxt = body[i + 1 : i + 2]
        if nxt in _TOML_SIMPLE_ESCAPES:
            out.append(_TOML_SIMPLE_ESCAPES[nxt])
            i += 2
        elif nxt == "u":
            out.append(chr(int(body[i + 2 : i + 6], 16)))
            i += 6
        elif nxt == "U":
            out.append(chr(int(body[i + 2 : i + 10], 16)))
            i += 10
        else:
            raise ValueError(f"unsupported TOML escape \\{nxt}")
    return "".join(out)


def _parse_toml_scalar(token: str):
    """Parse one TOML scalar: string, boolean, integer, or float."""
    token = token.strip()
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        quote = token[0]
        if token.startswith(quote * 3) and token.endswith(quote * 3):
            return token[3:-3]
        body = token[1:-1]
        if quote == '"':
            return _decode_toml_basic_string(body)
        return body
    if token == "true":
        return True
    if token == "false":
        return False
    normalized = token.replace("_", "")
    try:
        return int(normalized)
    except ValueError:
        pass
    try:
        return float(normalized)
    except ValueError:
        pass
    raise ValueError(f"unsupported TOML value: {token!r}")


def _split_toml_top_level(text: str) -> list[str]:
    """Split comma-separated items, respecting nested brackets and strings."""
    parts: list[str] = []
    buf = ""
    depth = 0
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote is not None:
            buf += ch
            if ch == "\\" and quote == '"' and i + 1 < len(text):
                buf += text[i + 1]
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            buf += ch
            i += 1
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == "," and depth == 0:
            part = buf.strip()
            if part:
                parts.append(part)
            buf = ""
            i += 1
            continue
        buf += ch
        i += 1
    tail = buf.strip()
    if tail:
        parts.append(tail)
    return parts


def _split_toml_key_value(stmt: str) -> tuple[str, str]:
    """Split ``key = value`` at the first top-level '=' outside strings."""
    depth = 0
    quote: str | None = None
    i = 0
    while i < len(stmt):
        ch = stmt[i]
        if quote is not None:
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            i += 1
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == "=" and depth == 0:
            return stmt[:i].strip(), stmt[i + 1 :].strip()
        i += 1
    raise ValueError(f"not a TOML key/value statement: {stmt!r}")


def _split_toml_dotted_keys(key_text: str) -> list[str]:
    """Split a dotted key path into segments, unquoting quoted segments."""
    segments: list[str] = []
    buf = ""
    quote: str | None = None
    i = 0
    while i < len(key_text):
        ch = key_text[i]
        if quote is not None:
            buf += ch
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            buf += ch
            i += 1
            continue
        if ch == ".":
            segments.append(buf.strip())
            buf = ""
            i += 1
            continue
        buf += ch
        i += 1
    segments.append(buf.strip())
    cleaned: list[str] = []
    for seg in segments:
        if len(seg) >= 2 and seg[0] == seg[-1] and seg[0] in "\"'":
            cleaned.append(seg[1:-1])
        else:
            cleaned.append(seg)
    return cleaned


def _iter_toml_statements(text: str):
    """Yield logical statements: comments stripped, continuations joined."""
    buf = ""
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'":
            quote = ch
            triple = text.startswith(quote * 3, i)
            delim = quote * 3 if triple else quote
            buf += delim
            i += len(delim)
            while i < n:
                if quote == '"' and not triple and text[i] == "\\" and i + 1 < n:
                    buf += text[i : i + 2]
                    i += 2
                    continue
                if text.startswith(delim, i):
                    buf += delim
                    i += len(delim)
                    break
                buf += text[i]
                i += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        if ch == "\n":
            if depth <= 0:
                statement = buf.strip()
                if statement:
                    yield statement
                buf = ""
            else:
                buf += " "
            i += 1
            continue
        buf += ch
        i += 1
    tail = buf.strip()
    if tail:
        yield tail


def _assign_toml_path(table: dict, key_path: list[str], value) -> None:
    node = table
    for seg in key_path[:-1]:
        nxt = node.get(seg)
        if not isinstance(nxt, dict):
            nxt = {}
            node[seg] = nxt
        node = nxt
    node[key_path[-1]] = value


def _parse_toml_value(expr: str):
    expr = expr.strip()
    if expr.startswith("[") and expr.endswith("]"):
        return [_parse_toml_value(part) for part in _split_toml_top_level(expr[1:-1])]
    if expr.startswith("{") and expr.endswith("}"):
        table: dict = {}
        for part in _split_toml_top_level(expr[1:-1]):
            key_text, raw_value = _split_toml_key_value(part)
            _assign_toml_path(
                table, _split_toml_dotted_keys(key_text), _parse_toml_value(raw_value)
            )
        return table
    return _parse_toml_scalar(expr)


def _loads_pyproject_minimal(text: str) -> dict:
    """Parse this repo's pyproject.toml with stdlib only (tomllib fallback)."""
    doc: dict = {}
    current = doc
    for stmt in _iter_toml_statements(text):
        if stmt.startswith("["):
            if stmt.startswith("[["):
                raise ValueError("fallback TOML parser does not support array-of-tables")
            if not stmt.endswith("]"):
                raise ValueError(f"malformed TOML table header: {stmt!r}")
            node = doc
            for seg in _split_toml_dotted_keys(stmt[1:-1]):
                nxt = node.get(seg)
                if not isinstance(nxt, dict):
                    nxt = {}
                    node[seg] = nxt
                node = nxt
            current = node
            continue
        key_text, raw_value = _split_toml_key_value(stmt)
        _assign_toml_path(current, _split_toml_dotted_keys(key_text), _parse_toml_value(raw_value))
    return doc


def _load_pyproject() -> dict:
    """Return the parsed pyproject.toml document.

    Prefers tomllib/tomli; on Python 3.10 without either, falls back to the
    minimal stdlib reader above so these assertions run everywhere.
    """
    text = Path("pyproject.toml").read_text()
    if tomllib is not None:
        return tomllib.loads(text)
    return _loads_pyproject_minimal(text)


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "fizbench.cli", *args],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_pyproject_metadata_stdlib_core_and_scripts():
    pyproject = _load_pyproject()
    proj = pyproject["project"]
    assert proj["name"] == "fizbench"
    assert proj["version"] == "0.3.0"
    assert proj["dependencies"] == []
    assert fizbench.__version__ == "0.3.0"

    scripts = proj["scripts"]
    for name in (
        "fizbench",
        "fizbench-probe",
        "fizbench-report",
        "fizbench-regrade",
        "lucebench",
        "luce-bench",
        "lucebench-probe",
        "luce-bench-probe",
        "lucebench-report",
        "luce-bench-report",
    ):
        assert name in scripts


def test_lucebench_shim_warns_and_forwards():
    sys.modules.pop("lucebench", None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        mod = importlib.import_module("lucebench")
    assert any(issubclass(w.category, DeprecationWarning) for w in caught)
    assert mod.__version__ == fizbench.__version__
    from lucebench.runner import extract_token_details  # type: ignore[import-not-found]

    cached, reason = extract_token_details(
        {
            "prompt_tokens_details": {"cached_tokens": 12},
            "completion_tokens_details": {"reasoning_tokens": 34},
        }
    )
    assert cached == 12
    assert reason == 34


def test_cli_entrypoints_execute():
    bin_dir = Path(sys.executable).parent
    for script, flag in (
        ("fizbench", "--version"),
        ("fizbench-report", "--version"),
        ("fizbench-probe", "--help"),
        ("lucebench", "--version"),
        ("luce-bench", "--version"),
        ("luce-bench-report", "--version"),
        ("luce-bench-probe", "--help"),
    ):
        exe = bin_dir / script
        assert exe.is_file(), f"missing console script {exe}"
        proc = subprocess.run([str(exe), flag], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, f"{script} failed: {proc.stderr}"


def test_cli_non_streaming_default_and_stream_flag_capture_tokens(mock_openai_server, tmp_path):
    url, captured, set_response = mock_openai_server

    def rich_response(body: dict) -> dict:
        return {
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "model": body.get("model") or "mock-model",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "42\nAnswer: 42",
                        "reasoning_content": "step by step",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 25,
                "prompt_tokens_details": {"cached_tokens": 64},
                "completion_tokens_details": {"reasoning_tokens": 12},
            },
        }

    set_response(rich_response)

    # 1. Default invocation: non-streaming
    out_default = tmp_path / "default.json"
    res_default = _run_cli(
        "--area",
        "smoke",
        "--base-url",
        url,
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--json-out",
        str(out_default),
    )
    assert res_default.returncode == 0, res_default.stderr
    assert "[fizbench] v0.3.0" in res_default.stdout
    data_default = json.loads(out_default.read_text())
    assert data_default["stream"] is False
    assert data_default["cached_read_tokens_total"] == 64
    assert data_default["reasoning_tokens_total"] == 12
    assert data_default["rows"][0]["streaming"] is False
    assert data_default["rows"][0]["ttft_seconds"] is None
    assert data_default["rows"][0]["cached_read_tokens"] == 64
    assert data_default["rows"][0]["reasoning_tokens"] == 12

    posts_default = [c for c in captured if c["path"] == "/v1/chat/completions"]
    assert posts_default[-1]["body"]["stream"] is False

    # 2. --stream invocation: SSE TTFT + prefill/decode split + tokens
    out_stream = tmp_path / "stream.json"
    res_stream = _run_cli(
        "--area",
        "smoke",
        "--base-url",
        url,
        "--model",
        "mock-model",
        "--questions",
        "1",
        "--stream",
        "--thinking-style",
        "openai",
        "--think",
        "--reasoning-effort",
        "medium",
        "--json-out",
        str(out_stream),
    )
    assert res_stream.returncode == 0, res_stream.stderr
    data_stream = json.loads(out_stream.read_text())
    assert data_stream["stream"] is True
    assert data_stream["thinking_style"] == "openai"
    assert isinstance(data_stream["ttft_median"], float)
    assert data_stream["cached_read_tokens_total"] == 64
    assert data_stream["reasoning_tokens_total"] == 12
    row_stream = data_stream["rows"][0]
    assert row_stream["streaming"] is True
    assert isinstance(row_stream["ttft_seconds"], float)
    assert isinstance(row_stream["prefill_ms"], float)
    assert isinstance(row_stream["decode_ms"], float)
    assert row_stream["timing_source"] == "stream_ttft"

    posts_stream = [c for c in captured if c["path"] == "/v1/chat/completions"]
    req_body = posts_stream[-1]["body"]
    assert req_body["stream"] is True
    assert req_body["reasoning_effort"] == "medium"
    assert "chat_template_kwargs" not in req_body
    assert "thinking" not in req_body


def test_report_and_normalize_surface_cached_and_reasoning_tokens(tmp_path):
    payload = {
        "fizbench_version": "0.3.0",
        "area": "smoke",
        "rows": [
            {
                "case_id": "c1",
                "content": "ok",
                "graded": {"pass": True},
                "wall_seconds": 0.4,
                "ttft_seconds": 0.05,
                "prompt_tokens": 100,
                "completion_tokens": 30,
                "cached_read_tokens": 75,
                "reasoning_tokens": 10,
            }
        ],
    }
    canon = normalize_result(payload)
    assert canon.fizbench_version == "0.3.0"
    assert canon.rows[0].cached_read_tokens == 75
    assert canon.rows[0].reasoning_tokens == 10

    stats = report._row_stats(canon)
    assert stats["cached_read_tokens_total"] == 75
    assert stats["reasoning_tokens_total"] == 10
    assert stats["ttft_median"] == 0.05

    md = report.fmt_summary_md("demo", {"smoke": stats})
    assert "50ms" in md
    assert "| 75 | 10 |" in md
