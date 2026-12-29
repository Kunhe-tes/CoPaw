# -*- coding: utf-8 -*-
"""Regression coverage for bounded AgentScope tool-result messages."""

from __future__ import annotations

import asyncio
import json
import threading
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from agentscope.message import TextBlock
from agentscope.message import Msg
from agentscope.tool import ToolResponse
from unittest.mock import AsyncMock

from swe.agents.tool_output_budget_mixin import ToolOutputBudgetMixin
from swe.agents.react_agent import SWEAgent
from swe.agents.utils.swe_token_counter import get_swe_token_counter
from swe.app.channels.console.channel import ConsoleChannel
from swe.app.runner.sse_replay import ReplayStream
from swe.app.source_system_config.models import (
    EffectiveSourceSystemConfig,
    SourceSystemConfig,
)
from swe.app.source_system_config.runtime import bind_source_system_config
from swe.config.config import ToolResultCompactConfig


class _Memory:
    def __init__(self) -> None:
        self.messages = []

    async def add(self, msg) -> None:
        self.messages.append(msg)


@pytest.mark.asyncio
async def test_tool_artifact_write_runs_outside_event_loop(
    tmp_path,
    monkeypatch,
):
    from swe.agents.utils import tool_output_compaction

    observed_threads = []
    original = tool_output_compaction._persist_artifact

    def recording_write(*args):
        observed_threads.append(threading.get_ident())
        return original(*args)

    monkeypatch.setattr(
        tool_output_compaction,
        "_persist_artifact",
        recording_write,
    )
    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(recent_max_bytes=1000),
        workspace_dir=tmp_path,
        chunks=[_chunk("x" * 4096)],
    )
    await agent._acting({"id": "tool-1", "name": "read_file", "input": {}})
    assert observed_threads
    assert threading.get_ident() not in observed_threads


class _Toolkit:
    def __init__(self, chunks: list[ToolResponse]) -> None:
        self._chunks = chunks

    async def call_tool_function(self, _tool_call):
        async def _stream():
            for chunk in self._chunks:
                yield chunk

        return _stream()


class _AgentScopeLikeAgent(ToolOutputBudgetMixin):
    """Minimal AgentScope boundary with a real toolkit response stream."""

    def __init__(
        self,
        *,
        config: ToolResultCompactConfig,
        workspace_dir: Path | None,
        chunks: list[ToolResponse],
    ) -> None:
        self._agent_config = SimpleNamespace(
            running=SimpleNamespace(tool_result_compact=config),
        )
        self._workspace_dir = workspace_dir
        self.toolkit = _Toolkit(chunks)
        self.memory = _Memory()
        self.printed = []
        self.finish_function_name = "finish"

    async def print(self, msg, is_last) -> None:
        self.printed.append((msg, is_last))


def _chunk(
    text: str,
    *,
    metadata: dict | None = None,
    is_interrupted: bool = False,
) -> ToolResponse:
    return ToolResponse(
        content=[TextBlock(type="text", text=text)],
        metadata=metadata,
        is_interrupted=is_interrupted,
    )


def _source_config(raw_config: dict) -> EffectiveSourceSystemConfig:
    source_config = SourceSystemConfig.model_validate(raw_config)
    return EffectiveSourceSystemConfig(
        source_id="portal",
        config=source_config.merged_with_defaults(),
        raw_config=source_config,
        version=1,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_shell_spool_context_wraps_tool_creation_and_iteration(
    tmp_path,
    enabled,
):
    from swe.agents.tools.shell_output_spool import create_shell_output_spool
    from swe.agents.tools.shell import smart_decode, _format_shell_response

    observed = []

    def capture():
        spool = create_shell_output_spool(smart_decode, _format_shell_response)
        observed.append(
            None if spool is None else (spool.workspace, spool.max_bytes),
        )

    class Toolkit:
        async def call_tool_function(self, _call):
            capture()

            async def stream():
                capture()
                yield _chunk("hello")

            return stream()

    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(enabled=enabled, recent_max_bytes=1000),
        workspace_dir=tmp_path,
        chunks=[],
    )
    agent.toolkit = Toolkit()
    await agent._acting(
        {"id": "tool-1", "name": "execute_shell_command", "input": {}},
    )
    assert observed == (
        [(tmp_path.resolve(), 1000)] * 2 if enabled else [None, None]
    )
    assert (
        create_shell_output_spool(smart_decode, _format_shell_response) is None
    )


