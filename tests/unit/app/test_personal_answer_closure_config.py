# -*- coding: utf-8 -*-
import asyncio
import tempfile
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from swe.app.middleware.tenant_identity import TenantIdentityMiddleware
from swe.app.routers.agent import router
from swe.app.source_system_config.middleware import (
    SourceSystemConfigMiddleware,
)
from swe.app.source_system_config.service import SourceSystemConfigService
from swe.app.source_system_config.store import SourceSystemConfigStore
from swe.config.context import encode_scope_id, resolve_storage_tenant_id


class _PersonalConfigDb:
    is_connected = True

    def __init__(self):
        self.rows = {}
        self.preference_reads = []
        self.source_defaults = {"source-on": True}

    async def fetch_one(self, query, params):
        if "FROM swe_source_system_config" in query:
            (source_id,) = params
            if source_id not in self.source_defaults:
                return None
            return {
                "source_id": source_id,
                "version": 1,
                "config_text": {
                    "feature_switches": {
                        "answer_closure_assessment_enabled": self.source_defaults[
                            source_id
                        ],
                    },
                },
            }
        if query.lstrip().startswith("SELECT"):
            source, tenant, legacy_tenant, user, preferred_tenant = params
            assert tenant == preferred_tenant
            key = (source, tenant, user)
            self.preference_reads.append(key)
            value = self.rows.get(
                key,
                self.rows.get((source, legacy_tenant, user)),
            )
            return {"preference": value} if value is not None else None
        raise AssertionError(query)

    async def execute(self, query, params):
        if query.lstrip().startswith("INSERT"):
            source_id, tenant_id, user_id, preference = params
            self.rows[(source_id, tenant_id, user_id)] = preference
            return 1
        if query.lstrip().startswith("DELETE"):
            source, tenant, legacy_tenant, user = params
            deleted = self.rows.pop((source, tenant, user), None)
            legacy_deleted = self.rows.pop((source, legacy_tenant, user), None)
            return int(deleted is not None) + int(legacy_deleted is not None)
        raise AssertionError(query)


def _db_key(source_id, tenant_id, user_id):
    return tuple(
        value.encode("utf-8") for value in (source_id, tenant_id, user_id)
    )


def _client(db=None, working_dir=None):
    app = FastAPI()
    app.state.db_connection = db or _PersonalConfigDb()
    if working_dir is None:
        app.state.personal_config_tempdir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        working_dir = app.state.personal_config_tempdir.name
    from swe.app.personal_config import PersonalConfigStore

    app.state.personal_answer_closure_config_store = PersonalConfigStore(
        working_dir,
    )
    app.state.source_system_config_service = SourceSystemConfigService(
        SourceSystemConfigStore(app.state.db_connection),
    )
    app.state.source_system_config_service.personal_answer_closure_store = (
        app.state.personal_answer_closure_config_store
    )
    app.include_router(router, prefix="/api")
    app.add_middleware(SourceSystemConfigMiddleware)
    app.add_middleware(TenantIdentityMiddleware, default_tenant_id=None)
    return TestClient(app), app.state.db_connection


def _runner_for_scope(app, db, tmp_path, runtime_tenant_id):
    from swe.app._app import _initialize_source_system_config
    from swe.app.multi_agent_manager import MultiAgentManager
    from swe.app.runner.runner import AgentRunner
    from swe.app.workspace.tenant_pool import TenantWorkspacePool
    from swe.app.workspace.workspace import Workspace

    manager = MultiAgentManager()
    pool = TenantWorkspacePool(tmp_path)
    _initialize_source_system_config(app, db, pool, manager)
    workspace = Workspace(
        agent_id="agent-a",
        workspace_dir=tmp_path / "agent-a",
        tenant_id=runtime_tenant_id,
        source_system_config_service=manager._source_system_config_service,
    )
    runner = AgentRunner(
        agent_id=workspace.agent_id,
        tenant_id=workspace.tenant_id,
    )
    runner.set_workspace(workspace)
    return runner


def _runner_context(runner, source_id, user_id):
    return runner._build_query_request_context(
        request=SimpleNamespace(user_id=user_id, source_id=source_id),
        request_details={"session_id": "session-a", "user_id": user_id},
        hook_overlay=SimpleNamespace(model_dump=lambda **_kwargs: {}),
    )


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


def test_source_default_changes_affect_inherited_users_only():
    client, _db = _client()
    explicit_headers = _headers(user="user-a")
    inherited_headers = _headers(user="user-b")
    saved = client.put(
        "/api/agent/personal-config",
        headers=explicit_headers,
        json={"answer_closure_assessment": "on"},
    )
    before_change = client.get(
        "/api/agent/personal-config",
        headers=inherited_headers,
    )
    _db.source_defaults["source-on"] = False
    client.app.state.source_system_config_service.invalidate("source-on")

    explicit_after_change = client.get(
        "/api/agent/personal-config",
        headers=explicit_headers,
    )
    inherited_after_change = client.get(
        "/api/agent/personal-config",
        headers=inherited_headers,
    )

    assert saved.status_code == 200
    assert before_change.json()["answer_closure_assessment"] == {
        "preference": "inherit",
        "source_default": True,
        "effective": True,
    }
    assert explicit_after_change.json()["answer_closure_assessment"] == {
        "preference": "on",
        "source_default": False,
        "effective": True,
    }
    assert inherited_after_change.json()["answer_closure_assessment"] == {
        "preference": "inherit",
        "source_default": False,
        "effective": False,
    }


