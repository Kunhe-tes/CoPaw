# -*- coding: utf-8 -*-
"""Console Chat scoped main-agent model selection behavior."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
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
from swe.app.conversation_storage.identity import WorkspaceScope
from swe.app.conversation_storage import (
    metadata_repository as metadata_repository_module,
)
from swe.app.conversation_storage.metadata_repository import (
    MySQLMetadataRepository,
)
from swe.app.runner import api as chat_api
from swe.app.runner.chat_model_selection import (
    CHAT_MODEL_UNAVAILABLE_CODE,
    ChatModelUnavailableError,
    provider_connection_configured,
)
from swe.app.runner.manager import ChatManager
from swe.app.runner.model_call_error_detail import (
    ModelCallFailureKind,
    extract_model_call_failure_detail,
)
from swe.app.runner.models import (
    CHAT_MODEL_SELECTION_META_KEY,
    CHAT_MODEL_THINKING_SETTINGS_META_KEY,
    ChatModelSelection,
    ChatModelThinkingSettingsEntry,
    ChatSpec,
)
from swe.app.runner.query_contracts import _QueryPreflight
from swe.app.runner.query_runtime import prepare_query_runtime
from swe.app.runner.repo.json_repo import JsonChatRepository
from swe.providers import provider_manager as provider_manager_module
from swe.providers.models import ModelSlotConfig
from swe.providers.openai_provider import OpenAIProvider
from swe.providers.provider_manager import ProviderManager


def _provider(
    provider_id: str,
    model_ids: list[str],
    **overrides,
) -> OpenAIProvider:
    data = {
        "id": provider_id,
        "name": provider_id,
        "is_custom": True,
        "api_key": "stored-key",
        "base_url": f"https://{provider_id}.invalid/v1",
        "models": [
            {"id": model_id, "name": model_id} for model_id in model_ids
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
    normal = _provider("normal", ["chat", "other"])
    alt = _provider("alt", ["alt-chat"])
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
    repo = JsonChatRepository(tmp_path / "chats.json")
    return ChatManager(repo=repo)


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
        _build_query_runtime_inputs=build_inputs,
        _start_query_runtime_resources=start_resources,
        _finalize_query_runtime=finalize,
        _cleanup_query_runtime_mcp_clients=AsyncMock(),
    )


async def _prepare(owner, chat_id: str | None):
    meta = {"source_id": "source-a"}
    if chat_id is not None:
        meta["chat_id"] = chat_id
    result = await prepare_query_runtime(
        owner,
        request=AgentRequest(
            input=[],
            session_id="session-1",
            channel_meta=meta,
        ),
        msgs=[],
        query="hello",
        preflight=_QueryPreflight(),
    )
    return result.runtime


@pytest.mark.asyncio
async def test_chat_selection_is_isolated_and_follows_tenant_default_until_chosen(
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    await _create_chat(chat_manager, "chat-b")
    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )
    owner = _owner(chat_manager)

    selected = await _prepare(owner, "chat-a")
    following = await _prepare(owner, "chat-b")
    assert (selected.model_slot.provider_id, selected.model_slot.model) == (
        "alt",
        "alt-chat",
    )
    assert (following.model_slot.provider_id, following.model_slot.model) == (
        "normal",
        "chat",
    )

    manager.active_model = ModelSlotConfig(provider_id="normal", model="other")
    manager.save_active_model(manager.active_model)
    still_selected = await _prepare(owner, "chat-a")
    following_new_default = await _prepare(owner, "chat-b")
    assert still_selected.model_slot.model == "alt-chat"
    assert (
        following_new_default.model_slot.provider_id,
        following_new_default.model_slot.model,
    ) == ("normal", "other")

    reloaded = ChatManager(repo=JsonChatRepository(chat_manager._repo.path))
    assert (await reloaded.get_chat("chat-a")).model_selection == (
        ChatModelSelection(provider_id="alt", model="alt-chat")
    )
    assert (await reloaded.get_chat("chat-b")).model_selection is None


@pytest.mark.asyncio
async def test_choosing_current_tenant_default_pins_the_chat(
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="normal", model="chat"),
    )
    manager.active_model = ModelSlotConfig(provider_id="normal", model="other")
    manager.save_active_model(manager.active_model)

    prepared = await _prepare(_owner(chat_manager), "chat-a")
    assert (prepared.model_slot.provider_id, prepared.model_slot.model) == (
        "normal",
        "chat",
    )


@pytest.mark.asyncio
async def test_explicit_chat_selection_does_not_require_tenant_default(
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )
    manager.active_model = None

    prepared = await _prepare(_owner(chat_manager), "chat-a")
    assert (prepared.model_slot.provider_id, prepared.model_slot.model) == (
        "alt",
        "alt-chat",
    )


@pytest.mark.asyncio
async def test_expert_and_cron_model_choices_are_not_overridden_by_chat(
    manager,
    chat_manager,
):
    from swe.app.crons.model_slot_context import bind_model_slot_override

    await _create_chat(chat_manager, "chat-a")
    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )
    expert_slot = ModelSlotConfig(provider_id="normal", model="other")
    owner = _owner(chat_manager)
    owner._get_expert_main_execution = lambda _request: SimpleNamespace(
        prepared=SimpleNamespace(model_slot=expert_slot),
    )
    expert = await _prepare(owner, "chat-a")
    assert (expert.model_slot.provider_id, expert.model_slot.model) == (
        "normal",
        "other",
    )

    owner._get_expert_main_execution = lambda _request: None
    with bind_model_slot_override(expert_slot):
        cron = await _prepare(owner, "chat-a")
    assert (cron.model_slot.provider_id, cron.model_slot.model) == (
        "normal",
        "other",
    )


@pytest.mark.asyncio
async def test_unavailable_selected_model_fails_without_default_fallback(
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )
    del manager.custom_providers["alt"]

    with pytest.raises(ChatModelUnavailableError) as exc_info:
        await _prepare(_owner(chat_manager), "chat-a")
    error = exc_info.value
    assert error.code == CHAT_MODEL_UNAVAILABLE_CODE
    assert "switch" in str(error).lower()
    assert manager.get_active_model() == ModelSlotConfig(
        provider_id="normal",
        model="chat",
    )
    detail = extract_model_call_failure_detail(error)
    assert detail is not None
    assert detail.kind == ModelCallFailureKind.CHAT_MODEL_UNAVAILABLE
    assert "switch" in detail.message.lower()


@pytest.mark.asyncio
async def test_unconfigured_provider_connection_is_rejected(
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )
    manager.custom_providers["alt"].base_url = ""

    with pytest.raises(ChatModelUnavailableError):
        await _prepare(_owner(chat_manager), "chat-a")


class _DeterministicChatModel(ChatModelBase):
    def __init__(self, reply: str) -> None:
        super().__init__(model_name="deterministic", stream=False)
        self.reply = reply
        self.calls: list[list[dict]] = []

    async def __call__(self, messages, **kwargs):
        del kwargs
        self.calls.append(messages)
        return ChatResponse(
            content=[{"type": "text", "text": self.reply}],
            usage=ChatUsage(input_tokens=1, output_tokens=1, time=0.0),
        )


@pytest.mark.asyncio
async def test_console_chat_request_invokes_selected_model_with_full_history(
    manager,
    chat_manager,
    monkeypatch,
):
    await _create_chat(chat_manager, "chat-a")
    default_model = _DeterministicChatModel("default reply")
    selected_model = _DeterministicChatModel("selected reply")
    routes = {
        ("normal", "chat"): default_model,
        ("alt", "alt-chat"): selected_model,
    }
    invoked: list[tuple[str, str]] = []

    def get_instance(self, model_id, generation_kwargs=None):
        del generation_kwargs
        invoked.append((self.id, model_id))
        return routes[(self.id, model_id)]

    monkeypatch.setattr(
        OpenAIProvider,
        "get_chat_model_instance",
        get_instance,
    )
    owner = _owner(chat_manager)

    first_prepared = await _prepare(owner, "chat-a")
    first_model, _ = model_factory.create_model_and_formatter(
        prepared_model_config=first_prepared,
    )
    first_response = await first_model(
        [{"role": "user", "content": [{"type": "text", "text": "turn one"}]}],
    )
    assert first_response.content[0]["text"] == "default reply"
    assert invoked[-1] == ("normal", "chat")

    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )
    second_prepared = await _prepare(owner, "chat-a")
    second_model, _ = model_factory.create_model_and_formatter(
        prepared_model_config=second_prepared,
    )
    history = [
        {"role": "user", "content": [{"type": "text", "text": "turn one"}]},
        {"role": "assistant", "content": "default reply"},
        {"role": "user", "content": [{"type": "text", "text": "turn two"}]},
    ]
    second_response = await second_model(history)
    assert second_response.content[0]["text"] == "selected reply"
    assert invoked[-1] == ("alt", "alt-chat")
    assert selected_model.calls[-1] == history


@pytest.mark.asyncio
async def test_switching_chat_model_keeps_chat_identity_and_history(
    manager,
    chat_manager,
    tmp_path,
):
    from swe.app.runner.session import SafeJSONSession

    await _create_chat(chat_manager, "chat-a")
    session = SafeJSONSession(save_dir=str(tmp_path))
    async with session.execution(
        "session-chat-a",
        user_id="user-1",
    ) as execution:
        await execution.commit_state(
            {"messages": [{"role": "user", "content": "first turn"}]},
        )
    before = await chat_manager.get_chat("chat-a")

    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )
    after = await chat_manager.get_chat("chat-a")
    assert after.session_id == before.session_id
    assert after.id == before.id
    assert (
        await _prepare(_owner(chat_manager), "chat-a")
    ).model_slot.model == "alt-chat"
    async with session.execution(
        "session-chat-a",
        user_id="user-1",
    ) as execution:
        state = await execution.read_state()
    assert state["messages"] == [{"role": "user", "content": "first turn"}]


@pytest.mark.asyncio
async def test_generic_chat_update_can_pin_an_unselected_chat(
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    spec = await chat_manager.get_chat("chat-a")
    spec.model_selection = ChatModelSelection(
        provider_id="alt",
        model="alt-chat",
    )
    await chat_manager.update_chat(spec)

    saved = await chat_manager.get_chat("chat-a")
    assert saved.model_selection == ChatModelSelection(
        provider_id="alt",
        model="alt-chat",
    )


@pytest.mark.asyncio
async def test_stale_chat_write_during_generation_keeps_new_selection(
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    stale = await chat_manager.get_chat("chat-a")
    await chat_manager.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )

    stale.name = "updated during generation"
    await chat_manager.update_chat(stale)

    saved = await chat_manager.get_chat("chat-a")
    assert saved.name == "updated during generation"
    assert saved.model_selection == ChatModelSelection(
        provider_id="alt",
        model="alt-chat",
    )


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
async def test_model_selection_api_enforces_chat_edit_authorization(
    monkeypatch,
    manager,
    chat_manager,
):
    await _create_chat(
        chat_manager,
        "chat-a",
        meta={"source_id": "source-a", "agent_id": "agent-a"},
    )
    selection = {"provider_id": "alt", "model": "alt-chat"}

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
                "/chats/chat-a/model-selection",
                json=selection,
            )
            read = await client.get("/chats/chat-a/model-selection")
        assert response.status_code == 404
        assert read.status_code == 404
        assert (await chat_manager.get_chat("chat-a")).model_selection is None

    app = _api_app(monkeypatch, chat_manager, manager)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        response = await client.put(
            "/chats/chat-a/model-selection",
            json=selection,
        )
        read = await client.get("/chats/chat-a/model-selection")
    assert response.status_code == 200
    assert response.json()["model_selection"] == selection
    assert read.json()["model_selection"] == selection

    app = _api_app(monkeypatch, chat_manager, manager)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        cleared = await client.put(
            "/chats/chat-a",
            json={"model_selection": None},
        )
    assert cleared.status_code == 400
    assert (
        await chat_manager.get_chat("chat-a")
    ).model_selection == ChatModelSelection(**selection)


@pytest.mark.asyncio
async def test_model_selection_rejects_unregistered_or_unconfigured_models(
    monkeypatch,
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    manager.custom_providers["broken"] = _provider(
        "broken",
        ["broken-model"],
        is_custom=False,
        api_key="",
    )
    manager.custom_providers["custom-no-url"] = _provider(
        "custom-no-url",
        ["url-model"],
        base_url="",
    )
    monkeypatch.setattr(
        chat_api,
        "_request_provider_manager",
        AsyncMock(return_value=manager),
    )
    app = _api_app(monkeypatch, chat_manager, manager)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        for selection in (
            {"provider_id": "missing", "model": "chat"},
            {"provider_id": "normal", "model": "missing"},
            {"provider_id": "broken", "model": "broken-model"},
            {"provider_id": "custom-no-url", "model": "url-model"},
        ):
            response = await client.put(
                "/chats/chat-a/model-selection",
                json=selection,
            )
            assert response.status_code == 400
            assert (
                await chat_manager.get_chat("chat-a")
            ).model_selection is None


@pytest.mark.asyncio
async def test_generic_chat_update_selection_does_not_use_version_conflict(
    monkeypatch,
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")

    app = _api_app(monkeypatch, chat_manager, manager)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        response = await client.put(
            "/chats/chat-a",
            json={
                "model_selection": {"provider_id": "alt", "model": "alt-chat"},
            },
        )
        assert response.status_code == 200
        assert response.json()["model_selection"] == {
            "provider_id": "alt",
            "model": "alt-chat",
        }
        name_response = await client.put(
            "/chats/chat-a",
            json={"name": "keep me"},
        )
        assert name_response.status_code == 200
        second = await client.put(
            "/chats/chat-a",
            json={
                "model_selection": {"provider_id": "normal", "model": "chat"},
            },
        )
        assert second.status_code == 200
        assert second.json()["name"] == "keep me"
        assert second.json()["model_selection"] == {
            "provider_id": "normal",
            "model": "chat",
        }
        combined = await client.put(
            "/chats/chat-a",
            json={
                "name": "renamed",
                "model_selection": {
                    "provider_id": "alt",
                    "model": "alt-chat",
                },
            },
        )
        assert combined.status_code == 200
        assert combined.json()["name"] == "renamed"
        assert combined.json()["model_selection"] == {
            "provider_id": "alt",
            "model": "alt-chat",
        }


@pytest.mark.asyncio
async def test_concurrent_model_selections_apply_in_arrival_order(
    monkeypatch,
    manager,
    chat_manager,
):
    await _create_chat(chat_manager, "chat-a")
    repo = chat_manager._repo
    original = repo.set_chat_model_selection
    first_entered = asyncio.Event()
    release_first = asyncio.Event()
    calls: list[str] = []

    async def gated_set(chat_id, selection):
        calls.append(selection.model)
        if selection.model == "chat":
            first_entered.set()
            await release_first.wait()
        return await original(chat_id, selection)

    monkeypatch.setattr(repo, "set_chat_model_selection", gated_set)
    app = _api_app(monkeypatch, chat_manager, manager)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        first = asyncio.create_task(
            client.put(
                "/chats/chat-a/model-selection",
                json={"provider_id": "normal", "model": "chat"},
            ),
        )
        await asyncio.wait_for(first_entered.wait(), timeout=5)
        second = asyncio.create_task(
            client.put(
                "/chats/chat-a/model-selection",
                json={"provider_id": "alt", "model": "alt-chat"},
            ),
        )
        await asyncio.sleep(0.05)
        release_first.set()
        first_response, second_response = await asyncio.wait_for(
            asyncio.gather(first, second),
            timeout=5,
        )

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert calls == ["chat", "alt-chat"]
    saved = await chat_manager.get_chat("chat-a")
    assert saved.model_selection == ChatModelSelection(
        provider_id="alt",
        model="alt-chat",
    )


def test_provider_connection_eligibility_matches_selector_rules():
    assert provider_connection_configured(
        _provider("custom", ["m"]),
    )
    assert not provider_connection_configured(
        _provider("custom", ["m"], base_url=""),
    )
    assert not provider_connection_configured(
        _provider("builtin", ["m"], is_custom=False, api_key=""),
    )
    public = _provider(
        "public",
        ["m"],
        is_custom=False,
        require_api_key=False,
        api_key="",
        base_url="https://public.invalid/v1",
    )
    assert provider_connection_configured(public)
    public.base_url = ""
    assert not provider_connection_configured(public)


@pytest.mark.asyncio
async def test_sql_model_selection_preserves_extended_metadata():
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
                "extended_metadata_text": json.dumps({"keep": "value"}),
            },
        ),
    )
    repo.get_chat = AsyncMock(
        return_value=ChatSpec(
            id="chat-a",
            session_id="session-a",
            user_id="user-1",
            channel="console",
            model_selection=ChatModelSelection(
                provider_id="alt",
                model="alt-chat",
            ),
        ),
    )

    selected = await repo.set_chat_model_selection(
        "chat-a",
        ChatModelSelection(provider_id="alt", model="alt-chat"),
    )

    assert selected.model_selection == ChatModelSelection(
        provider_id="alt",
        model="alt-chat",
    )
    _sql, params = db.execute.await_args.args
    payload = json.loads(params[0])
    assert payload == {
        "keep": "value",
        CHAT_MODEL_SELECTION_META_KEY: {
            "provider_id": "alt",
            "model": "alt-chat",
        },
    }


def test_sql_spec_reads_and_hides_model_selection_metadata():
    repo = object.__new__(MySQLMetadataRepository)
    row = {
        "external_chat_key": b"chat-a",
        "external_session_key": b"session-a",
        "user_key": b"user-1",
        "channel_key": b"console",
        "title": "chat",
        "metadata_text": "{}",
        "extended_metadata_text": json.dumps(
            {
                CHAT_MODEL_SELECTION_META_KEY: {
                    "provider_id": "alt",
                    "model": "alt-chat",
                },
            },
        ),
        "expert_binding_revision": 0,
        "expert_id": None,
        "status": "idle",
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }
    spec = repo._spec(row)
    assert spec.model_selection == ChatModelSelection(
        provider_id="alt",
        model="alt-chat",
    )
    assert CHAT_MODEL_SELECTION_META_KEY not in spec.meta

    row["extended_metadata_text"] = json.dumps(
        {CHAT_MODEL_SELECTION_META_KEY: "legacy-invalid"},
    )
    legacy = repo._spec(row)
    assert legacy.model_selection is None
    assert legacy.meta[CHAT_MODEL_SELECTION_META_KEY] == "legacy-invalid"


@pytest.mark.asyncio
async def test_sql_generic_install_preserves_malformed_model_selection(
    monkeypatch,
):
    repo = MySQLMetadataRepository(
        SimpleNamespace(),
        WorkspaceScope("t", "s", "a", service_unit_id="svc"),
    )
    invalid_selection = {"legacy": "invalid"}
    now = datetime.now(timezone.utc)
    row = {
        "id": 8,
        "session_id": 9,
        "metadata_revision": 3,
        "external_chat_key": b"chat-a",
        "external_session_key": b"session-a",
        "user_key": b"user-1",
        "channel_key": b"console",
        "title": "chat",
        "metadata_text": "{}",
        "extended_metadata_text": json.dumps(
            {CHAT_MODEL_SELECTION_META_KEY: invalid_selection},
        ),
        "expert_binding_revision": 0,
        "expert_id": None,
        "status": "idle",
        "created_at": now,
        "updated_at": now,
    }
    repo._locked_chat = AsyncMock(return_value=({"id": 9}, row))
    captured = {}

    async def capture_install(*args, **kwargs):
        captured.update(json.loads(kwargs["extended_metadata"]))
        return 8

    monkeypatch.setattr(
        metadata_repository_module,
        "install_chat_metadata",
        capture_install,
    )
    spec = ChatSpec(
        id="chat-a",
        session_id="session-a",
        user_id="user-1",
        channel="console",
        meta={},
    )

    result = await repo._install(spec, {"id": 9}, row)

    assert result == {"chat_id": 8}
    assert captured[CHAT_MODEL_SELECTION_META_KEY] == invalid_selection


@pytest.mark.asyncio
async def test_sql_new_chat_install_preserves_initial_thinking_settings(
    monkeypatch,
):
    repo = MySQLMetadataRepository(
        SimpleNamespace(),
        WorkspaceScope("t", "s", "a", service_unit_id="svc"),
    )
    captured = {}

    async def capture_install(*args, **kwargs):
        captured.update(json.loads(kwargs["extended_metadata"]))
        return 8

    monkeypatch.setattr(
        metadata_repository_module,
        "install_chat_metadata",
        capture_install,
    )
    spec = ChatSpec(
        id="chat-a",
        session_id="session-a",
        user_id="user-1",
        channel="console",
        model_thinking_settings=[
            ChatModelThinkingSettingsEntry(
                provider_id="normal",
                model="chat",
                enable_thinking=True,
                reasoning_effort="high",
            ),
        ],
    )

    result = await repo._install(spec, {"id": 9}, None)

    assert result == {"chat_id": 8}
    assert captured[CHAT_MODEL_THINKING_SETTINGS_META_KEY] == [
        spec.model_thinking_settings[0].model_dump(),
    ]
