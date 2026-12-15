"""Tests for the forge area's plain-text tool-call synthesis.

Background — the 2026-05-30 gemma full bench scored forge 0/30 cases
with ``error_type = "ValidationError"`` on every row. The root cause
was twofold:

1. The recording client was calling ``TextResponse(text=...)`` but the
   forge ``TextResponse`` field is named ``content`` — every call
   raised a pydantic ``ValidationError`` which became the per-row
   ``error_type``.
2. Even with #1 fixed, gemma emits ``call:<verb>{args}`` as plain text
   in the response (not as Anthropic ``tool_use`` content blocks). The
   old client surfaced text-only responses, so forge never saw a
   single tool call and would have nudged forever.

The fix synthesizes ``ToolCall`` entries from the plain-text
emissions client-side. These tests cover the parsing/synthesis helper
in isolation — no live server, no anthropic SDK round-trip.
"""

from __future__ import annotations

from fizbench.areas.forge import (
    _aggregate_forge_telemetry,
    _coerce_relaxed_json,
    _parse_plain_text_tool_calls,
    _strip_plain_text_tool_calls,
)


def test_aggregate_forge_telemetry_preserves_measured_zero():
    result = _aggregate_forge_telemetry(
        [{"prompt_tokens": None, "completion_tokens": 0}, {"prompt_tokens": 0}]
    )
    assert result["prompt_tokens"] == 0
    assert result["completion_tokens"] == 0


def test_aggregate_forge_telemetry_preserves_absent_totals():
    result = _aggregate_forge_telemetry(
        [{"prompt_tokens": None}, {"prompt_tokens": None, "completion_tokens": None}]
    )
    assert result["prompt_tokens"] is None
    assert result["completion_tokens"] is None


# ───────────────────────── _parse_plain_text_tool_calls ─────────────────────────


def test_no_call_pattern_returns_empty():
    """Plain prose with no ``call:<verb>{`` token → no synthesized calls."""
    assert _parse_plain_text_tool_calls("Hello, world.") == []
    assert _parse_plain_text_tool_calls("") == []


def test_single_call_relaxed_json():
    """Single ``call:foo{bar: "baz"}`` → one call, name=foo, input={bar:"baz"}."""
    calls = _parse_plain_text_tool_calls('call:foo{bar: "baz"}')
    assert len(calls) == 1
    assert calls[0] == {"name": "foo", "input": {"bar": "baz"}}


def test_back_to_back_calls_preserve_order():
    """The real 2026-05-30 gemma shape: two concatenated calls + trailing prose."""
    text = (
        'call:get_country_info{country: "France"}'
        'call:summarize{text: "The capital of France is Paris."}'
        " trailing prose that should be ignored"
    )
    calls = _parse_plain_text_tool_calls(text)
    assert len(calls) == 2
    assert calls[0] == {
        "name": "get_country_info",
        "input": {"country": "France"},
    }
    assert calls[1] == {
        "name": "summarize",
        "input": {"text": "The capital of France is Paris."},
    }


def test_snake_case_and_hyphenated_verbs():
    """Snake_case (``get_country_info``) and kebab-case (``read-file``) names both parse."""
    text = 'call:get_country_info{country: "France"}call:read-file{path: "foo.py"}'
    calls = _parse_plain_text_tool_calls(text)
    assert [c["name"] for c in calls] == ["get_country_info", "read-file"]


def test_namespaced_verb():
    """``call:namespace:verb{...}`` (codex-mini / DDX shape) parses verb-with-ns intact."""
    calls = _parse_plain_text_tool_calls('call:shell:run{cmd: "ls"}')
    assert len(calls) == 1
    assert calls[0]["name"] == "shell:run"
    assert calls[0]["input"] == {"cmd": "ls"}


def test_strict_json_args_also_accepted():
    """If the model happens to emit valid strict JSON, that's still fine."""
    calls = _parse_plain_text_tool_calls('call:foo{"bar": "baz", "n": 7}')
    assert len(calls) == 1
    assert calls[0]["input"] == {"bar": "baz", "n": 7}


