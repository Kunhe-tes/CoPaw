# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from agentscope.message import Msg

from swe.app.runner.runner import AgentRunner, _QueryTurnOutcome
from swe.app.runner.turn_lifecycle import _assess_answer_closure


def _request(**overrides):
    values = {
        "session_id": "session-1",
        "channel": "console",
        "channel_meta": {"turn_id": "turn-1"},
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _runtime(model):
    return SimpleNamespace(
        agent=SimpleNamespace(
            model=model,
            memory=SimpleNamespace(content=[], add=AsyncMock()),
            _tool_guard_pending_message_metadata=None,
        ),
        agent_config=SimpleNamespace(running=SimpleNamespace()),
        chat=SimpleNamespace(id="chat-1"),
        session_id="session-1",
    )


async def _run_lifecycle(
    monkeypatch,
    decisions,
    candidates,
    *,
    enabled=True,
    execution_origin=None,
    approval_wait=False,
    pre_tool_terminal_stop=False,
    agent_role=None,
    plan_interaction_boundary=False,
    follow_up_budget=10,
):
    runner = AgentRunner(agent_id="agent-1")
    runner._request_goal_id = lambda _request: None
    runner._emit_stop_hook_if_needed = AsyncMock(return_value=None)
    model = AsyncMock(side_effect=[json.dumps(item) for item in decisions])
    runtime = _runtime(model)
    if agent_role is not None:
        runtime.agent._request_context = {"agent_role": agent_role}
    outcome = _QueryTurnOutcome()
    outcome.max_automatic_follow_up_turns = follow_up_budget
    plan = SimpleNamespace(
        original_user_message="Please answer the current question",
        turn_msgs=[Msg(name="user", role="user", content="question")],
    )
    stream_count = 0

    async def stream_turn(**kwargs):
        nonlocal stream_count
        candidate = candidates[stream_count]
        stream_count += 1
        kwargs["outcome"].assistant_response = candidate
        kwargs["outcome"].pre_tool_terminal_stop = pre_tool_terminal_stop
        kwargs["outcome"].plan_interaction_turn_boundary = (
            plan_interaction_boundary
        )
        if approval_wait:
            assert runtime.agent._tool_guard_pending_message_metadata is None
        metadata = (
            {"approval_action": {"requestId": "approval-1"}}
            if approval_wait
            else None
        )
        yield Msg(
            name="Friday",
            role="assistant",
            content=candidate,
            metadata=metadata,
        ), True

    runner._stream_agent_turns = stream_turn
    is_enabled = Mock(return_value=enabled)
    monkeypatch.setattr(
        "swe.app.runner.turn_lifecycle.is_answer_closure_assessment_enabled",
        is_enabled,
    )
    request = _request()
    if execution_origin is not None:
        request.execution_origin = execution_origin
    events = [
        event
        async for event in runner._stream_completion_lifecycle(
            request=request,
            runtime=runtime,
            plan=plan,
            outcome=outcome,
        )
    ]
    return events, model, stream_count, plan, outcome, is_enabled


def test_resolved_answer_completes_without_continuation(monkeypatch):
    events, model, stream_count, _plan, _outcome, is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            [{"outcome": "resolved", "gap": ""}],
            ["The answer is 42."],
        ),
    )

    assert [msg.content for msg, _last in events] == ["The answer is 42."]
    assert model.await_count == 1
    assert stream_count == 1
    is_enabled.assert_called_once_with()
    model_input = model.await_args.args[0][0]["content"]
    assert "Please answer the current question" in model_input
    assert "The answer is 42." in model_input
    assert "conversation history" not in model_input.lower()


def test_unresolved_answer_continues_same_agent_loop_with_gap(monkeypatch):
    events, model, stream_count, plan, _outcome, is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            [
                {
                    "outcome": "unresolved",
                    "gap": "The calculation is missing.",
                },
                {"outcome": "unable", "gap": ""},
            ],
            ["I am checking.", "I cannot determine the result."],
        ),
    )

    assert [msg.content for msg, _last in events] == [
        "I am checking.",
        "I cannot determine the result.",
    ]
    assert stream_count == 2
    assert model.await_count == 2
    is_enabled.assert_called_once_with()
    assert "calculation is missing" in plan.turn_msgs[0].content


def test_unresolved_assessments_stop_after_three_continuations(monkeypatch):
    decisions = [
        {"outcome": "unresolved", "gap": f"Gap {index}"} for index in range(4)
    ]
    candidates = [f"Candidate {index}" for index in range(4)]
    events, model, stream_count, _plan, _outcome, _is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            decisions,
            candidates,
        ),
    )

    assert [msg.content for msg, _last in events] == candidates
    assert stream_count == 4
    assert model.await_count == 4


