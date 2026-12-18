# -*- coding: utf-8 -*-
"""Document-contract tests for AgentTraceSDK semantic decorators."""

from __future__ import annotations

import asyncio
import json
from io import StringIO
from types import SimpleNamespace

import pytest
from agentscope.message import Msg

from swe.agents.agent_trace_output import ToolTraceOutcome
from swe.agents.react_agent import SWEAgent
from swe.agents.tool_guard_mixin import ToolGuardMixin
from swe.observability import (
    Observability,
    ObservabilityContext,
    Scope,
    bind_context,
)
from swe.observability.emitter import JsonlEmitter
from swe.tracing.agent_trace_sdk import chat_traced as swe_chat_traced
from trace_sdk import OperationName, SpanKind, chat_traced
from trace_sdk._records import reset, spans


class _StaticSpan:
    def __init__(self, *, is_recording: bool) -> None:
        self.is_recording = is_recording
        self.attributes = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def set_attribute(self, key, value) -> None:
        self.attributes[key] = value


class _StaticTracer:
    def __init__(self, span) -> None:
        self.span = span
        self.calls = []

    def start_as_current_span(self, name, **kwargs):
        self.calls.append((name, kwargs))
        return self.span


def _raising_factory(*_args, **_kwargs):
    raise RuntimeError("factory failed")


def _record_and_return(calls: list, value, label=None):
    calls.append(value if label is None else label)
    return value


class _ToolTraceAgent(ToolGuardMixin):
    async def _run_tool_call_with_hard_timeout_impl(
        self,
        _tool_call,
        _tool_name,
        _tool_input,
    ):
        return None

    def _extract_current_tool_response(
        self,
        _tool_use_id,
        *,
        include_structured_failure=False,
    ):
        assert include_structured_failure is True
        return {"message": "safe result"}

    def _resolve_mcp_server(self, _tool_name):
        return None


@chat_traced(output_arguments_factory=lambda result: {"answer": result})
async def _traced_sample() -> str:
    return "done"


@chat_traced(output_arguments_factory=lambda result: {"answer": result})
async def _traced_failure() -> str:
    raise RuntimeError("boom")


@pytest.mark.asyncio
async def test_fake_sdk_records_output_factory_value():
    reset()

    await _traced_sample()

    assert json.loads(spans[0]["attributes"]["cmb.output.arguments"]) == {
        "answer": "done",
    }


@pytest.mark.asyncio
async def test_fake_sdk_does_not_record_output_for_failed_call():
    reset()

    with pytest.raises(RuntimeError, match="boom"):
        await _traced_failure()

    assert "cmb.output.arguments" not in spans[0]["attributes"]


def test_reasoning_uses_chat_traced_with_structured_output_capture() -> None:
    config = SWEAgent._run_reasoning_with_internal_context._trace_sdk_config
    agent = SimpleNamespace(
        _resolved_model_slot={"provider_id": "provider-1", "model": "model-1"},
    )

    assert config["request_model_factory"](agent, None) == "model-1"
    assert config["provider_name_factory"](agent, None) == "provider-1"
    assert config["input_arguments_factory"](agent, None) == {}
    output = config["output_arguments_factory"](
        Msg(name="Friday", role="assistant", content="model output"),
    )
    assert output["text"] == "model output"


def test_chat_input_factory_returns_captured_model_input() -> None:
    from swe.tracing.agent_trace_capture import (
        chat_input_capture_holder,
        record_chat_input,
    )

    config = SWEAgent._run_reasoning_with_internal_context._trace_sdk_config
    agent = SimpleNamespace()
    payload = {
        "schema_version": 2,
        "messages": [{"role": "user", "content": "latest question"}],
    }

    with chat_input_capture_holder():
        assert config["input_arguments_factory"](agent, None) == {}
        record_chat_input(payload)
        assert config["input_arguments_factory"](agent, None) == payload
    assert config["input_arguments_factory"](agent, None) == {}


def test_only_main_reasoning_uses_chat_traced() -> None:
    assert not hasattr(SWEAgent._summarizing, "_trace_sdk_config")


