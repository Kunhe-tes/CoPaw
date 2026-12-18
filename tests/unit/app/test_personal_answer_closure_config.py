# -*- coding: utf-8 -*-
import asyncio
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from swe.app.middleware.tenant_identity import TenantIdentityMiddleware
from swe.app.routers.agent import router
from swe.app.source_system_config.models import (
    EffectiveSourceSystemConfig,
    SourceSystemConfig,
)


class _PersonalConfigDb:
    is_connected = True

    def __init__(self):
        self.rows = {}

    async def fetch_one(self, query, params):
        if query.lstrip().startswith("SELECT"):
            key = tuple(params)
            value = self.rows.get(key)
            return {"preference": value} if value is not None else None
        raise AssertionError(query)

    async def execute(self, query, params):
        if query.lstrip().startswith("INSERT"):
            source_id, tenant_id, user_id, preference = params
            self.rows[(source_id, tenant_id, user_id)] = preference
            return 1
        if query.lstrip().startswith("DELETE"):
            return int(self.rows.pop(tuple(params), None) is not None)
        raise AssertionError(query)


class _SourceConfigService:
    async def resolve_config(self, source_id):
        enabled = source_id == "source-on"
        return EffectiveSourceSystemConfig(
            source_id=source_id,
            config=SourceSystemConfig.model_validate(
                {
                    "feature_switches": {
                        "answer_closure_assessment_enabled": enabled,
                    },
                },
            ),
        )


def _client(db=None):
    app = FastAPI()
    app.state.db_connection = db or _PersonalConfigDb()
    app.state.source_system_config_service = _SourceConfigService()
    app.include_router(router, prefix="/api")
    app.add_middleware(TenantIdentityMiddleware, default_tenant_id=None)
    return TestClient(app), app.state.db_connection


def _headers(user="user-a", tenant="tenant-a", source="source-on"):
    return {
        "X-User-Id": user,
        "X-Tenant-Id": tenant,
        "X-Source-Id": source,
    }


def test_personal_config_http_is_scoped_and_returns_effective_value():
    client, _db = _client()
    inherited = client.get("/api/agent/personal-config", headers=_headers())

    assert inherited.status_code == 200
    assert inherited.json() == {
        "answer_closure_assessment": {
            "preference": "inherit",
            "source_default": True,
            "effective": True,
        },
    }

    saved = client.put(
        "/api/agent/personal-config",
        headers=_headers(),
        json={"answer_closure_assessment": "off"},
    )
    other_user = client.get(
        "/api/agent/personal-config",
        headers=_headers(user="user-b"),
    )
    other_source = client.get(
        "/api/agent/personal-config",
        headers=_headers(source="source-off"),
    )
    other_tenant = client.get(
        "/api/agent/personal-config",
        headers=_headers(tenant="tenant-b"),
    )

    assert saved.status_code == 200
    assert saved.json()["answer_closure_assessment"] == {
        "preference": "off",
        "source_default": True,
        "effective": False,
    }
    assert (
        other_user.json()["answer_closure_assessment"]["preference"]
        == "inherit"
    )
    assert (
        other_source.json()["answer_closure_assessment"]["effective"] is False
    )
    assert (
        other_tenant.json()["answer_closure_assessment"]["preference"]
        == "inherit"
    )


def test_personal_config_inherit_deletes_override_and_rejects_invalid_values():
    client, db = _client()
    response = client.put(
        "/api/agent/personal-config",
        headers=_headers(),
        json={"answer_closure_assessment": "on"},
    )
    restored = client.put(
        "/api/agent/personal-config",
        headers=_headers(),
        json={"answer_closure_assessment": "inherit"},
    )
    invalid = client.put(
        "/api/agent/personal-config",
        headers=_headers(),
        json={"answer_closure_assessment": True},
    )

    assert response.status_code == 200
    assert restored.json()["answer_closure_assessment"]["effective"] is True
    assert (
        restored.json()["answer_closure_assessment"]["preference"] == "inherit"
    )
    assert not db.rows
    assert invalid.status_code == 422


