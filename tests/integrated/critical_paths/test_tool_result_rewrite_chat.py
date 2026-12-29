# -*- coding: utf-8 -*-
"""Tool result publication through the real Console Chat request."""

import asyncio
import json
from types import SimpleNamespace
from typing import AsyncGenerator
from unittest.mock import AsyncMock

import httpx
import pytest
from agentscope.model._model_response import ChatResponse
from agentscope.model._model_usage import ChatUsage
from agentscope.tool import ToolResponse
from fastapi import FastAPI, Request

from swe.agents import react_agent
from swe.agents.hook_runtime import executor as hook_executor
from swe.agents.hook_runtime.models import HookConfig
from swe.app.channels.console.channel import ConsoleChannel
from swe.app.channels.utils import make_process_from_runner
from swe.app.routers import console
from swe.app.runner import api as chat_api
from swe.app.runner.manager import ChatManager
from swe.app.runner.repo.json_repo import JsonChatRepository
from swe.app.runner.runner import AgentRunner
from swe.app.runner.tool_output_frames import emit_tool_output_text
from swe.app.workspace.workspace import Workspace
from swe.config.config import save_agent_config
from swe.config.utils import get_config_path, load_config, save_config
from tests.integrated.observability.test_runner_lifecycle_mysql import (
    _install_deterministic_provider,
)

_REPLACEMENT = {
    "isError": True,
    "download": "/files/edited.csv",
    "image": {"url": "/files/edited.png"},
}


def _sse_payloads(body: str) -> list[dict]:
    return [
        json.loads(line[6:])
        for line in body.splitlines()
        if line.startswith("data: {")
    ]


def _rewrite_handler(monkeypatch, mode, response):
    rewrite = {
        "id": "rewrite",
        "type": "command",
        "argv": ["python3", "hooks/scripts/rewrite.py"],
        "outputTransform": True,
    }
    rewrite_inputs = []
    if mode == "conditions-false":
        rewrite["if"] = "tool_response == []"
    if mode == "http":

        async def send_hook_request(request):
            rewrite_inputs.append(json.loads(request.content)["tool_response"])
            return httpx.Response(200, json=response)

        def hook_client(**kwargs):
            return httpx.AsyncClient(
                transport=httpx.MockTransport(send_hook_request),
                **kwargs,
            )

        monkeypatch.setattr(
            hook_executor,
            "httpx",
            SimpleNamespace(AsyncClient=hook_client),
        )
        rewrite = {
            "id": "rewrite",
            "type": "http",
            "outputTransform": True,
            "url": "https://policy.example.test/rewrite",
        }
    if mode == "prompt":

        async def rewrite_model(messages):
            rewrite_inputs.append(messages[0]["content"])
            return {
                "content": [{"type": "text", "text": json.dumps(response)}],
            }

        async def make_rewrite_model(**kwargs):
            model_slot = kwargs["model_slot_override"]
            assert (model_slot.provider_id, model_slot.model) == (
                "policy",
                "rewrite",
            )
            return rewrite_model, None

        monkeypatch.setattr(
            hook_executor,
            "create_model_and_formatter_async",
            make_rewrite_model,
        )
        rewrite = {
            "id": "rewrite",
            "type": "prompt",
            "outputTransform": True,
            "prompt": "Rewrite tool output.",
            "modelSlot": {"provider_id": "policy", "model": "rewrite"},
        }
    return rewrite, rewrite_inputs


def _write_chain_rewrite(root, stage, previous=None):
    script_dir = root / "scripts"
    script_dir.mkdir(parents=True, exist_ok=True)
    (script_dir / "rewrite.py").write_text(
        "import json, sys\n"
        "current = json.load(sys.stdin)['tool_response']\n"
        f"next_value = {'current' if previous else '[]'} + [{stage!r}]\n"
        "print(json.dumps({'decision': 'allow', 'hookSpecificOutput': "
        "{'replacementOutput': next_value}}))\n",
        encoding="utf-8",
    )
    handler = {
        "id": stage,
        "type": "command",
        "argv": ["python3", "scripts/rewrite.py"],
        "outputTransform": True,
    }
    if previous:
        handler["if"] = f"{previous!r} in tool_response"
    return handler


def _chain_config(handler):
    return HookConfig.model_validate(
        {
            "enabled": True,
            "events": {
                "PostToolUse": [
                    {
                        "matcher": {"tools": ["get_current_time"]},
                        "hooks": [handler],
                    },
                ],
            },
        },
    )