@pytest.mark.asyncio
async def test_project_chat_traced_keeps_model_wrapper_latest_message() -> (
    None
):
    from swe.tracing.agent_trace_capture import chat_capture_scope
    from swe.tracing.agent_trace_model_wrapper import AgentTraceModelWrapper

    reset()

    async def model(messages, **kwargs):
        return Msg(name="assistant", content="done", role="assistant")

    @swe_chat_traced(
        output_arguments_factory=lambda result: {"answer": "done"},
    )
    async def reasoning():
        with chat_capture_scope():
            return await AgentTraceModelWrapper(model)(
                [
                    {"role": "system", "content": "system prompt"},
                    {"role": "user", "content": "latest question"},
                ],
                tools=[{"name": "lookup"}],
                tool_choice="auto",
            )

    await reasoning()

    captured = json.loads(spans[0]["attributes"]["cmb.input.arguments"])
    assert captured["messages"] == [
        {"role": "user", "content": "latest question"},
    ]
    assert captured["tools"] == [{"name": "lookup"}]
    assert captured["tool_choice"] == "auto"


@pytest.mark.asyncio
async def test_project_chat_traced_normal_path_records_attributes_and_payloads() -> (
    None
):
    reset()
    input_payload = {
        "keep": "yes",
        "secret": "drop",
        "nested": {"secret": "keep"},
    }
    ignored = ["secret"]

    @swe_chat_traced(
        request_model_factory=lambda self, *args, **kwargs: "model-1",
        provider_name_factory=lambda self, *args, **kwargs: "provider-1",
        input_arguments_factory=lambda self, *args, **kwargs: input_payload,
        output_arguments_factory=lambda result: {"answer": result},
        attributes={
            "custom.static": "static",
            "custom.override": "static",
            "gen_ai.operation.name": "other",
            "cmb.task.id": "spoofed",
        },
        attributes_factory=lambda self, *args, **kwargs: {
            "custom.override": "dynamic",
            "custom.dynamic": "dynamic",
        },
        ignore_input_argument_fields=ignored,
    )
    async def chat(self):
        return "done"

    ignored.clear()
    assert await chat(object()) == "done"

    record = spans[0]
    attributes = record["attributes"]
    assert record["name"] == "chat model-1"
    assert record["kind"] == SpanKind.CLIENT.value
    assert attributes["gen_ai.operation.name"] == "chat"
    assert attributes["gen_ai.provider.name"] == "provider-1"
    assert attributes["gen_ai.request.model"] == "model-1"
    assert attributes["custom.static"] == "static"
    assert attributes["custom.override"] == "dynamic"
    assert attributes["custom.dynamic"] == "dynamic"
    assert "cmb.task.id" not in attributes
    assert json.loads(attributes["cmb.input.arguments"]) == {
        "keep": "yes",
        "nested": {"secret": "keep"},
    }
    assert input_payload["secret"] == "drop"
    assert json.loads(attributes["cmb.output.arguments"]) == {"answer": "done"}


@pytest.mark.asyncio
async def test_project_chat_traced_skips_factories_when_span_is_not_recording(
    monkeypatch,
) -> None:
    from swe.tracing import agent_trace_sdk

    calls = []
    span = _StaticSpan(is_recording=False)
    tracer = _StaticTracer(span)
    monkeypatch.setattr(agent_trace_sdk, "global_tracer", tracer)

    @swe_chat_traced(
        request_model="fixed-model",
        provider_name_factory=lambda *args, **kwargs: _record_and_return(
            calls,
            "provider",
        ),
        input_arguments_factory=lambda *args, **kwargs: _record_and_return(
            calls,
            {},
            "input",
        ),
        output_arguments_factory=lambda result: _record_and_return(
            calls,
            {},
            "output",
        ),
        attributes={"custom": "value"},
        attributes_factory=lambda *args, **kwargs: _record_and_return(
            calls,
            {},
            "attributes",
        ),
    )
    async def chat():
        return "ok"

    assert await chat() == "ok"
    assert calls == []
    assert span.attributes == {}
    name, kwargs = tracer.calls[0]
    assert name == "chat fixed-model"
    assert kwargs["kind"] == SpanKind.CLIENT
    assert kwargs["operation_name"] == OperationName.CHAT


@pytest.mark.asyncio
async def test_project_chat_traced_missing_sdk_short_circuits_without_side_effects(
    monkeypatch,
) -> None:
    from swe.tracing import agent_trace_sdk

    calls = []

    class _ExplodingTracer:
        def start_as_current_span(self, *args, **kwargs):
            raise AssertionError("span must not be created")

    def tracker(label, value):
        def factory(*_args, **_kwargs):
            calls.append(label)
            return value

        return factory

    monkeypatch.setattr(agent_trace_sdk, "_TRACE_SDK_AVAILABLE", False)
    monkeypatch.setattr(agent_trace_sdk, "global_tracer", _ExplodingTracer())

    @swe_chat_traced(
        request_model_factory=tracker("model", "model"),
        provider_name_factory=tracker("provider", "provider"),
        input_arguments_factory=tracker("input", {}),
        output_arguments_factory=tracker("output", {}),
        attributes_factory=tracker("attributes", {}),
    )
    async def chat():
        return "ok"

    assert await chat() == "ok"
    assert calls == []