def test_personal_config_requires_identity_and_reports_storage_failure():
    client, _db = _client()
    missing_user = client.get(
        "/api/agent/personal-config",
        headers={"X-Tenant-Id": "tenant-a", "X-Source-Id": "source-on"},
    )
    disconnected_db = _PersonalConfigDb()
    disconnected_db.is_connected = False
    unavailable_client, _ = _client(disconnected_db)
    unavailable = unavailable_client.get(
        "/api/agent/personal-config",
        headers=_headers(),
    )
    unavailable_save = unavailable_client.put(
        "/api/agent/personal-config",
        headers=_headers(),
        json={"answer_closure_assessment": "on"},
    )

    assert missing_user.status_code == 400
    assert unavailable.status_code == 503
    assert unavailable_save.status_code == 503


def test_runner_resolves_personal_value_once_for_continuations(monkeypatch):
    from swe.app.runner.runner import AgentRunner, _QueryTurnOutcome
    from agentscope.message import Msg

    calls = []

    class PersonalConfigService:
        async def get_preference(self, source_id, tenant_id, user_id):
            calls.append((source_id, tenant_id, user_id))
            return "on"

    runner = AgentRunner(agent_id="agent-a")
    runner._workspace = SimpleNamespace(
        _personal_answer_closure_config_service=PersonalConfigService(),
    )
    runner._request_goal_id = lambda _request: None
    runner._emit_stop_hook_if_needed = lambda **_kwargs: asyncio.sleep(
        0, result=None,
    )
    runtime = SimpleNamespace(
        agent=SimpleNamespace(
            model=None,
            memory=SimpleNamespace(
                content=[], add=lambda _msg: asyncio.sleep(0),
            ),
            _request_context={
                "source_id": "source-on",
                "tenant_id": "tenant-a",
                "user_id": "user-a",
                "agent_role": "main",
            },
        ),
        agent_config=SimpleNamespace(running=SimpleNamespace()),
        chat=SimpleNamespace(id="chat-a"),
        session_id="session-a",
    )
    outcome = _QueryTurnOutcome()
    outcome.max_automatic_follow_up_turns = 1
    candidates = ["first", "second"]
    candidate_index = 0

    async def stream_turn(**kwargs):
        nonlocal candidate_index
        kwargs["outcome"].assistant_response = candidates[candidate_index]
        candidate_index += 1
        yield Msg(name="Friday", role="assistant", content="answer"), True

    runner._stream_agent_turns = stream_turn
    runner._build_answer_closure_follow_up_msg = lambda _gap: Msg(
        name="user",
        role="user",
        content="follow up",
    )
    monkeypatch.setattr(
        "swe.app.runner.turn_lifecycle._assess_answer_closure",
        lambda **_kwargs: asyncio.sleep(0, result=("unresolved", "gap")),
    )
    events = asyncio.run(
        _collect_lifecycle(runner, runtime, outcome),
    )

    assert len(events) == 2
    assert calls == [("source-on", "tenant-a", "user-a")]
    assert outcome.answer_closure_assessment_enabled is True


def test_query_request_context_carries_the_resolved_user_id():
    from swe.app.runner.runner import AgentRunner

    runner = AgentRunner(agent_id="agent-a")
    context = runner._build_query_request_context(
        request=SimpleNamespace(user_id="user-from-request", channel_meta={}),
        request_details={
            "session_id": "session-a",
            "user_id": "resolved-user",
            "channel": "console",
        },
        hook_overlay=SimpleNamespace(model_dump=lambda **_kwargs: {}),
    )

    assert context["user_id"] == "resolved-user"


async def _collect_lifecycle(runner, runtime, outcome):
    from agentscope.message import Msg

    plan = SimpleNamespace(
        original_user_message="question",
        turn_msgs=[Msg(name="user", role="user", content="question")],
    )
    return [
        event
        async for event in runner._stream_completion_lifecycle(
            request=SimpleNamespace(execution_origin="chat"),
            runtime=runtime,
            plan=plan,
            outcome=outcome,
        )
    ]