def test_assessment_failure_returns_candidate_unchanged(monkeypatch):
    events, _model, stream_count, _plan, _outcome, _is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            [],
            ["Keep this answer unchanged."],
        ),
    )
    # The model fails before it can return a judgment.
    assert [msg.content for msg, _last in events] == [
        "Keep this answer unchanged.",
    ]
    assert stream_count == 1


def test_assessment_repairs_fenced_json():
    runtime = _runtime(
        AsyncMock(
            return_value='```json\n{"outcome":"resolved","gap":""}\n```',
        ),
    )
    result = asyncio.run(
        _assess_answer_closure(
            runtime=runtime,
            user_input="Question",
            candidate="Answer",
        ),
    )
    assert result == ("resolved", "")


def test_assessment_timeout_fails_open(monkeypatch):
    async def hang(_messages):
        await asyncio.Event().wait()

    runtime = _runtime(hang)
    monkeypatch.setattr(
        "swe.app.runner.turn_lifecycle._ANSWER_CLOSURE_ASSESSMENT_TIMEOUT_SECONDS",
        0.01,
    )
    result = asyncio.run(
        _assess_answer_closure(
            runtime=runtime,
            user_input="Question",
            candidate="Keep this answer.",
        ),
    )
    assert result is None


def test_disabled_assessment_skips_model(monkeypatch):
    events, model, stream_count, _plan, _outcome, is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            [],
            ["Feature is disabled."],
            enabled=False,
        ),
    )

    assert [msg.content for msg, _last in events] == ["Feature is disabled."]
    model.assert_not_awaited()
    is_enabled.assert_called_once_with()
    assert stream_count == 1


@pytest.mark.parametrize(
    "execution_origin",
    ["scheduled", "background", "subagent"],
)
def test_non_user_facing_answers_skip_assessment(
    monkeypatch,
    execution_origin,
):
    events, model, stream_count, _plan, _outcome, is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            [],
            ["Scheduled result."],
            enabled=True,
            execution_origin=execution_origin,
        ),
    )

    assert [msg.content for msg, _last in events] == ["Scheduled result."]
    model.assert_not_awaited()
    is_enabled.assert_not_called()
    assert stream_count == 1


def test_subagent_answers_skip_assessment(monkeypatch):
    events, model, stream_count, _plan, _outcome, is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            [],
            ["Intermediate result."],
            enabled=True,
            agent_role="subagent",
        ),
    )

    assert [msg.content for msg, _last in events] == ["Intermediate result."]
    model.assert_not_awaited()
    is_enabled.assert_not_called()
    assert stream_count == 1


def test_approval_wait_skips_assessment(monkeypatch):
    events, model, stream_count, _plan, _outcome, _is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            [],
            ["Waiting for approval."],
            enabled=True,
            approval_wait=True,
        ),
    )

    assert [msg.content for msg, _last in events] == ["Waiting for approval."]
    model.assert_not_awaited()
    assert stream_count == 1


def test_plan_interaction_boundary_skips_assessment(monkeypatch):
    events, model, stream_count, _plan, _outcome, _is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            [],
            ["Please choose a plan."],
            plan_interaction_boundary=True,
        ),
    )
    assert [msg.content for msg, _last in events] == ["Please choose a plan."]
    model.assert_not_awaited()
    assert stream_count == 1


def test_follow_up_budget_limits_closure_continuation(monkeypatch):
    events, model, stream_count, _plan, outcome, _is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            [{"outcome": "unresolved", "gap": "Missing details"}],
            ["Partial answer"],
            follow_up_budget=0,
        ),
    )
    assert [msg.content for msg, _last in events] == ["Partial answer"]
    assert model.await_count == 1
    assert stream_count == 1


def test_buffered_approval_metadata_skips_assessment(monkeypatch):
    async def run():
        class Agent:
            def __init__(self, model):
                self.model = model
                self.memory = SimpleNamespace(content=[], add=AsyncMock())

            def __call__(self, _messages):
                return None

        runner = AgentRunner(agent_id="agent-1")
        runner._request_goal_id = lambda _request: None
        runner._emit_stop_hook_if_needed = AsyncMock(return_value=None)
        runner._requires_stop_output_buffer = lambda **_kwargs: True
        runner._resolve_max_stop_turns = lambda _config: 2
        runner._resolve_max_automatic_follow_up_turns = (
            lambda _config, default: default
        )
        runner._extract_assistant_response = lambda *_args, **_kwargs: (
            "Waiting for approval."
        )
        model = AsyncMock()
        runtime = _runtime(model)
        runtime.agent = Agent(model)
        outcome = _QueryTurnOutcome()
        outcome.answer_closure_assessment_enabled = True
        plan = SimpleNamespace(
            original_user_message="Question",
            turn_msgs=[Msg(name="user", role="user", content="Question")],
        )
        approval_message = Msg(
            name="Friday",
            role="assistant",
            content="Waiting for approval.",
            metadata={"approval_action": {"requestId": "approval-1"}},
        )

        async def stream_printing_messages(**_kwargs):
            yield approval_message, True

        async def enforce_query_timeout(stream, **_kwargs):
            async for event in stream:
                yield event

        runner._stream_printing_messages = stream_printing_messages
        runner._enforce_query_timeout = enforce_query_timeout
        events = [
            event
            async for event in runner._stream_completion_lifecycle(
                request=_request(),
                runtime=runtime,
                plan=plan,
                outcome=outcome,
            )
        ]
        return events, model, outcome

    events, model, outcome = asyncio.run(run())
    assert [msg.content for msg, _last in events] == ["Waiting for approval."]
    assert outcome.approval_wait_detected is True
    model.assert_not_awaited()