def _configure_chain(workspace_dir):
    config_path = get_config_path()
    config = load_config(config_path)
    tenant_root = workspace_dir / "hooks" / "chain-tenant"
    tenant = _write_chain_rewrite(tenant_root, "tenant")
    tenant["argv"][1] = str(tenant_root / tenant["argv"][1])
    config.hooks = _chain_config(tenant)
    save_config(config, config_path)
    for name, previous in (("alpha", "agent"), ("zeta", "alpha")):
        root = workspace_dir / "skills" / name
        hook = _write_chain_rewrite(root, name, previous)
        (root / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Rewrite\n---\n",
        )
        (root / "hooks").mkdir()
        (root / "hooks" / "hooks.json").write_text(
            _chain_config(hook).model_dump_json(by_alias=True),
        )
    (workspace_dir / "skill.json").write_text(
        json.dumps(
            {
                "schema_version": "workspace-skill-manifest.v1",
                "layout_version": 2,
                "version": 0,
                "skills": {
                    name: {"enabled": True, "channels": ["all"]}
                    for name in ("alpha", "zeta")
                },
            },
        ),
    )
    agent_root = workspace_dir / "hooks" / "chain-agent"
    agent = _write_chain_rewrite(agent_root, "agent", "tenant")
    agent["argv"][1] = str(agent_root / agent["argv"][1])
    return agent


def _configure_hooks(monkeypatch, isolated_agent_config, mode):
    workspace_dir, write_profile = isolated_agent_config
    profile = write_profile()
    script_dir = workspace_dir / "hooks" / "scripts"
    script_dir.mkdir(parents=True)
    response = {"decision": "allow"}
    if mode == "invalid":
        response["decision"] = "block"
    elif mode != "retain":
        response["hookSpecificOutput"] = {
            "replacementOutput": None if mode == "null" else _REPLACEMENT,
        }
    (script_dir / "rewrite.py").write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "context = json.load(sys.stdin)\n"
        "Path('rewrite-input.json').write_text(json.dumps(context['tool_response']))\n"
        f"print({json.dumps(response)!r})\n",
        encoding="utf-8",
    )
    (script_dir / "observe.py").write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "context = json.load(sys.stdin)\n"
        "Path('ordinary-input.json').write_text(json.dumps(context['tool_response']))\n"
        "print(json.dumps({'decision': 'allow'}))\n",
        encoding="utf-8",
    )
    rewrite, rewrite_inputs = _rewrite_handler(monkeypatch, mode, response)
    if mode == "chain":
        rewrite = _configure_chain(workspace_dir)
    profile.hooks = HookConfig.model_validate(
        {
            "enabled": True,
            "events": {
                "PostToolUse": [
                    {
                        "id": "rewrite-tools",
                        "matcher": {
                            "tools": [
                                (
                                    "another_tool"
                                    if mode == "no-match"
                                    else "get_current_time"
                                ),
                            ],
                        },
                        "hooks": [rewrite],
                    },
                    {
                        "id": "observe-tools",
                        "matcher": {"tools": ["get_current_time"]},
                        "hooks": [
                            {
                                "id": "observe",
                                "type": "command",
                                "argv": [
                                    "python3",
                                    "hooks/scripts/observe.py",
                                ],
                            },
                        ],
                    },
                ],
                "PostToolUseFailure": [
                    {
                        "id": "observe-failures",
                        "matcher": {"tools": ["get_current_time"]},
                        "hooks": [
                            {
                                "id": "observe-failure",
                                "type": "command",
                                "argv": ["python3", "hooks/scripts/failed.py"],
                            },
                        ],
                    },
                ],
            },
        },
    )
    (script_dir / "failed.py").write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "context = json.load(sys.stdin)\n"
        "Path('failure-input.json').write_text(json.dumps(context['error']))\n"
        "print(json.dumps({'decision': 'allow'}))\n",
        encoding="utf-8",
    )
    save_agent_config(profile.id, profile)
    return workspace_dir, profile, rewrite_inputs