def test_project_chat_traced_rejects_static_and_factory_conflicts() -> None:
    with pytest.raises(ValueError, match="chat_traced"):
        swe_chat_traced(
            request_model="model",
            request_model_factory=lambda: "model",
        )
    with pytest.raises(ValueError, match="chat_traced"):
        swe_chat_traced(
            provider_name="provider",
            provider_name_factory=lambda: "provider",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "factory",
    [
        _raising_factory,
        lambda *args, **kwargs: 123,
        lambda *args, **kwargs: "",
        lambda *args, **kwargs: "   ",
    ],
    ids=["exception", "non-string", "empty", "whitespace"],
)
async def test_project_chat_traced_degrades_invalid_name_factories(
    factory,
) -> None:
    reset()

    @swe_chat_traced(
        request_model_factory=factory,
        provider_name_factory=factory,
    )
    async def chat():
        return "ok"

    assert await chat() == "ok"
    attributes = spans[0]["attributes"]
    assert spans[0]["name"] == "chat"
    assert "gen_ai.request.model" not in attributes
    assert "gen_ai.provider.name" not in attributes


@pytest.mark.asyncio
async def test_project_chat_traced_attributes_factory_failure_keeps_static() -> (
    None
):
    reset()

    @swe_chat_traced(
        attributes={"custom.static": "value"},
        attributes_factory=_raising_factory,
    )
    async def chat():
        return "ok"

    assert await chat() == "ok"
    assert spans[0]["attributes"]["custom.static"] == "value"


@pytest.mark.asyncio
async def test_project_chat_traced_records_captured_input_on_exception() -> (
    None
):
    from swe.tracing.agent_trace_capture import record_chat_input

    reset()
    input_calls = []
    output_calls = []
    payload = {
        "schema_version": 2,
        "messages": [{"role": "user", "content": "before failure"}],
    }

    @swe_chat_traced(
        input_arguments_factory=lambda *args, **kwargs: _record_and_return(
            input_calls,
            {},
            "input",
        ),
        output_arguments_factory=lambda result: _record_and_return(
            output_calls,
            {},
            result,
        ),
    )
    async def failing():
        record_chat_input(payload)
        raise RuntimeError("business failed")

    with pytest.raises(RuntimeError, match="business failed"):
        await failing()

    attributes = spans[0]["attributes"]
    assert json.loads(attributes["cmb.input.arguments"]) == payload
    assert "cmb.output.arguments" not in attributes
    assert input_calls == []
    assert output_calls == []


@pytest.mark.asyncio
async def test_project_chat_traced_records_factory_input_on_cancel() -> None:
    reset()
    output_calls = []
    input_payload = {
        "schema_version": 2,
        "messages": [{"role": "user", "content": "cancelled"}],
    }

    @swe_chat_traced(
        input_arguments_factory=lambda *args, **kwargs: input_payload,
        output_arguments_factory=lambda result: _record_and_return(
            output_calls,
            {},
            result,
        ),
    )
    async def cancelled():
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await cancelled()

    attributes = spans[0]["attributes"]
    assert json.loads(attributes["cmb.input.arguments"]) == input_payload
    assert "cmb.output.arguments" not in attributes
    assert output_calls == []


@pytest.mark.asyncio
async def test_project_chat_traced_output_factory_failure_keeps_result() -> (
    None
):
    reset()

    @swe_chat_traced(
        input_arguments_factory=lambda *args, **kwargs: {"arg": 1},
        output_arguments_factory=_raising_factory,
    )
    async def chat():
        return "kept"

    assert await chat() == "kept"
    attributes = spans[0]["attributes"]
    assert json.loads(attributes["cmb.input.arguments"]) == {"arg": 1}
    assert "cmb.output.arguments" not in attributes


@pytest.mark.asyncio
async def test_project_chat_traced_skips_when_capture_disabled() -> None:
    from swe.tracing.agent_trace_sdk import sdk_capture_policy

    reset()
    calls = []

    @swe_chat_traced(
        request_model_factory=lambda *args, **kwargs: _record_and_return(
            calls,
            "model",
        ),
        provider_name_factory=lambda *args, **kwargs: _record_and_return(
            calls,
            "provider",
        ),
        input_arguments_factory=lambda *args, **kwargs: _record_and_return(
            calls,
            {},
            "input",
        ),
        output_arguments_factory=lambda result: _record_and_return(
            calls,
            {},
            "output",
        ),
    )
    async def chat():
        return "ok"

    with sdk_capture_policy(False):
        assert await chat() == "ok"

    assert spans == []
    assert calls == []