def test_malformed_args_skipped_no_crash():
    """An unparseable args block is dropped; surrounding calls survive."""
    text = (
        'call:good{x: "ok"}'
        # Intentionally broken — bare value `??!` is neither a quoted
        # string nor a valid identifier-keyed value.
        "call:bad{!!malformed!!}"
        'call:also_good{y: "ok"}'
    )
    calls = _parse_plain_text_tool_calls(text)
    # The bad invocation is dropped; the two good ones flank it.
    names = [c["name"] for c in calls]
    assert "good" in names
    assert "also_good" in names
    assert "bad" not in names


def test_unbalanced_braces_terminates_scan():
    """Unbalanced ``{`` stops scanning — we don't synthesize a tool from a half-call."""
    # Opens but never closes — parser bails.
    calls = _parse_plain_text_tool_calls('call:foo{country: "France"')
    assert calls == []


def test_nested_braces_handled():
    """Nested ``{}`` inside the args (e.g. an object value) doesn't confuse the matcher."""
    text = 'call:update_plan{plan: {step: "one", done: true}}'
    calls = _parse_plain_text_tool_calls(text)
    assert len(calls) == 1
    assert calls[0]["name"] == "update_plan"
    assert calls[0]["input"] == {"plan": {"step": "one", "done": True}}


def test_string_with_brace_inside_does_not_break_matching():
    """A ``}`` inside a quoted string doesn't close the args block prematurely."""
    text = 'call:say{text: "look: } a brace"}'
    calls = _parse_plain_text_tool_calls(text)
    assert len(calls) == 1
    assert calls[0]["input"] == {"text": "look: } a brace"}


# ─────────────────────── _coerce_relaxed_json edge cases ────────────────────────


def test_relaxed_json_strict_path():
    """Strict JSON parses through the first branch without rewriting."""
    assert _coerce_relaxed_json('{"a": 1}') == {"a": 1}


def test_relaxed_json_bare_keys_rewritten():
    """Unquoted keys get quoted before re-parsing."""
    assert _coerce_relaxed_json('{a: 1, b: "two"}') == {"a": 1, "b": "two"}


def test_relaxed_json_nested():
    """Bare-key rewriting recurses into nested objects."""
    assert _coerce_relaxed_json(
        '{outer: {inner: "v"}}',
    ) == {"outer": {"inner": "v"}}


# ──────────────────────── _strip_plain_text_tool_calls ─────────────────────────


def test_strip_removes_call_spans():
    """The stripper removes ``call:<verb>{...}`` spans from reasoning text."""
    text = 'Trying:\ncall:foo{a: "b"}\ncall:bar{c: "d"}\nDone.'
    assert _strip_plain_text_tool_calls(text) == "Trying:\n\n\nDone."


def test_strip_preserves_text_when_no_calls():
    """No-op on plain prose."""
    assert _strip_plain_text_tool_calls("just prose") == "just prose"


def test_strip_handles_empty_input():
    """Empty/None safe."""
    assert _strip_plain_text_tool_calls("") == ""


def test_underscore_prefix_call_verb():
    """Regression for 2026-05-31 gemma smoke test against lucebox-hub@8039911:
    the server now sometimes emits a leading underscore — `_call:foo{...}` —
    as a SentencePiece tokenizer artifact post-channel-routing. Without
    handling the `_` prefix, the parser misses every such invocation.
    """
    text = '_call:get_country_info{country: "France"}\n\nresponse.'
    calls = _parse_plain_text_tool_calls(text)
    assert len(calls) == 1
    assert calls[0]["name"] == "get_country_info"
    assert calls[0]["input"] == {"country": "France"}


def test_underscore_prefix_among_back_to_back_calls():
    """Multiple invocations, some preceded by `_`, all should match."""
    text = "_call:foo{x:1}call:bar{y:2}_call:baz{z:3}"
    calls = _parse_plain_text_tool_calls(text)
    names = [c["name"] for c in calls]
    assert names == ["foo", "bar", "baz"]


