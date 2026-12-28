# -*- coding: utf-8 -*-
"""Chat-scoped thinking settings behavior."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from agentscope.model import ChatModelBase
from agentscope.model._model_response import ChatResponse
from agentscope.model._model_usage import ChatUsage
from agentscope_runtime.engine.schemas.agent_schemas import AgentRequest
from fastapi import FastAPI

from swe.agents import model_factory
from swe.app.conversation_storage.errors import IntegrityError
from swe.app.conversation_storage.identity import WorkspaceScope
from swe.app.conversation_storage.metadata_repository import (
    MySQLMetadataRepository,
)
from swe.app.runner import api as chat_api
from swe.app.runner.chat_thinking_settings import (
    default_chat_thinking_settings,
)
from swe.app.runner.manager import ChatManager
from swe.app.runner.model_call_error_detail import (
    MODEL_CALL_FAILED_CODE,
)
from swe.app.runner.models import (
    CHAT_MODEL_THINKING_SETTINGS_META_KEY,
    ChatModelSelection,
    ChatModelThinkingSettings,
    ChatSpec,
)
from swe.app.runner.query_contracts import _QueryPreflight
from swe.app.runner.query_runtime import prepare_query_runtime
from swe.app.runner.repo.json_repo import JsonChatRepository
from swe.app.runner.runner import AgentRunner
from swe.providers import provider_manager as provider_manager_module
from swe.providers.models import ModelSlotConfig
from swe.providers.openai_provider import OpenAIProvider
from swe.providers.provider import ModelRuntimeConfig
from swe.providers.provider_manager import ProviderManager


def _provider(provider_id: str, models, **overrides) -> OpenAIProvider:
    data = {
        "id": provider_id,
        "name": provider_id,
        "is_custom": True,
        "api_key": "stored-key",
        "base_url": f"https://{provider_id}.invalid/v1",
        "models": [
            model if isinstance(model, dict) else {"id": model, "name": model}
            for model in models
        ],
    }
    data.update(overrides)
    return OpenAIProvider(**data)


@pytest.fixture
def manager(monkeypatch, tmp_path):
    monkeypatch.setattr(
        provider_manager_module,
        "SECRET_DIR",
        tmp_path / "secret",
    )
    manager = ProviderManager("tenant-a")
    normal = _provider(
        "normal",
        ["chat", "other"],
        model_configs={
            "chat": {
                "temperature": 0.25,
                "max_output_length": 2048,
                "supports_enable_thinking": True,
                "supported_reasoning_efforts": ["low", "high"],
                "enable_thinking": True,
                "default_reasoning_effort": "high",
            },
            "other": {
                "supports_enable_thinking": False,
                "supported_reasoning_efforts": ["low"],
            },
        },
    )
    alt = _provider(
        "alt",
        ["alt-chat"],
        model_configs={
            "alt-chat": {
                "supports_enable_thinking": True,
                "supported_reasoning_efforts": ["low", "high"],
                "enable_thinking": False,
                "default_reasoning_effort": "low",
            },
        },
    )
    manager.custom_providers["normal"] = normal
    manager.custom_providers["alt"] = alt
    manager._save_provider(normal)
    manager._save_provider(alt)
    manager.active_model = ModelSlotConfig(provider_id="normal", model="chat")
    manager.save_active_model(manager.active_model)
    monkeypatch.setattr(
        ProviderManager,
        "get_or_create_instance",
        AsyncMock(return_value=manager),
    )
    monkeypatch.setattr(
        model_factory,
        "_get_model_runtime_configs",
        lambda *_: (None, None),
    )
    return manager


@pytest.fixture
def chat_manager(tmp_path):
    return ChatManager(repo=JsonChatRepository(tmp_path / "chats.json"))


async def _create_chat(
    manager: ChatManager,
    chat_id: str,
    **overrides,
) -> ChatSpec:
    spec = ChatSpec(
        id=chat_id,
        session_id=f"session-{chat_id}",
        user_id="user-1",
        channel="console",
        **overrides,
    )
    await manager.create_chat(spec)
    return spec


def _owner(chat_manager: ChatManager):
    async def build_inputs(**kwargs):
        del kwargs
        return SimpleNamespace(agent_config=SimpleNamespace(id="agent-a"))

    async def start_resources(*, request, **kwargs):
        del kwargs
        chat_id = (getattr(request, "channel_meta", None) or {}).get("chat_id")
        chat = await chat_manager.get_chat(chat_id) if chat_id else None
        return SimpleNamespace(chat=chat), None

    async def finalize(*, inputs, **kwargs):
        del kwargs
        return inputs.prepared_model_config

    return SimpleNamespace(
        tenant_id="tenant-a",
        _chat_manager=chat_manager,
        _build_query_runtime_inputs=build_inputs,
        _start_query_runtime_resources=start_resources,
        _finalize_query_runtime=finalize,
        _cleanup_query_runtime_mcp_clients=AsyncMock(),
    )


async def _prepare(owner, chat_id: str):
    result = await prepare_query_runtime(
        owner,
        request=AgentRequest(
            input=[],
            session_id="session-1",
            channel_meta={"source_id": "source-a", "chat_id": chat_id},
        ),
        msgs=[],
        query="hello",
        preflight=_QueryPreflight(),
    )
    return result.runtime


def _settings(
    enable_thinking: bool | None,
    reasoning_effort: str | None,
) -> ChatModelThinkingSettings:
    return ChatModelThinkingSettings(
        enable_thinking=enable_thinking,
        reasoning_effort=reasoning_effort,
    )


@pytest.mark.asyncio
async def test_first_request_initializes_chat_thinking_once(
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")

    first = await _prepare(_owner(chat_manager), "chat-a")
    assert first.chat_thinking_settings == _settings(True, "high")
    saved = await chat_manager.get_chat("chat-a")
    assert len(saved.model_thinking_settings) == 1
    entry = saved.model_thinking_settings[0]
    assert (entry.provider_id, entry.model) == ("normal", "chat")
    assert (entry.enable_thinking, entry.reasoning_effort) == (
        True,
        "high",
    )

    manager.custom_providers["normal"].update_model_config(
        "chat",
        {
            "supports_enable_thinking": False,
            "default_enable_thinking": False,
            "default_reasoning_effort": "low",
        },
    )
    second = await _prepare(_owner(chat_manager), "chat-a")
    assert second.chat_thinking_settings == _settings(True, "high")
    assert (
        len((await chat_manager.get_chat("chat-a")).model_thinking_settings)
        == 1
    )

    await _create_chat(chat_manager, "chat-b")
    fresh = await _prepare(_owner(chat_manager), "chat-b")
    assert fresh.chat_thinking_settings == _settings(False, "low")


@pytest.mark.asyncio
async def test_thinking_settings_are_isolated_per_chat_and_model(
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    await _create_chat(chat_manager, "chat-b")
    owner = _owner(chat_manager)
    await _prepare(owner, "chat-a")
    await _prepare(owner, "chat-b")

    await chat_manager.set_chat_model_thinking_settings(
        "chat-a",
        "normal",
        "chat",
        _settings(False, "low"),
    )
    a_default = await _prepare(owner, "chat-a")
    b_default = await _prepare(owner, "chat-b")
    assert a_default.chat_thinking_settings == _settings(False, "low")
    assert b_default.chat_thinking_settings == _settings(True, "high")

    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )
    a_alt_default = await _prepare(owner, "chat-a")
    assert a_alt_default.chat_thinking_settings == _settings(False, "low")
    await chat_manager.set_chat_model_thinking_settings(
        "chat-a",
        "alt",
        "alt-chat",
        _settings(True, "high"),
    )
    a_alt_changed = await _prepare(owner, "chat-a")
    assert a_alt_changed.chat_thinking_settings == _settings(True, "high")

    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="normal", model="chat"),
    )
    back = await _prepare(owner, "chat-a")
    assert back.chat_thinking_settings == _settings(False, "low")
    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )
    alt_again = await _prepare(owner, "chat-a")
    assert alt_again.chat_thinking_settings == _settings(True, "high")
    b_again = await _prepare(owner, "chat-b")
    assert b_again.chat_thinking_settings == _settings(True, "high")

    reloaded = ChatManager(repo=JsonChatRepository(chat_manager._repo.path))
    saved_a = await reloaded.get_chat("chat-a")
    saved_b = await reloaded.get_chat("chat-b")
    assert {
        (
            entry.provider_id,
            entry.model,
            entry.enable_thinking,
            entry.reasoning_effort,
        )
        for entry in saved_a.model_thinking_settings
    } == {
        ("normal", "chat", False, "low"),
        ("alt", "alt-chat", True, "high"),
    }
    assert [
        (
            entry.provider_id,
            entry.model,
            entry.enable_thinking,
            entry.reasoning_effort,
        )
        for entry in saved_b.model_thinking_settings
    ] == [("normal", "chat", True, "high")]


@pytest.mark.asyncio
async def test_mismatched_saved_settings_are_sent_and_failure_keeps_them(
    manager,
    chat_manager,
    monkeypatch,
):
    await _create_chat(chat_manager, "chat-a")
    owner = _owner(chat_manager)
    await _prepare(owner, "chat-a")
    manager.custom_providers["normal"].update_model_config(
        "chat",
        {
            "supports_enable_thinking": False,
            "enable_thinking": False,
            "supported_reasoning_efforts": ["low"],
            "default_reasoning_effort": "low",
        },
    )
    prepared = await _prepare(owner, "chat-a")
    assert prepared.chat_thinking_settings == _settings(True, "high")

    captured: list[dict] = []

    class _FailingModel(ChatModelBase):
        def __init__(self) -> None:
            super().__init__(model_name="failing", stream=False)

        async def __call__(self, messages, **kwargs):
            del messages, kwargs
            error = ValueError(
                "model rejected unsupported reasoning_effort high",
            )
            error.status_code = 400
            raise error

    def get_instance(self, model_id, generation_kwargs=None):
        del model_id
        captured.append(generation_kwargs or {})
        return _FailingModel()

    monkeypatch.setattr(
        OpenAIProvider,
        "get_chat_model_instance",
        get_instance,
    )
    model, _ = model_factory.create_model_and_formatter(
        prepared_model_config=prepared,
    )
    with pytest.raises(Exception) as exc_info:
        await model(
            [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
        )

    assert captured[0]["temperature"] == 0.25
    assert captured[0]["max_tokens"] == 2048
    assert captured[0]["extra_body"]["chat_template_kwargs"] == {
        "enable_thinking": True,
        "reasoning_effort": "high",
    }
    runner = AgentRunner(agent_id="test-agent")
    runner.session = SimpleNamespace(mutate_session_state=AsyncMock())
    request = SimpleNamespace(
        channel="console",
        session_id="session-1",
        user_id="user-1",
    )
    with pytest.raises(Exception) as visible:
        await runner._raise_console_model_call_failed_if_needed(
            request=request,
            exc=exc_info.value,
            trace_id=None,
        )
    assert getattr(visible.value, "code", None) == MODEL_CALL_FAILED_CODE
    assert "reasoning_effort high" in str(visible.value)
    saved = await chat_manager.get_chat("chat-a")
    entry = saved.model_thinking_settings[0]
    assert (entry.enable_thinking, entry.reasoning_effort) == (True, "high")


@pytest.mark.asyncio
async def test_expert_and_non_chat_model_paths_ignore_chat_thinking(
    manager,
    chat_manager,
    monkeypatch,
):
    await _create_chat(chat_manager, "chat-a")
    owner = _owner(chat_manager)
    await _prepare(owner, "chat-a")
    await chat_manager.set_chat_model_thinking_settings(
        "chat-a",
        "normal",
        "chat",
        _settings(False, "low"),
    )
    normal_prepared = await _prepare(owner, "chat-a")
    assert normal_prepared.chat_thinking_settings == _settings(False, "low")

    expert_slot = ModelSlotConfig(provider_id="normal", model="chat")
    owner._get_expert_main_execution = lambda _request: SimpleNamespace(
        prepared=SimpleNamespace(model_slot=expert_slot),
    )
    expert_prepared = await _prepare(owner, "chat-a")
    assert expert_prepared.chat_thinking_settings is None

    non_chat_prepared = await model_factory.prepare_model_config_async(
        agent_id="agent-a",
        tenant_id="tenant-a",
        manager=manager,
        model_slot_override=expert_slot,
    )
    captured: list[dict] = []

    class _Model(ChatModelBase):
        def __init__(self) -> None:
            super().__init__(model_name="model", stream=False)

        async def __call__(self, messages, **kwargs):
            del messages, kwargs
            return ChatResponse(
                content=[{"type": "text", "text": "ok"}],
                usage=ChatUsage(input_tokens=1, output_tokens=1, time=0.0),
            )

    def get_instance(self, model_id, generation_kwargs=None):
        del model_id
        captured.append(generation_kwargs or {})
        return _Model()

    monkeypatch.setattr(
        OpenAIProvider,
        "get_chat_model_instance",
        get_instance,
    )
    for prepared in (expert_prepared, non_chat_prepared):
        model, _ = model_factory.create_model_and_formatter(
            prepared_model_config=prepared,
        )
        await model(
            [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
        )
    for kwargs in captured:
        assert kwargs["extra_body"]["chat_template_kwargs"] == {
            "enable_thinking": True,
            "reasoning_effort": "high",
        }


def _api_app(
    monkeypatch,
    chat_manager: ChatManager,
    providers,
    *,
    user_id: str | None = "user-1",
    source_id: str | None = "source-a",
    agent_id: str | None = "agent-a",
) -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def _identity(request, call_next):
        if user_id is not None:
            request.state.user_id = user_id
        if source_id is not None:
            request.state.source_id = source_id
        if agent_id is not None:
            request.state.agent_id = agent_id
        return await call_next(request)

    app.include_router(chat_api.router)

    async def _get_manager():
        return chat_manager

    app.dependency_overrides[chat_api.get_chat_manager] = _get_manager
    monkeypatch.setattr(
        chat_api,
        "_request_provider_manager",
        AsyncMock(return_value=providers),
    )
    return app


@pytest.mark.asyncio
async def test_thinking_settings_api_defaults_partial_save_and_refresh(
    monkeypatch,
    manager,
    chat_manager,
):
    await _create_chat(
        chat_manager,
        "chat-a",
        meta={"source_id": "source-a", "agent_id": "agent-a"},
    )
    app = _api_app(monkeypatch, chat_manager, manager)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        initial = await client.get(
            "/chats/chat-a/model-thinking-settings",
            params={"provider_id": "normal", "model": "chat"},
        )
        assert initial.status_code == 200
        assert initial.json()["saved"] is False
        assert initial.json()["settings"] == {
            "enable_thinking": True,
            "reasoning_effort": "high",
        }
        assert (
            await chat_manager.get_chat("chat-a")
        ).model_thinking_settings == []

        effort = await client.put(
            "/chats/chat-a/model-thinking-settings",
            json={
                "provider_id": "normal",
                "model": "chat",
                "reasoning_effort": "low",
            },
        )
        assert effort.status_code == 200
        assert effort.json()["saved"] is True
        assert effort.json()["settings"] == {
            "enable_thinking": True,
            "reasoning_effort": "low",
        }
        switched = await client.put(
            "/chats/chat-a/model-thinking-settings",
            json={
                "provider_id": "normal",
                "model": "chat",
                "enable_thinking": False,
            },
        )
        assert switched.status_code == 200
        assert switched.json()["settings"] == {
            "enable_thinking": False,
            "reasoning_effort": "low",
        }

    manager.custom_providers["normal"].update_model_config(
        "chat",
        {"enable_thinking": True, "default_reasoning_effort": "high"},
    )
    app = _api_app(monkeypatch, chat_manager, manager)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        recovered = await client.get(
            "/chats/chat-a/model-thinking-settings",
            params={"provider_id": "normal", "model": "chat"},
        )
    assert recovered.json()["saved"] is True
    assert recovered.json()["settings"] == {
        "enable_thinking": False,
        "reasoning_effort": "low",
    }
    manager.custom_providers["normal"].update_model_config(
        "chat",
        {"supported_reasoning_efforts": ["low"]},
    )
    assert (await chat_manager.get_chat("chat-a")).model_thinking_settings[
        0
    ].reasoning_effort == "low"


@pytest.mark.asyncio
async def test_thinking_settings_api_authorization_and_validation(
    monkeypatch,
    manager,
    chat_manager,
):
    await _create_chat(
        chat_manager,
        "chat-a",
        meta={"source_id": "source-a", "agent_id": "agent-a"},
    )
    params = {"provider_id": "normal", "model": "chat"}
    body = {
        "provider_id": "normal",
        "model": "chat",
        "reasoning_effort": "low",
    }
    for overrides in (
        {"user_id": "other-user"},
        {"source_id": "other-source"},
        {"agent_id": "other-agent"},
    ):
        app = _api_app(monkeypatch, chat_manager, manager, **overrides)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            response = await client.put(
                "/chats/chat-a/model-thinking-settings",
                json=body,
            )
            read = await client.get(
                "/chats/chat-a/model-thinking-settings",
                params=params,
            )
        assert response.status_code == 404
        assert read.status_code == 404
        assert (
            await chat_manager.get_chat("chat-a")
        ).model_thinking_settings == []

    app = _api_app(monkeypatch, chat_manager, manager)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        for invalid in (
            {"provider_id": "missing", "model": "chat"},
            {"provider_id": "normal", "model": "missing"},
        ):
            response = await client.put(
                "/chats/chat-a/model-thinking-settings",
                json={**body, **invalid},
            )
            assert response.status_code == 400
            read = await client.get(
                "/chats/chat-a/model-thinking-settings",
                params=invalid,
            )
            assert read.status_code == 400
    assert (
        await chat_manager.get_chat("chat-a")
    ).model_thinking_settings == []

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        for entries in (
            [
                {
                    "provider_id": "ghost",
                    "model": "missing",
                    "enable_thinking": True,
                    "reasoning_effort": "high",
                },
            ],
            [
                {
                    "provider_id": "normal",
                    "model": "chat",
                    "enable_thinking": True,
                    "reasoning_effort": "high",
                },
                {
                    "provider_id": "normal",
                    "model": "chat",
                    "enable_thinking": False,
                    "reasoning_effort": "low",
                },
            ],
        ):
            response = await client.put(
                "/chats/chat-a",
                json={"model_thinking_settings": entries},
            )
            assert response.status_code == 400
    assert (
        await chat_manager.get_chat("chat-a")
    ).model_thinking_settings == []


@pytest.mark.asyncio
async def test_concurrent_partial_thinking_updates_merge_under_lock(
    monkeypatch,
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    await chat_manager.set_chat_model_thinking_settings(
        "chat-a",
        "normal",
        "chat",
        _settings(True, "high"),
    )
    repo = chat_manager._repo
    original = repo.update_chat_model_thinking_settings
    entered = asyncio.Event()
    release = asyncio.Event()
    calls: list[dict] = []

    async def gated(
        chat_id,
        provider_id,
        model,
        updates,
        defaults,
    ):
        calls.append(dict(updates))
        if "enable_thinking" in updates:
            entered.set()
            await release.wait()
        return await original(
            chat_id,
            provider_id,
            model,
            updates,
            defaults,
        )

    monkeypatch.setattr(
        repo,
        "update_chat_model_thinking_settings",
        gated,
    )
    app = _api_app(monkeypatch, chat_manager, manager)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        first = asyncio.create_task(
            client.put(
                "/chats/chat-a/model-thinking-settings",
                json={
                    "provider_id": "normal",
                    "model": "chat",
                    "enable_thinking": False,
                },
            ),
        )
        await asyncio.wait_for(entered.wait(), timeout=5)
        second = asyncio.create_task(
            client.put(
                "/chats/chat-a/model-thinking-settings",
                json={
                    "provider_id": "normal",
                    "model": "chat",
                    "reasoning_effort": "low",
                },
            ),
        )
        await asyncio.sleep(0.05)
        release.set()
        first_response, second_response = await asyncio.wait_for(
            asyncio.gather(first, second),
            timeout=5,
        )

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert calls == [
        {"enable_thinking": False},
        {"reasoning_effort": "low"},
    ]
    saved = await chat_manager.get_chat("chat-a")
    entry = saved.model_thinking_settings[0]
    assert (entry.enable_thinking, entry.reasoning_effort) == (False, "low")


@pytest.mark.asyncio
async def test_stale_generic_chat_update_preserves_thinking_settings(
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    stale = await chat_manager.get_chat("chat-a")
    await chat_manager.set_chat_model_thinking_settings(
        "chat-a",
        "normal",
        "chat",
        _settings(False, "low"),
    )
    stale.name = "renamed"
    await chat_manager.update_chat(stale)
    saved = await chat_manager.get_chat("chat-a")
    assert saved.name == "renamed"
    entry = saved.model_thinking_settings[0]
    assert (entry.enable_thinking, entry.reasoning_effort) == (False, "low")


@pytest.mark.asyncio
async def test_stale_generic_chat_update_does_not_restore_cleared_thinking_settings(
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    await chat_manager.set_chat_model_thinking_settings(
        "chat-a",
        "normal",
        "chat",
        _settings(False, "low"),
    )
    stale = await chat_manager.get_chat("chat-a")
    current = await chat_manager.get_chat("chat-a")
    current.model_thinking_settings = []
    await chat_manager.update_chat(
        current,
        expected_chat=await chat_manager.get_chat("chat-a"),
    )

    stale.name = "renamed"
    await chat_manager.update_chat(stale)

    saved = await chat_manager.get_chat("chat-a")
    assert saved.name == "renamed"
    assert saved.model_thinking_settings == []


def test_default_thinking_settings_helpers():
    assert default_chat_thinking_settings(None) == _settings(None, None)
    config = ModelRuntimeConfig(
        supports_enable_thinking=False,
        enable_thinking=True,
        supported_reasoning_efforts=["low", "high"],
        default_reasoning_effort="low",
        reasoning_effort="high",
    )
    assert default_chat_thinking_settings(config) == _settings(None, "low")
    config.default_enable_thinking = True
    assert default_chat_thinking_settings(config) == _settings(True, "low")
    config.default_enable_thinking = False
    assert default_chat_thinking_settings(config) == _settings(False, "low")
    config.default_enable_thinking = None
    config.default_reasoning_effort = None
    config.supported_reasoning_efforts = ["high"]
    assert default_chat_thinking_settings(config) == _settings(None, "high")
    config.reasoning_effort = "low"
    assert default_chat_thinking_settings(config) == _settings(None, None)
    config.reasoning_effort = None
    assert default_chat_thinking_settings(config) == _settings(None, None)
    config.supported_reasoning_efforts = []
    assert default_chat_thinking_settings(config) == _settings(None, None)


def test_sql_thinking_settings_reject_corrupt_entries_without_dropping_valid_ones():
    entry = {
        "provider_id": "normal",
        "model": "chat",
        "enable_thinking": True,
        "reasoning_effort": "low",
    }
    with pytest.raises(
        IntegrityError,
        match="Chat thinking settings are invalid",
    ):
        MySQLMetadataRepository._thinking_entries_from_extended(
            {
                CHAT_MODEL_THINKING_SETTINGS_META_KEY: [
                    entry,
                    {"provider_id": "broken"},
                ],
            },
        )


@pytest.mark.asyncio
async def test_thinking_settings_api_maps_corrupt_storage_to_diagnostic_http_error():
    class BrokenManager:
        async def update_chat_model_thinking_settings(self, *args):
            raise IntegrityError("corrupt metadata")

    with pytest.raises(chat_api.HTTPException) as error:
        await chat_api._apply_chat_model_thinking_settings(
            BrokenManager(),
            "chat-a",
            "normal",
            "chat",
            {"enable_thinking": True},
            _settings(True, "high"),
        )

    assert error.value.status_code == 500
    assert error.value.detail == "Stored Chat thinking settings are invalid"


@pytest.mark.asyncio
async def test_sql_thinking_settings_preserve_other_extended_metadata():
    @asynccontextmanager
    async def transaction():
        yield

    db = SimpleNamespace(transaction=transaction, execute=AsyncMock())
    repo = MySQLMetadataRepository(
        db,
        WorkspaceScope("t", "s", "a", service_unit_id="svc"),
    )
    repo._assert_writes_allowed = AsyncMock()
    repo._locked_chat = AsyncMock(
        return_value=(
            {},
            {
                "id": 8,
                "extended_metadata_text": json.dumps(
                    {
                        "keep": "value",
                        CHAT_MODEL_THINKING_SETTINGS_META_KEY: [
                            {
                                "provider_id": "normal",
                                "model": "chat",
                                "enable_thinking": True,
                                "reasoning_effort": "high",
                            },
                        ],
                    },
                ),
            },
        ),
    )
    repo.get_chat = AsyncMock(
        return_value=ChatSpec(
            id="chat-a",
            session_id="session-a",
            user_id="user-1",
            channel="console",
        ),
    )

    saved_entry = await repo.ensure_chat_model_thinking_settings(
        "chat-a",
        "normal",
        "chat",
        _settings(False, "low"),
    )
    assert (saved_entry.enable_thinking, saved_entry.reasoning_effort) == (
        True,
        "high",
    )
    db.execute.assert_not_awaited()

    await repo.set_chat_model_thinking_settings(
        "chat-a",
        "normal",
        "chat",
        _settings(False, "low"),
    )
    _sql, params = db.execute.await_args.args
    payload = json.loads(params[0])
    assert payload["keep"] == "value"
    assert payload[CHAT_MODEL_THINKING_SETTINGS_META_KEY] == [
        {
            "provider_id": "normal",
            "model": "chat",
            "enable_thinking": False,
            "reasoning_effort": "low",
        },
    ]