def test_common_tool_execution_uses_execute_tool_traced() -> None:
    config = (
        ToolGuardMixin._run_tool_call_with_hard_timeout_traced._trace_sdk_config
    )
    agent = SimpleNamespace()
    tool_input = {"command": "pwd"}

    assert (
        config["tool_name_factory"](
            agent,
            {"id": "call-1"},
            "execute_shell_command",
            tool_input,
        )
        == "execute_shell_command"
    )
    assert (
        config["input_arguments_factory"](
            agent,
            {"id": "call-1"},
            "execute_shell_command",
            tool_input,
        )
        == tool_input
    )
    output = config["output_arguments_factory"](
        ToolTraceOutcome(
            business_result=None,
            terminal_output={"content": "tool output"},
            tool_name="execute_shell_command",
        ),
    )
    assert output["status"] == "ok"
    assert not hasattr(
        ToolGuardMixin._run_approved_tool_call,
        "_trace_sdk_config",
    )


@pytest.mark.asyncio
async def test_public_tool_boundary_keeps_business_result_and_traces_memory_output():
    reset()
    agent = _ToolTraceAgent()

    result = await agent._run_tool_call_with_hard_timeout(
        {"id": "call-1", "name": "get_current_time", "input": {}},
        "get_current_time",
        {},
    )

    assert result is None
    assert json.loads(spans[0]["attributes"]["cmb.output.arguments"]) == {
        "status": "ok",
        "output_bytes": 26,
        "truncated": False,
        "output_preview": {"message": "safe result"},
    }


@pytest.mark.asyncio
async def test_real_tool_boundary_classifies_structured_results_and_cancellation(
    monkeypatch,
):
    from swe.observability import instrumentation

    class Agent(ToolGuardMixin):
        def __init__(self, result):
            self.result = result
            self.memory = SimpleNamespace(content=[])

        async def _run_tool_call_with_hard_timeout_raw(self, *_args):
            if isinstance(self.result, BaseException):
                raise self.result
            return self.result

        def _extract_current_tool_response(self, *_args, **_kwargs):
            return self.result

        def _resolve_mcp_server(self, _tool_name):
            return None

        def _tool_has_specific_timeout(self, _tool_name):
            return False

    sink = StringIO()
    emitter = JsonlEmitter(stream=sink)
    observability = Observability(emitter)
    monkeypatch.setattr(
        instrumentation,
        "Observability",
        lambda: observability,
    )
    context = observability.prepare_run(
        scope=Scope("svc", "source", "tenant", "agent"),
        enabled=True,
    )
    assert context.capture_enabled is True

    async def execute(result):
        with bind_context(context):
            return await Agent(result)._run_tool_call_with_hard_timeout_impl(
                {"id": "call-1"},
                "read_file",
                {"path": "/private/path"},
            )

    successful = {"content": "private result"}
    assert await execute(successful) == successful

    structured_failure = {
        "isError": True,
        "error_type": "permission_denied",
        "content": [{"type": "text", "text": "private detail"}],
    }
    assert await execute(structured_failure) == structured_failure

    assert await execute({"isError": True}) == {"isError": True}

    with pytest.raises(RuntimeError, match="private exception"):
        await execute(RuntimeError("private exception"))

    with pytest.raises(asyncio.CancelledError):
        await execute(asyncio.CancelledError())
    assert emitter.close(timeout=1) == 0
    events = [json.loads(line) for line in sink.getvalue().splitlines()]
    ended = [event for event in events if event["event_name"] == "span.ended"]
    assert [event["status"] for event in ended] == [
        "succeeded",
        "failed",
        "failed",
        "failed",
        "cancelled",
    ]
    assert ended[0]["technical_status"] == "OK"
    assert ended[0]["has_error"] is False
    assert ended[0]["tool"]["tool_key"] == "read_file"
    assert ended[0]["tool"]["tool_call_id"] == "call-1"
    assert ended[1]["technical_status"] == "OK"
    assert ended[1]["has_error"] is False
    assert ended[1]["error_type"] == "permission_denied"
    assert ended[2]["error_type"] == "tool_failure"
    assert ended[3]["technical_status"] == "ERROR"
    assert ended[3]["has_error"] is True
    assert "technical_status" not in ended[4]
    serialized = sink.getvalue()
    assert "/private/path" not in serialized
    assert "private result" not in serialized
    assert "private detail" not in serialized
    assert "private exception" not in serialized