def test_forge_openai_transport_multi_turn_mock_server(
    mock_openai_server, stdlib_forge_openai_only
):
    """Stdlib OpenAI tool-calling transport drives multi-turn tool loops without anthropic SDK."""
    import json

    from fizbench.areas.forge import run_forge_area

    url, captured, set_response = mock_openai_server

    def scripted_tool_server(body: dict) -> dict:
        msgs = body.get("messages") or []
        tool_names = [t["function"]["name"] for t in (body.get("tools") or [])]

        # basic_2step scenario: list_services -> get_service_detail -> final text
        if "list_services" in tool_names:
            tool_msgs = [m for m in msgs if m.get("role") == "tool"]
            if not tool_msgs:
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {"name": "list_services", "arguments": "{}"},
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 50,
                        "completion_tokens": 10,
                        "prompt_tokens_details": {"cached_tokens": 20},
                        "completion_tokens_details": {"reasoning_tokens": 4},
                    },
                }
            if len(tool_msgs) == 1:
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_2",
                                        "type": "function",
                                        "function": {
                                            "name": "get_service_detail",
                                            "arguments": json.dumps({"service": "billing-api"}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 70, "completion_tokens": 12},
                }
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "billing-api runs on port 8443 and is owned by team-ledger.",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 90, "completion_tokens": 15},
            }

        # error_recovery scenario: wrong region -> error -> retry eu-west-1 -> answer 42
        if "query_metrics" in tool_names:
            tool_msgs = [m for m in msgs if m.get("role") == "tool"]
            if not tool_msgs:
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                # Also exercise plain-text call:<verb>{...} synthesis!
                                "content": 'call:query_metrics{region: "us-east-9"}',
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 8},
                }
            if len(tool_msgs) == 1:
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_retry",
                                        "type": "function",
                                        "function": {
                                            "name": "query_metrics",
                                            "arguments": '{"region": "eu-west-1"}',
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 10},
                }
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Recovered eu-west-1 p99_ms is 42.",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 60, "completion_tokens": 12},
            }

        return {
            "choices": [
                {"message": {"role": "assistant", "content": "done"}, "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2},
        }

    set_response(scripted_tool_server)

    rows, summary = run_forge_area(
        url=url,
        model="mock-model",
        max_tokens=512,
        timeout_s=10,
        auth_header="",
        names=["basic_2step", "error_recovery"],
        transport="openai",
    )
    assert summary["transport"] == "openai"
    assert summary["n_scenarios"] == 2
    assert summary["n_pass"] == 2
    assert summary["pass_rate"] == 100.0
    assert rows[0]["case_id"] == "basic_2step"
    assert rows[0]["pass"] is True
    assert len(rows[0]["iterations"]) == 3
    assert rows[0]["cached_read_tokens"] == 20
    assert rows[0]["reasoning_tokens"] == 4
    assert rows[1]["case_id"] == "error_recovery"
    assert rows[1]["pass"] is True
    assert len(rows[1]["iterations"]) == 3
    posts = [c for c in captured if c["path"] == "/v1/chat/completions"]
    assert len(posts) == 6
    assert posts[0]["body"]["tool_choice"] == "auto"


def test_forge_plain_text_tool_call_ids_are_monotonic_across_turns(
    mock_openai_server, stdlib_forge_openai_only
):
    """P2-2: Synthesized syn_call_N ids increment monotonically across turns of a scenario."""
    import itertools

    from fizbench.areas.forge import _parse_openai_tool_calls, run_forge_area

    counter = itertools.count(1)
    c1, native1 = _parse_openai_tool_calls({}, "call:a{x: 1}call:b{y: 2}", syn_counter=counter)
    c2, native2 = _parse_openai_tool_calls({}, "call:c{z: 3}", syn_counter=counter)
    assert native1 is False and native2 is False
    assert [c["id"] for c in c1] == ["syn_call_1", "syn_call_2"]
    assert [c["id"] for c in c2] == ["syn_call_3"]

    url, captured, set_response = mock_openai_server

    def plain_text_multiturn(body: dict) -> dict:
        msgs = body.get("messages") or []
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]
        if not tool_msgs:
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "call:list_services{}",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
        if len(tool_msgs) == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": 'call:get_service_detail{service: "billing-api"}',
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            }
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "billing-api is on port 8443 owned by team-ledger.",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 30, "completion_tokens": 10},
        }

    set_response(plain_text_multiturn)
    rows, _summary = run_forge_area(
        url=url,
        model="mock-model",
        max_tokens=512,
        timeout_s=10,
        auth_header="",
        names=["basic_2step"],
        transport="openai",
    )
    assert rows[0]["pass"] is True
    posts = [c for c in captured if c["path"] == "/v1/chat/completions"]
    last_msgs = posts[-1]["body"]["messages"]
    tool_calls_seen = [m["tool_calls"][0]["id"] for m in last_msgs if m.get("tool_calls")]
    tool_results_seen = [m["tool_call_id"] for m in last_msgs if m.get("role") == "tool"]
    assert tool_calls_seen == ["syn_call_1", "syn_call_2"]
    assert tool_results_seen == ["syn_call_1", "syn_call_2"]