def test_personal_config_accepts_maximum_raw_identity_components_over_http():
    client, _db = _client()
    headers = _headers(
        user="u" * 256,
        tenant="t" * 256,
        source="s" * 64,
    )

    saved = client.put(
        "/api/agent/personal-config",
        headers=headers,
        json={"answer_closure_assessment": "off"},
    )
    loaded = client.get("/api/agent/personal-config", headers=headers)

    assert saved.status_code == 200
    assert loaded.status_code == 200
    assert loaded.json()["answer_closure_assessment"]["preference"] == "off"


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_personal_config_rejects_source_exceeding_config_limit(method):
    client, db = _client()
    response = client.request(
        method,
        "/api/agent/personal-config",
        headers=_headers(source="s" * 65),
        json={"answer_closure_assessment": "off"} if method == "PUT" else None,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid X-Source-Id format"


def test_personal_config_is_shared_across_agents_for_one_tenant():
    client, _db = _client()
    saved = client.put(
        "/api/agent/personal-config",
        headers={**_headers(), "X-Agent-Id": "agent-a"},
        json={"answer_closure_assessment": "off"},
    )
    loaded = client.get(
        "/api/agent/personal-config",
        headers={**_headers(), "X-Agent-Id": "agent-b"},
    )

    assert saved.status_code == 200
    assert loaded.json()["answer_closure_assessment"]["preference"] == "off"


def test_personal_config_identity_comparison_is_case_and_space_sensitive():
    from swe.app.personal_config import PersonalConfigStore

    with tempfile.TemporaryDirectory() as working_dir:
        store = PersonalConfigStore(working_dir)

        async def exercise():
            await store.set_preference("Source", "Tenant", "User ", "off")
            await store.set_preference("source", "tenant", "User ", "on")
            await store.set_preference("Source", "Tenant", "User", "on")
            await store.set_preference(
                "🧪" * 64,
                "💡" * 256,
                "🧭" * 256,
                "off",
            )
            return (
                await store.get_preference("Source", "Tenant", "User "),
                await store.get_preference("source", "tenant", "User "),
                await store.get_preference("Source", "Tenant", "User"),
                await store.get_preference(
                    "🧪" * 64,
                    "💡" * 256,
                    "🧭" * 256,
                ),
            )

        assert asyncio.run(exercise()) == ("off", "on", "on", "off")
    assert len("💡".encode("utf-8")) * 256 == 1024


def test_personal_config_inherit_deletes_override_and_rejects_invalid_values():
    client, _db = _client()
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
    assert invalid.status_code == 422


def test_personal_config_requires_identity_and_does_not_need_database(
    monkeypatch,
):
    client, _db = _client()
    missing_user = client.get(
        "/api/agent/personal-config",
        headers={"X-Tenant-Id": "tenant-a", "X-Source-Id": "source-on"},
    )
    disconnected_db = _PersonalConfigDb()
    disconnected_db.is_connected = False
    unavailable_client, _ = _client(disconnected_db)
    available = unavailable_client.get(
        "/api/agent/personal-config",
        headers=_headers(),
    )
    saved = unavailable_client.put(
        "/api/agent/personal-config",
        headers=_headers(),
        json={"answer_closure_assessment": "on"},
    )

    assert missing_user.status_code == 400
    assert available.status_code == 200
    assert saved.status_code == 200

    def fail_write(*_args, **_kwargs):
        raise OSError("read-only workspace")

    monkeypatch.setattr(
        unavailable_client.app.state.personal_answer_closure_config_store,
        "_set_preference",
        fail_write,
    )
    failed_save = unavailable_client.put(
        "/api/agent/personal-config",
        headers=_headers(user="user-b"),
        json={"answer_closure_assessment": "off"},
    )
    assert failed_save.status_code == 503
    assert (
        failed_save.json()["detail"] == "Personal config storage unavailable"
    )


def test_runner_resolves_personal_value_once_for_continuations(
    monkeypatch,
    tmp_path,
):
    from swe.app.runner.runner import _QueryTurnOutcome
    from agentscope.message import Msg

    source_id = "source-off"
    user_id = "user-a"
    client, db = _client(working_dir=tmp_path)
    runner = _runner_for_scope(
        client.app,
        db,
        tmp_path,
        resolve_storage_tenant_id("default", source_id),
    )
    context = _runner_context(runner, source_id, user_id)
    assert context["tenant_id"] == "default_source-off"

    saved = client.put(
        "/api/agent/personal-config",
        headers=_headers(user=user_id, tenant="default", source=source_id),
        json={"answer_closure_assessment": "on"},
    )
    assert saved.status_code == 200

    runner._request_goal_id = lambda _request: None
    runner._emit_stop_hook_if_needed = lambda **_kwargs: asyncio.sleep(
        0,
        result=None,
    )

    runtime = SimpleNamespace(
        agent=SimpleNamespace(
            model=None,
            memory=SimpleNamespace(
                content=[],
                add=lambda _msg: asyncio.sleep(0),
            ),
            _request_context=context,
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
    assert (
        asyncio.run(
            client.app.state.personal_answer_closure_config_store.get_preference(
                source_id,
                "default",
                user_id,
            ),
        )
        == "on"
    )
    assert outcome.answer_closure_assessment_enabled is True


def test_answer_turn_keeps_its_snapshot_and_next_turn_reloads(
    monkeypatch,
    tmp_path,
):
    from swe.app.runner.runner import _QueryTurnOutcome
    from agentscope.message import Msg

    assessments = []
    tenant_id = "tenant-a"
    source_id = "source-a"
    user_id = "user-a"
    db = _PersonalConfigDb()
    app = FastAPI()
    runner = _runner_for_scope(
        app,
        db,
        tmp_path,
        encode_scope_id(tenant_id, source_id),
    )
    personal_store = app.state.personal_answer_closure_config_store
    asyncio.run(
        personal_store.set_preference(source_id, tenant_id, user_id, "on"),
    )
    runner._request_goal_id = lambda _request: None
    runner._emit_stop_hook_if_needed = lambda **_kwargs: asyncio.sleep(
        0,
        result=None,
    )

    async def add_memory(_message):
        return None

    runtime = SimpleNamespace(
        agent=SimpleNamespace(
            model=None,
            memory=SimpleNamespace(
                content=[],
                add=add_memory,
            ),
            _request_context=_runner_context(runner, source_id, user_id),
        ),
        agent_config=SimpleNamespace(running=SimpleNamespace()),
        chat=SimpleNamespace(id="chat-a"),
        session_id="session-a",
    )
    first_outcome = _QueryTurnOutcome()
    first_outcome.max_automatic_follow_up_turns = 1
    stream_count = 0

    async def stream_turn(**kwargs):
        nonlocal stream_count
        stream_count += 1
        kwargs["outcome"].assistant_response = f"candidate-{stream_count}"
        if stream_count == 1:
            await personal_store.set_preference(
                source_id,
                tenant_id,
                user_id,
                "off",
            )
        yield Msg(name="Friday", role="assistant", content="answer"), True

    runner._stream_agent_turns = stream_turn
    runner._build_answer_closure_follow_up_msg = lambda _gap: Msg(
        name="user",
        role="user",
        content="follow up",
    )

    async def assess(**_kwargs):
        assessments.append(True)
        return "unresolved", "gap"

    monkeypatch.setattr(
        "swe.app.runner.turn_lifecycle._assess_answer_closure",
        assess,
    )
    first_events = asyncio.run(
        _collect_lifecycle(runner, runtime, first_outcome),
    )

    second_outcome = _QueryTurnOutcome()
    second_events = asyncio.run(
        _collect_lifecycle(runner, runtime, second_outcome),
    )

    assert len(first_events) == 2
    assert len(second_events) == 1
    assert first_outcome.answer_closure_assessment_enabled is True
    assert second_outcome.answer_closure_assessment_enabled is False
    assert len(assessments) == 2


def test_agent_config_save_preserves_private_personal_preferences(tmp_path):
    import json
    from swe.config.config import (
        AgentProfileConfig,
        load_agent_config,
        save_agent_config,
    )

    workspace_dir = tmp_path / "workspaces" / "default"
    workspace_dir.mkdir(parents=True)
    root_config_path = tmp_path / "config.json"
    root_config_path.write_text(
        json.dumps(
            {
                "agents": {
                    "active_agent": "default",
                    "profiles": {
                        "default": {
                            "id": "default",
                            "workspace_dir": str(workspace_dir),
                        },
                    },
                },
            },
        ),
        encoding="utf-8",
    )
    agent_config_path = workspace_dir / "agent.json"
    agent_config_path.write_text(
        json.dumps(
            {
                "id": "default",
                "name": "Default",
                "personal_answer_closure_assessments": {"user-a": "on"},
            },
        ),
        encoding="utf-8",
    )

    config = load_agent_config("default", config_path=root_config_path)
    assert config.personal_answer_closure_assessments == {"user-a": "on"}
    assert "personal_answer_closure_assessments" not in config.model_dump()
    config.language = "en"
    save_agent_config("default", config, config_path=root_config_path)

    saved_agent_config = json.loads(
        agent_config_path.read_text(encoding="utf-8"),
    )
    assert saved_agent_config["language"] == "en"
    assert saved_agent_config["personal_answer_closure_assessments"] == {
        "user-a": "on",
    }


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