@pytest.mark.asyncio
async def test_real_shell_toolkit_reuses_canonical_spool_artifact(
    tmp_path,
    monkeypatch,
):
    import os
    import shlex
    import sys
    from contextlib import nullcontext
    from agentscope.tool import Toolkit
    from swe.agents.tools import shell

    monkeypatch.setattr(
        shell,
        "prepare_shell_command",
        lambda command, cwd: SimpleNamespace(
            command=command,
            working_dir=tmp_path,
            env=os.environ.copy(),
            python_runtime_guard=nullcontext(),
        ),
    )
    monkeypatch.setattr(
        shell,
        "resolve_current_process_limit_policy",
        lambda _: SimpleNamespace(
            build_preexec_fn=lambda: None,
            enabled=False,
            shell_max_concurrent=None,
            diagnostic=None,
            should_enforce=False,
            should_enforce_memory_limit=False,
        ),
    )
    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(recent_max_bytes=1000),
        workspace_dir=tmp_path,
        chunks=[],
    )
    agent.toolkit = Toolkit()
    agent.toolkit.register_tool_function(shell.execute_shell_command)
    code = "import sys; print('x' * 20000); sys.stderr.write('warning\\n')"
    await agent._acting(
        {
            "id": "shell-1",
            "name": "execute_shell_command",
            "input": {
                "command": f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}",
            },
        },
    )
    artifacts = list((tmp_path / "tool_result").glob("*.txt"))
    assert len(artifacts) == 1
    assert artifacts[0].read_text() == "x" * 20000 + "\n[stderr]\nwarning"
    output = agent.memory.messages[0].content[0]["output"][0]["text"]
    assert len(output.encode()) <= 1000
    assert f"tool_result/{artifacts[0].name}" in output
    assert agent.printed[0][0] is agent.memory.messages[0]


@pytest.mark.asyncio
async def test_compacts_source_resolved_tool_result_before_print_and_memory(
    tmp_path: Path,
) -> None:
    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(
            enabled=True,
            old_max_bytes=128,
            recent_max_bytes=1024,
            recent_n=1,
            retention_days=1,
        ),
        workspace_dir=tmp_path,
        chunks=[_chunk("x" * 4096)],
    )

    with bind_source_system_config(
        _source_config({"tool_result_compact": {"recent_max_bytes": 1000}}),
    ):
        result = await agent._acting(
            {"id": "tool-1", "name": "read_file", "input": {}},
        )

    assert result is None
    printed, is_last = agent.printed[0]
    stored = agent.memory.messages[0]
    assert is_last is True
    assert printed is stored
    output = stored.content[0]["output"][0]["text"]
    assert len(output.encode("utf-8")) <= 1000
    assert "<<<TRUNCATED>>>" in output
    artifacts = list((tmp_path / "tool_result").glob("*.txt"))
    assert len(artifacts) == 1
    assert artifacts[0].read_text(encoding="utf-8") == "x" * 4096


@pytest.mark.asyncio
async def test_tool_output_compaction_marks_exact_saved_message(
    tmp_path: Path,
    monkeypatch,
) -> None:
    marked = []
    monkeypatch.setattr(
        "swe.observability.instrumentation.mark_tool_output_compacted",
        marked.append,
    )
    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(
            enabled=True,
            recent_max_bytes=1000,
        ),
        workspace_dir=tmp_path,
        chunks=[_chunk("private tool body " * 1024)],
    )

    await agent._acting({"id": "tool-1", "name": "read_file", "input": {}})

    saved_message = agent.memory.messages[0]
    assert marked == [saved_message.id]
    assert "private tool body" not in json.dumps(marked)


@pytest.mark.asyncio
async def test_compaction_marker_follows_final_saved_tool_chunk(
    tmp_path: Path,
    monkeypatch,
) -> None:
    marked = []
    monkeypatch.setattr(
        "swe.observability.instrumentation.mark_tool_output_compacted",
        marked.append,
    )
    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(
            enabled=True,
            recent_max_bytes=1000,
        ),
        workspace_dir=tmp_path,
        chunks=[
            _chunk("private tool body " * 1024),
            _chunk("final small result"),
        ],
    )

    await agent._acting({"id": "tool-1", "name": "read_file", "input": {}})

    saved_message = agent.memory.messages[0]
    assert (
        saved_message.content[0]["output"][0]["text"] == "final small result"
    )
    assert marked == []


@pytest.mark.asyncio
async def test_compacts_with_fallback_workspace_when_workspace_is_none(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "swe.agents.tool_output_budget_mixin.WORKING_DIR",
        tmp_path,
    )
    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(
            enabled=True,
            old_max_bytes=128,
            recent_max_bytes=1000,
            recent_n=1,
            retention_days=1,
        ),
        workspace_dir=None,
        chunks=[_chunk("x" * 4096)],
    )

    await agent._acting(
        {"id": "tool-1", "name": "read_file", "input": {}},
    )

    output = agent.memory.messages[0].content[0]["output"][0]["text"]
    assert len(output.encode("utf-8")) <= 1000
    assert "<<<TRUNCATED>>>" in output
    artifacts = list((tmp_path / "tool_result").glob("*.txt"))
    assert len(artifacts) == 1
    assert artifacts[0].read_text(encoding="utf-8") == "x" * 4096