def test_forge_anthropic_recorder_captures_cache_and_reasoning_tokens(monkeypatch):
    """P1-4: Anthropic forge recorder + row serializer capture cache/reasoning tokens (including 0)."""
    import sys
    import types
    from dataclasses import dataclass

    from fizbench.areas.forge import run_forge_area

    @dataclass
    class FakeToolCall:
        tool: str
        args: dict
        reasoning: str | None = None
        call_id: str | None = None
        thinking_blocks: list | None = None

    @dataclass
    class FakeTextResponse:
        content: str
        thinking_blocks: list | None = None

    class FakeAPIError(Exception):
        def __init__(self, status_code: int = 500, msg: str = "err") -> None:
            super().__init__(msg)
            self.status_code = status_code

    class FakeBackendError(Exception):
        def __init__(self, status_code: int, msg: str) -> None:
            super().__init__(msg)
            self.status_code = status_code

    class FakeModelDumpResponse:
        def __init__(self, usage_dict: dict, content_blocks: list, stop_reason: str = "end_turn"):
            self._usage_dict = usage_dict
            self.usage = types.SimpleNamespace(**usage_dict)
            self.content = content_blocks
            self.stop_reason = stop_reason

        def model_dump(self) -> dict:
            return {"usage": dict(self._usage_dict)}

    class FakeAttrOnlyResponse:
        def __init__(self, usage_obj, content_blocks: list, stop_reason: str = "end_turn"):
            self.usage = usage_obj
            self.content = content_blocks
            self.stop_reason = stop_reason

    scripted_batches = {
        "sc_rich": [
            FakeModelDumpResponse(
                {
                    "input_tokens": 40,
                    "output_tokens": 12,
                    "cache_read_input_tokens": 15,
                    "output_tokens_details": {"reasoning_tokens": 0},
                },
                [types.SimpleNamespace(type="tool_use", name="ping", input={"x": 1})],
                stop_reason="tool_use",
            ),
            FakeModelDumpResponse(
                {
                    "input_tokens": 55,
                    "output_tokens": 10,
                    "cache_read_input_tokens": 0,
                    "output_tokens_details": {"reasoning_tokens": 7},
                },
                [types.SimpleNamespace(type="text", text="done")],
                stop_reason="end_turn",
            ),
        ],
        "sc_zero": [
            FakeAttrOnlyResponse(
                types.SimpleNamespace(
                    input_tokens=20,
                    output_tokens=5,
                    cache_read_input_tokens=0,
                    reasoning_tokens=0,
                ),
                [types.SimpleNamespace(type="text", text="zero ok")],
            )
        ],
        "sc_absent": [
            FakeAttrOnlyResponse(
                {"input_tokens": 10, "output_tokens": 3},
                [types.SimpleNamespace(type="text", text="absent ok")],
            )
        ],
    }

    class FakeMessagesAPI:
        def __init__(self, queue: list):
            self._queue = queue

        async def create(self, **kwargs):
            return self._queue.pop(0)

    class FakeAnthropicClient:
        def __init__(self, api_key: str, base_url: str, model: str, max_tokens: int, timeout: int):
            self._queue: list = []
            self._client = types.SimpleNamespace(
                messages=types.SimpleNamespace(create=self._create)
            )

        async def _create(self, **kwargs):
            return self._queue.pop(0)

        def _build_kwargs(self, messages, tools, passthrough, inbound_anthropic_body):
            return {"messages": messages}

    @dataclass
    class FakeScenario:
        name: str
        tags: list

    @dataclass
    class FakeRunResult:
        error_type: str | None = None

    class FakeEvalConfig:
        pass

    async def fake_run_scenario(client, sc, cfg):
        client._queue = list(scripted_batches[sc.name])
        while client._queue:
            await client.send([{"role": "user", "content": sc.name}])
        return FakeRunResult(error_type=None)

    fake_anthropic = types.ModuleType("anthropic")
    fake_anthropic.APIError = FakeAPIError  # type: ignore[attr-defined]
    fake_forge_clients = types.ModuleType("forge_eval._forge.clients.anthropic")
    fake_forge_clients.AnthropicClient = FakeAnthropicClient  # type: ignore[attr-defined]
    fake_forge_workflow = types.ModuleType("forge_eval._forge.core.workflow")
    fake_forge_workflow.TextResponse = FakeTextResponse  # type: ignore[attr-defined]
    fake_forge_workflow.ToolCall = FakeToolCall  # type: ignore[attr-defined]
    fake_forge_errors = types.ModuleType("forge_eval._forge.errors")
    fake_forge_errors.BackendError = FakeBackendError  # type: ignore[attr-defined]
    fake_eval_runner = types.ModuleType("forge_eval.eval_runner")
    fake_eval_runner.ALL_SCENARIOS = [  # type: ignore[attr-defined]
        FakeScenario("sc_rich", ["t"]),
        FakeScenario("sc_zero", ["t"]),
        FakeScenario("sc_absent", ["t"]),
    ]
    fake_eval_runner.EvalConfig = FakeEvalConfig  # type: ignore[attr-defined]
    fake_eval_runner.RunResult = FakeRunResult  # type: ignore[attr-defined]
    fake_eval_runner.run_scenario = fake_run_scenario  # type: ignore[attr-defined]

    for mod_name, mod_obj in (
        ("anthropic", fake_anthropic),
        ("forge_eval", types.ModuleType("forge_eval")),
        ("forge_eval._forge", types.ModuleType("forge_eval._forge")),
        ("forge_eval._forge.clients", types.ModuleType("forge_eval._forge.clients")),
        ("forge_eval._forge.clients.anthropic", fake_forge_clients),
        ("forge_eval._forge.core", types.ModuleType("forge_eval._forge.core")),
        ("forge_eval._forge.core.workflow", fake_forge_workflow),
        ("forge_eval._forge.errors", fake_forge_errors),
        ("forge_eval.eval_runner", fake_eval_runner),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod_obj)

    rows, summary = run_forge_area(
        url="https://api.anthropic.com",
        model="claude-sonnet-4-6",
        max_tokens=512,
        timeout_s=10,
        auth_header="",
        transport="anthropic",
    )
    assert summary["n_scenarios"] == 3
    assert summary["n_pass"] == 3

    by_id = {r["case_id"]: r for r in rows}
    rich = by_id["sc_rich"]
    assert rich["iterations"][0]["cached_read_tokens"] == 15
    assert rich["iterations"][0]["reasoning_tokens"] == 0
    assert rich["iterations"][1]["cached_read_tokens"] == 0
    assert rich["iterations"][1]["reasoning_tokens"] == 7
    assert rich["cached_read_tokens"] == 15
    assert rich["reasoning_tokens"] == 7

    zero = by_id["sc_zero"]
    assert zero["iterations"][0]["cached_read_tokens"] == 0
    assert zero["iterations"][0]["reasoning_tokens"] == 0
    assert zero["cached_read_tokens"] == 0
    assert zero["reasoning_tokens"] == 0

    absent = by_id["sc_absent"]
    assert absent["iterations"][0]["cached_read_tokens"] is None
    assert absent["iterations"][0]["reasoning_tokens"] is None
    assert absent["cached_read_tokens"] is None
    assert absent["reasoning_tokens"] is None