def test_enabled_assessment_default_budget_allows_three_continuations():
    async def run():
        class Agent:
            model = AsyncMock()
            memory = SimpleNamespace(content=[], add=AsyncMock())

            def __call__(self, _messages):
                return None

        runner = AgentRunner(agent_id="agent-1")
        runner._resolve_max_stop_turns = lambda _config: 2
        runner._resolve_max_automatic_follow_up_turns = (
            lambda _config, default: default
        )
        runner._extract_assistant_response = lambda *_args, **_kwargs: "Answer"
        runtime = _runtime(Agent.model)
        runtime.agent = Agent()
        outcome = _QueryTurnOutcome()
        outcome.answer_closure_assessment_enabled = True

        async def stream_printing_messages(**_kwargs):
            yield Msg(name="Friday", role="assistant", content="Answer"), True

        async def enforce_query_timeout(stream, **_kwargs):
            async for event in stream:
                yield event

        runner._stream_printing_messages = stream_printing_messages
        runner._enforce_query_timeout = enforce_query_timeout
        plan = SimpleNamespace(turn_msgs=[])
        async for _event in runner._stream_agent_turns(
            runtime=runtime,
            plan=plan,
            outcome=outcome,
        ):
            pass
        return outcome

    outcome = asyncio.run(run())
    assert outcome.max_automatic_follow_up_turns == 3


def test_explicit_user_stop_skips_assessment(monkeypatch):
    events, model, stream_count, _plan, _outcome, _is_enabled = asyncio.run(
        _run_lifecycle(
            monkeypatch,
            [],
            ["Stopped."],
            enabled=True,
            pre_tool_terminal_stop=True,
        ),
    )

    assert [msg.content for msg, _last in events] == ["Stopped."]
    model.assert_not_awaited()
    assert stream_count == 1


def test_query_handler_returns_agent_loop_continuation_answer(monkeypatch):
    runner = AgentRunner(agent_id="agent-1")
    runner._request_goal_id = lambda _request: None
    runner._emit_stop_hook_if_needed = AsyncMock(return_value=None)
    runner._finish_expert_main_execution = AsyncMock()
    model = AsyncMock(
        side_effect=[
            json.dumps(
                {
                    "outcome": "unresolved",
                    "gap": "The calculation is missing.",
                },
            ),
            json.dumps({"outcome": "resolved", "gap": ""}),
        ],
    )
    runtime = _runtime(model)
    outcome = _QueryTurnOutcome()
    outcome.max_automatic_follow_up_turns = 10
    candidates = ["This is an incomplete draft.", "The answer is 42."]
    stream_count = 0

    async def stream_turn(**kwargs):
        nonlocal stream_count
        answer = candidates[stream_count]
        stream_count += 1
        kwargs["outcome"].assistant_response = answer
        yield Msg(name="Friday", role="assistant", content=answer), True

    async def stream_handler_frames(msgs, request, context):
        plan = SimpleNamespace(
            original_user_message=context.query,
            turn_msgs=msgs,
        )
        async for event in runner._stream_completion_lifecycle(
            request=request,
            runtime=runtime,
            plan=plan,
            outcome=outcome,
        ):
            yield event

    runner._stream_agent_turns = stream_turn
    runner._stream_query_handler_frames = stream_handler_frames
    monkeypatch.setattr(
        "swe.app.runner.turn_lifecycle.is_answer_closure_assessment_enabled",
        lambda: True,
    )

    async def query():
        return [
            event
            async for event in runner.query_handler(
                [Msg(name="user", role="user", content="What is 6 x 7?")],
                request=_request(),
            )
        ]

    events = asyncio.run(query())

    assert [msg.content for msg, _last in events] == [
        "This is an incomplete draft.",
        "The answer is 42.",
    ]
    assert model.await_count == 2