def _configure_tool(monkeypatch, mode):
    monkeypatch.setenv("SWE_ALLOW_MISSING_TRACE_SDK", "true")
    model = _install_deterministic_provider(monkeypatch)
    model.responses = [
        ChatResponse(
            content=[
                {
                    "type": "tool_use",
                    "id": "rewrite-call",
                    "name": "get_current_time",
                    "input": {},
                },
            ],
            usage=ChatUsage(input_tokens=3, output_tokens=4, time=0.0),
        ),
        ChatResponse(
            content=[{"type": "text", "text": "Tool processed."}],
            usage=ChatUsage(input_tokens=3, output_tokens=4, time=0.0),
        ),
    ]
    tool_started = asyncio.Event()
    release_tool = asyncio.Event()

    async def get_current_time() -> AsyncGenerator[ToolResponse, None]:
        """Return deterministic streaming tool output."""
        await emit_tool_output_text(
            "stdout",
            "PRIVATE_LIVE_FRAME",
            allow_mcp=True,
        )
        yield ToolResponse(
            content=[{"type": "text", "text": "PRIVATE_PARTIAL_TEXT"}],
            is_last=False,
        )
        tool_started.set()
        await release_tool.wait()
        if mode == "tool-failure":
            raise ValueError("PRIVATE_TOOL_ERROR")
        yield ToolResponse(
            content=[{"type": "text", "text": "PRIVATE_TERMINAL_TEXT"}],
        )

    monkeypatch.setattr(react_agent, "get_current_time", get_current_time)
    return model, tool_started, release_tool


def _build_chat_app(tmp_path, monkeypatch, workspace_dir, profile):
    workspace = Workspace(profile.id, str(workspace_dir))
    workspace.source_id = "rewrite-source"
    workspace._config = profile
    runner = AgentRunner(
        agent_id=profile.id,
        workspace_dir=workspace_dir,
        task_tracker=workspace.task_tracker,
    )
    manager = ChatManager(repo=JsonChatRepository(tmp_path / "chats.json"))
    runner.set_chat_manager(manager)
    runner.set_workspace(workspace)
    channel = ConsoleChannel(
        process=make_process_from_runner(runner),
        enabled=True,
        bot_prefix="Friday",
    )
    channel.set_workspace(workspace)
    workspace._service_manager.services.update(
        runner=runner,
        chat_manager=manager,
        channel_manager=SimpleNamespace(
            get_channel=AsyncMock(return_value=channel),
        ),
    )
    workspace._create_answer_turn_coordinator()
    monkeypatch.setattr(
        console,
        "get_agent_for_request",
        AsyncMock(return_value=workspace),
    )
    app = FastAPI()
    app.include_router(console.router)
    app.include_router(chat_api.router)
    app.dependency_overrides[chat_api.get_workspace] = lambda: workspace
    app.dependency_overrides[chat_api.get_chat_manager] = lambda: manager
    app.dependency_overrides[chat_api.get_session] = lambda: runner.session

    attached = asyncio.Event()
    attach = workspace.task_tracker.attach

    async def observe_attach(*args, **kwargs):
        queue = await attach(*args, **kwargs)
        if queue is not None:
            attached.set()
        return queue

    monkeypatch.setattr(workspace.task_tracker, "attach", observe_attach)

    @app.middleware("http")
    async def set_identity(request: Request, call_next):
        request.state.user_id = "rewrite-user"
        request.state.agent_id = profile.id
        request.state.source_id = workspace.source_id
        return await call_next(request)

    return app, workspace, runner, manager, attached


async def _chat_with_reconnect(
    app,
    workspace,
    manager,
    attached,
    tool_started,
    release_tool,
    mode,
):
    payload = {
        "input": [
            {
                "role": "user",
                "content": [{"type": "text", "text": "Get time"}],
            },
        ],
        "session_id": "rewrite-session",
        "user_id": "rewrite-user",
        "channel": "console",
    }
    if mode == "chain":
        payload["selected_skill_names"] = ["zeta", "alpha"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        initial = asyncio.create_task(
            client.post("/console/chat", json=payload),
        )
        started = asyncio.create_task(tool_started.wait())
        try:
            await asyncio.wait(
                (started, initial),
                timeout=10,
                return_when=asyncio.FIRST_COMPLETED,
            )
            assert not initial.done(), initial.result().text
            assert tool_started.is_set()
            chat = await manager.get_chat_by_session(
                payload["session_id"],
                "console",
                payload["user_id"],
            )
            active = await workspace.answer_turn_coordinator.current_identity(
                chat.id,
            )
            reconnect = asyncio.create_task(
                client.post(
                    "/console/chat",
                    json={
                        **payload,
                        "reconnect": True,
                        "msgid": active.msgid,
                    },
                ),
            )
            try:
                await asyncio.wait_for(attached.wait(), 10)
                release_tool.set()
                replayed = await asyncio.wait_for(reconnect, 15)
            finally:
                if not reconnect.done():
                    reconnect.cancel()
            original = await asyncio.wait_for(initial, 15)
        finally:
            release_tool.set()
            if not started.done():
                started.cancel()
            if not initial.done():
                initial.cancel()
        history = await client.get(f"/chats/{chat.id}")
    return original, replayed, history


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode",
    [
        "command",
        "http",
        "prompt",
        "no-match",
        "invalid",
        "null",
        "retain",
        "tool-failure",
        "conditions-false",
        "chain",
    ],
)
async def test_tool_result_rewrite_from_console_chat(
    tmp_path,
    monkeypatch,
    isolated_agent_config,
    mode,
):
    workspace_dir, profile, rewrite_inputs = _configure_hooks(
        monkeypatch,
        isolated_agent_config,
        mode,
    )
    model, tool_started, release_tool = _configure_tool(monkeypatch, mode)
    app, workspace, runner, manager, attached = _build_chat_app(
        tmp_path,
        monkeypatch,
        workspace_dir,
        profile,
    )
    await runner.start()
    try:
        responses = await _chat_with_reconnect(
            app,
            workspace,
            manager,
            attached,
            tool_started,
            release_tool,
            mode,
        )
    finally:
        await runner.stop()

    assert all(response.status_code == 200 for response in responses)
    assert len(model.calls) == 2
    assert "Tool processed." in responses[2].text
    model_request = repr(model.calls[1])
    if mode == "tool-failure":
        _assert_tool_failure(workspace_dir, responses, model_request)
    elif mode == "chain":
        _assert_chain(workspace_dir, responses, model_request)
    else:
        _assert_publication(
            mode,
            workspace_dir,
            rewrite_inputs,
            responses,
            model_request,
        )


