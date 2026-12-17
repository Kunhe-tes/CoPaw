# -*- coding: utf-8 -*-
"""Exercise request-local model selection through query assembly."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from agentscope_runtime.engine.schemas.agent_schemas import AgentRequest

from swe.agents import model_factory
from swe.app.crons.model_slot_context import bind_model_slot_override
from swe.app.runner.query_runtime import prepare_query_runtime
from swe.providers import provider_manager
from swe.providers.models import ModelSlotConfig
from swe.providers.openai_provider import OpenAIProvider
from swe.providers.provider_manager import ProviderManager


def _override(sid="one"):
    return {
        "provider_id": "training",
        "model": "math",
        "base_url": f"http://gateway:8000/prefix/sessions/{sid}/v1",
    }


@pytest.fixture
def manager(monkeypatch, tmp_path):
    monkeypatch.setattr(provider_manager, "SECRET_DIR", tmp_path / "secret")
    manager = ProviderManager("tenant-a")
    for name in ("normal", "training"):
        provider = OpenAIProvider(
            id=name,
            name=name,
            is_custom=True,
            api_key="stored-key",
            base_url=f"https://{name}.invalid/v1",
            models=[{"id": "chat", "name": "Chat"}],
            extra_models=[{"id": "math", "name": "Math"}],
            model_configs={"math": {"temperature": 0.4}},
        )
        manager.custom_providers[name] = provider
        manager._save_provider(provider)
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
def owner():
    async def build_inputs(**kwargs):
        return SimpleNamespace(agent_config=SimpleNamespace(id="agent-a"))

    async def finalize(*, inputs, **kwargs):
        return inputs.prepared_model_config

    return SimpleNamespace(
        tenant_id="tenant-a",
        _build_query_runtime_inputs=build_inputs,
        _start_query_runtime_resources=AsyncMock(
            return_value=(object(), None),
        ),
        _finalize_query_runtime=finalize,
        _cleanup_query_runtime_mcp_clients=AsyncMock(),
    )


async def _prepare(owner, sid="one", **meta):
    result = await prepare_query_runtime(
        owner,
        request=AgentRequest(
            input=[],
            session_id=sid,
            channel_meta={"source_id": "source-a", **meta},
        ),
        msgs=[],
        query="hello",
        preflight=object(),
    )
    return result.runtime


@pytest.mark.asyncio
async def test_overlapping_episodes_and_chat_keep_independent_models(
    owner,
    manager,
):
    def snapshot():
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes())
            for p in manager.root_path.rglob("*.json")
        }

    before = snapshot()
    shared = manager.get_provider("training")
    ready = asyncio.Event()
    sessions = set()

    async def overlap(*, request, inputs, **kwargs):
        sessions.add(request.session_id)
        if len(sessions) == 5:
            ready.set()
        await ready.wait()
        assert shared.base_url == "https://training.invalid/v1"
        return inputs.prepared_model_config

    owner._finalize_query_runtime = overlap
    ids = ["a", "b", "c", "d"]
    *episodes, normal = await asyncio.wait_for(
        asyncio.gather(
            *(
                _prepare(owner, sid, model_override=_override(sid))
                for sid in ids
            ),
            _prepare(owner, "normal"),
        ),
        timeout=10,
    )
    assert len({id(item.provider) for item in episodes}) == len(ids)
    for sid, item in zip(ids, episodes, strict=True):
        assert item.model_slot == ModelSlotConfig(
            provider_id="training",
            model="math",
        )
        assert item.provider is not shared
        assert item.provider.base_url == _override(sid)["base_url"]
        assert item.provider.get_model_config("math").temperature == 0.4
        assert item.provider.api_key == "not-used"
    assert normal.model_slot.provider_id == "normal"
    assert normal.model_slot.model == "chat"
    assert normal.provider.base_url == "https://normal.invalid/v1"
    assert normal.provider.api_key == shared.api_key == "stored-key"
    followup = await _prepare(owner, ids[0])
    assert followup.provider.base_url == normal.provider.base_url
    assert manager.get_active_model().provider_id == "normal"
    assert manager.get_provider("training") is shared
    assert snapshot() == before


@pytest.mark.asyncio
async def test_explicit_model_does_not_require_an_active_model(
    owner,
    manager,
    monkeypatch,
):
    def unexpected_default():
        pytest.fail("the request must not consult the tenant default")

    monkeypatch.setattr(manager, "get_active_model", unexpected_default)
    override = {
        **_override(),
        "model": "chat",
        "base_url": "http://127.0.0.1:31415/sessions/one/v1",
    }
    prepared = await _prepare(owner, model_override=override)
    assert prepared.model_slot.model == "chat"
    assert prepared.provider.base_url == override["base_url"]
    assert prepared.fallback_model_slot is None
    assert prepared.fallback_model_provider is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [{"is_custom": False}, {"chat_model": "KimiChatModel"}],
)
async def test_incompatible_provider_is_rejected(owner, manager, changes):
    provider = manager.get_provider("training")
    manager.custom_providers["training"] = provider.model_copy(update=changes)
    with pytest.raises(ValueError, match="custom OpenAIChatModel"):
        await _prepare(owner, model_override=_override())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "override",
    [
        None,
        {},
        "training",
        {**_override(), "provider_id": " "},
        {**_override(), "model": " "},
        {**_override(), "base_url": " "},
        {**_override(), "provider_id": "missing"},
        {**_override(), "model": "missing"},
        {**_override(), "api_key": "unexpected"},
    ],
)
async def test_invalid_override_never_uses_default(owner, manager, override):
    with pytest.raises(ValueError) as error:
        await _prepare(owner, model_override=override)
    assert "unexpected" not in str(error.value)
    assert manager.get_active_model().provider_id == "normal"


@pytest.mark.asyncio
@pytest.mark.parametrize("expert", [True, False])
async def test_explicit_model_choices_conflict_only_with_override(
    owner,
    manager,
    expert,
):
    slot = ModelSlotConfig(provider_id="normal", model="math")
    if expert:
        owner._get_expert_main_execution = lambda _: SimpleNamespace(
            prepared=SimpleNamespace(model_slot=slot),
        )
    with nullcontext() if expert else bind_model_slot_override(slot):
        assert (await _prepare(owner)).model_slot.model == "math"
        with pytest.raises(ValueError, match="model_override"):
            await _prepare(owner, model_override=_override())


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError])
async def test_failed_request_does_not_change_next_chat(owner, manager, error):
    finalize = owner._finalize_query_runtime
    owner._finalize_query_runtime = AsyncMock(side_effect=error())
    with pytest.raises(error):
        await _prepare(owner, model_override=_override())
    owner._finalize_query_runtime = finalize
    assert (await _prepare(owner)).provider.id == "normal"
    provider = manager.get_provider("training")
    assert provider.base_url == "https://training.invalid/v1"