@pytest.mark.asyncio
async def test_disabled_source_configuration_leaves_tool_output_unchanged(
    tmp_path: Path,
) -> None:
    original = "x" * 4096
    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(
            enabled=True,
            old_max_bytes=1000,
            recent_max_bytes=1000,
            recent_n=1,
            retention_days=1,
        ),
        workspace_dir=tmp_path,
        chunks=[_chunk(original)],
    )

    with bind_source_system_config(
        _source_config({"tool_result_compact": {"enabled": False}}),
    ):
        await agent._acting(
            {"id": "tool-1", "name": "read_file", "input": {}},
        )

    stored = agent.memory.messages[0]
    assert agent.printed[0][0] is stored
    assert stored.content[0]["output"][0]["text"] == original
    assert not (tmp_path / "tool_result").exists()


@pytest.mark.asyncio
async def test_finish_returns_structured_output_after_printing_and_storing(
    tmp_path: Path,
) -> None:
    structured_output = {"answer": "done"}
    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(enabled=False),
        workspace_dir=tmp_path,
        chunks=[
            _chunk(
                "finished",
                metadata={
                    "success": True,
                    "structured_output": structured_output,
                },
            ),
        ],
    )

    result = await agent._acting(
        {"id": "tool-1", "name": "finish", "input": {}},
    )

    assert result == structured_output
    assert len(agent.printed) == len(agent.memory.messages) == 1
    assert agent.printed[0][0] is agent.memory.messages[0]


@pytest.mark.asyncio
async def test_interrupted_chunk_is_printed_and_stored_before_cancellation(
    tmp_path: Path,
) -> None:
    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(enabled=False),
        workspace_dir=tmp_path,
        chunks=[_chunk("interrupted", is_interrupted=True)],
    )

    with pytest.raises(asyncio.CancelledError):
        await agent._acting(
            {"id": "tool-1", "name": "read_file", "input": {}},
        )

    assert len(agent.printed) == len(agent.memory.messages) == 1
    assert agent.printed[0][0] is agent.memory.messages[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("previous_chunk", [False, True])
@pytest.mark.parametrize("worker_state", ["queued", "running"])
async def test_cancellation_preserves_received_chunk_during_compaction(
    tmp_path,
    monkeypatch,
    previous_chunk,
    worker_state,
):
    from swe import output_workers
    from swe.agents.utils import tool_output_compaction as compaction

    received = _chunk("x" * 4096)
    chunks = [_chunk("previous"), received] if previous_chunk else [received]
    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(recent_max_bytes=1000),
        workspace_dir=tmp_path,
        chunks=chunks,
    )
    entered = asyncio.Event()
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    slots = threading.BoundedSemaphore(1)
    original_work = compaction.run_output_work
    original_write = compaction._persist_artifact
    calls = 0

    async def record_work(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == len(chunks):
            if worker_state == "queued":
                # Keep capacity occupied until the request is cancelled.
                slots.acquire()  # pylint: disable=consider-using-with
                monkeypatch.setattr(output_workers, "_SLOTS", slots)
            entered.set()
        return await original_work(*args, **kwargs)

    def blocked_write(*args):
        started.set()
        try:
            assert release.wait(5)
            return original_write(*args)
        finally:
            finished.set()

    monkeypatch.setattr(compaction, "run_output_work", record_work)
    monkeypatch.setattr(compaction, "_persist_artifact", blocked_write)
    task = asyncio.create_task(
        agent._acting({"id": "tool-1", "name": "read_file", "input": {}}),
    )
    try:
        await asyncio.wait_for(entered.wait(), 5)
        if worker_state == "running":
            while not started.is_set():
                await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(agent.memory.messages) == 1
        stored = agent.memory.messages[0]
        assert stored.content[0]["output"] == received.content
    finally:
        release.set()
        if worker_state == "queued" and entered.is_set():
            slots.release()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if started.is_set():
            while not finished.is_set():
                await asyncio.sleep(0.001)
    assert agent.memory.messages[0].content[0]["output"] == received.content


@pytest.mark.asyncio
async def test_transform_delays_tool_output_until_final_value(tmp_path):
    from swe.agents.tool_output_budget_mixin import bind_tool_result_transform

    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(enabled=False),
        workspace_dir=tmp_path,
        chunks=[_chunk("secret"), _chunk("final secret")],
    )
    printed = []

    async def capture(msg, is_last):
        printed.append((deepcopy(msg.content), is_last))

    agent.print = capture
    seen = []

    async def transform(output):
        seen.append(output)
        return {"safe": True}

    with bind_tool_result_transform(transform):
        await agent._acting({"id": "tool-1", "name": "read_file", "input": {}})

    assert seen == [[{"type": "text", "text": "final secret"}]]
    assert all("secret" not in str(content) for content, _ in printed)
    assert printed[-1][0][0]["output"] == {"safe": True}
    assert printed[-1][1] is True
    assert agent.memory.messages[0].content[0]["output"] == {"safe": True}