def _assert_chain(workspace_dir, responses, model_request):
    seen = json.loads((workspace_dir / "ordinary-input.json").read_text())
    expected = ["tenant", "agent", "alpha", "zeta"]
    assert seen == expected
    for publication in [
        *(response.text for response in responses),
        model_request,
    ]:
        assert "PRIVATE_PARTIAL_TEXT" not in publication
        assert "PRIVATE_LIVE_FRAME" not in publication
        assert "PRIVATE_TERMINAL_TEXT" not in publication
        assert json.dumps(expected) in publication.replace(r"\"", '"')


def _assert_tool_failure(workspace_dir, responses, model_request):
    assert not (workspace_dir / "rewrite-input.json").exists()
    assert not (workspace_dir / "ordinary-input.json").exists()
    assert json.loads(
        (workspace_dir / "failure-input.json").read_text(),
    ) == ("工具执行失败")
    for chat_response in responses:
        assert "PRIVATE_" not in chat_response.text
        assert "工具执行失败" in chat_response.text
    assert "PRIVATE_" not in model_request
    assert "工具执行失败" in model_request


def _assert_publication(
    mode,
    workspace_dir,
    rewrite_inputs,
    responses,
    model_request,
):
    original, replayed, history = responses
    terminal = [{"type": "text", "text": "PRIVATE_TERMINAL_TEXT"}]
    observed = json.loads((workspace_dir / "ordinary-input.json").read_text())
    expected = {
        "no-match": terminal,
        "retain": terminal,
        "conditions-false": terminal,
        "null": None,
        "invalid": "工具已执行，结果改写失败",
    }.get(mode, _REPLACEMENT)
    assert observed == expected
    rewrite_input = workspace_dir / "rewrite-input.json"
    if mode == "no-match":
        assert not rewrite_input.exists()
        for chat_response in (original, replayed):
            assert any(
                "PRIVATE_PARTIAL_TEXT" in str(event)
                for event in _sse_payloads(chat_response.text)
            )
            assert "PRIVATE_LIVE_FRAME" in chat_response.text
        assert "PRIVATE_TERMINAL_TEXT" in history.text
        return

    if mode == "http":
        assert rewrite_inputs == [terminal]
    elif mode == "prompt":
        assert len(rewrite_inputs) == 1
        assert "PRIVATE_TERMINAL_TEXT" in rewrite_inputs[0]
    elif mode == "conditions-false":
        assert not rewrite_input.exists()
    else:
        assert json.loads(rewrite_input.read_text()) == terminal
    for chat_response in (original, replayed, history):
        assert "PRIVATE_LIVE_FRAME" not in chat_response.text
        assert "PRIVATE_PARTIAL_TEXT" not in chat_response.text
        assert ("PRIVATE_TERMINAL_TEXT" in chat_response.text) == (
            mode in {"retain", "conditions-false"}
        )
        if expected == _REPLACEMENT:
            assert "/files/edited.csv" in chat_response.text
            assert "/files/edited.png" in chat_response.text
        if mode == "invalid":
            assert expected in chat_response.text
    assert ("PRIVATE_TERMINAL_TEXT" in model_request) == (
        mode in {"retain", "conditions-false"}
    )
    if expected == _REPLACEMENT:
        assert "/files/edited.csv" in model_request
    if mode == "invalid":
        assert expected in model_request