@pytest.mark.asyncio
async def test_transform_publishes_safe_failure_when_tool_raises(tmp_path):
    from swe.agents.tool_output_budget_mixin import bind_tool_result_transform

    class BrokenToolkit:
        async def call_tool_function(self, _call):
            async def stream():
                yield _chunk("private partial output")
                raise ValueError("private error")

            return stream()

    agent = _AgentScopeLikeAgent(
        config=ToolResultCompactConfig(enabled=False),
        workspace_dir=tmp_path,
        chunks=[],
    )
    agent.toolkit = BrokenToolkit()
    printed = []

    async def capture(msg, is_last):
        printed.append((deepcopy(msg.content), is_last))

    agent.print = capture

    async def transform(output):
        return output

    with bind_tool_result_transform(transform), pytest.raises(ValueError):
        await agent._acting({"id": "tool-1", "name": "read_file", "input": {}})
    assert "private" not in str(printed)
    assert printed[-1][1] is True
    assert "工具执行失败" in str(printed[-1])
    assert "private" not in str(agent.memory.messages[0].content)


@pytest.mark.asyncio
@pytest.mark.parametrize("content_enabled", [True, False])
@pytest.mark.parametrize("fails", [True, False])
async def test_buffered_tool_snapshot_preserves_raw_output(
    tmp_path,
    monkeypatch,
    content_enabled,
    fails,
):
    import io
    from swe.agents.tool_guard_mixin import ToolGuardMixin
    from swe.agents.tool_output_budget_mixin import bind_tool_result_transform
    from swe.observability import Observability, Scope, bind_context
    from swe.observability.emitter import JsonlEmitter

    documents = []

    class Reservation:
        oversize = False

        def grow(self, size):
            return True

        def submit(self, payload, **kwargs):
            documents.append(payload)
            return True

        def discard(self, reason="capture"):
            pass

    class Store:
        def reserve(self, document):
            return Reservation()

    monkeypatch.setenv(
        "SWE_AGENTOBS_CONTENT_ENABLED",
        str(content_enabled).lower(),
    )
    monkeypatch.setattr("swe.content.store.get_content_store", Store)
    monkeypatch.setattr(
        "swe.observability.instrumentation.default_emitter",
        lambda: JsonlEmitter(stream=io.StringIO()),
    )

    class Agent(ToolGuardMixin, _AgentScopeLikeAgent):
        def _start_tool_execution_span(self, tool_name, tool_call_id):
            return Observability().span(
                "Tool",
                "execute",
                tool={"tool_key": tool_name},
            )

        async def _run_tool_call_with_hard_timeout_raw(
            self,
            tool_call,
            tool_name,
            tool_input,
        ):
            return await ToolOutputBudgetMixin._acting(self, tool_call)

        def _extract_current_tool_response(self, tool_use_id, **kwargs):
            return self.memory.messages[-1].content[0]["output"]

    class Toolkit:
        async def call_tool_function(self, call):
            async def stream():
                yield _chunk("private partial")
                if fails:
                    raise ValueError("private error")
                yield _chunk("private final")

            return stream()

    agent = Agent(
        config=ToolResultCompactConfig(enabled=False),
        workspace_dir=tmp_path,
        chunks=[],
    )
    agent.toolkit = Toolkit()
    printed = []

    async def capture(msg, is_last):
        printed.append(deepcopy(msg.content))

    agent.print = capture

    async def transform(output):
        transform.raw_output = output
        return "safe result"

    context = (
        Observability()
        .prepare_run(
            scope=Scope("svc", "source", "tenant", "agent"),
            business_ref={"chat_id": "chat"},
            enabled=True,
        )
        .new_attempt()
    )
    call = {"id": "tool-1", "name": "read_file", "input": {}}
    with bind_context(context), bind_tool_result_transform(transform):
        if fails:
            with pytest.raises(ValueError, match="private error"):
                await agent._run_tool_call_with_hard_timeout_impl(
                    call,
                    "read_file",
                    {},
                )
        else:
            await agent._run_tool_call_with_hard_timeout_impl(
                call,
                "read_file",
                {},
            )

    assert "private" not in str(printed)
    assert "private" not in str(agent.memory.messages[0].content)
    if content_enabled:
        output = documents[-1]["payload"]
        if fails:
            assert output == {
                "error_type": "ValueError",
                "error": "private error",
                "partial_output": [
                    {"type": "text", "text": "private partial"},
                ],
            }
        else:
            assert output == [{"type": "text", "text": "private final"}]
    else:
        assert documents == []
