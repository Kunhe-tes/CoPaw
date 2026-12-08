# -*- coding: utf-8 -*-
import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from agentscope.message import Msg

from swe.app.conversation_storage import runtime
from swe.agents.memory.conversation_archive import ConversationArchiveStore
from swe.app.conversation_storage.errors import ConflictError
from swe.app.conversation_storage.identity import WorkspaceScope
from swe.app.conversation_storage.metadata_repository import (
    MySQLMetadataRepository,
)
from swe.app.runner.models import ChatSpec
from swe.app.runner.session import SafeJSONSession
from swe.app.workspace.service_factories import create_chat_service
from swe.config.context import encode_scope_id
from tests.integrated.conversation_storage.conftest import (
    SQL_ROOT,
    apply_sql_script,
)


@pytest.mark.asyncio
# pylint: disable-next=too-many-statements
async def test_metadata_cutover_keeps_nas_as_the_online_content_store(
    conversation_test_database,
    tmp_path,
    monkeypatch,
):
    db = conversation_test_database
    await apply_sql_script(db, SQL_ROOT / "conversation_mysql_metadata.sql")
    await apply_sql_script(
        db,
        SQL_ROOT / "conversation_metadata_performance.sql",
    )
    scope = WorkspaceScope(
        "tenant",
        "source",
        "agent",
        service_unit_id="service",
    )
    root = tmp_path / "workspace"
    root.mkdir()
    specs = [
        ChatSpec(
            id=str(uuid4()),
            session_id="session",
            user_id="tenant",
            channel="console",
            meta={
                "task_job_id": "task",
                "scenario_preset_snapshot": {"version": 1, "enabled": False},
            },
        )
        for _ in range(2)
    ]
    monkeypatch.setenv(runtime.AUTHORITY_ENV, runtime.METADATA_AUTHORITY)
    monkeypatch.setenv("CMB_CAAS_SERVICEUNITID", scope.service_unit_id)
    try:
        runner = SimpleNamespace(
            set_chat_manager=lambda manager: setattr(
                runner,
                "chat_manager",
                manager,
            ),
        )
        workspace = SimpleNamespace(
            workspace_dir=root,
            tenant_id=encode_scope_id(scope.tenant_id, scope.source_id),
            source_id=scope.source_id,
            agent_id=scope.agent_id,
            _service_manager=SimpleNamespace(services={"runner": runner}),
        )
        await runtime.configure_runtime(db)
        repo = await runtime.workspace_metadata_repository(workspace)
        state_dir = root / "sessions"
        state_dir.mkdir()
        original = state_dir / "tenant_session.json"
        original.write_text(
            '{"schema_version":2,"revision":1,"example":"before"}',
        )
        archive = ConversationArchiveStore(root / "dialog")
        await archive.commit(
            specs[0].id,
            [Msg("user", "old archive", "user")],
        )
        snapshot = {
            path.relative_to(root): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file()
        }
        for spec in specs:
            await repo.upsert_chat(spec)
        assert {
            path.relative_to(root): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file()
        } == snapshot

        await create_chat_service(workspace, None)
        manager = runner.chat_manager
        repo = manager._repo
        assert await repo.list_chats() == specs
        assert (await repo.list_summaries()).items[0].display_metadata == {
            "task_job_id": "task",
        }
        async with db.transaction():
            await db.fetch_one(
                "SELECT workspace_root FROM swe_conversation_metadata_workspaces "
                "WHERE service_unit_key=%s AND tenant_key=%s AND source_key=%s AND agent_key=%s FOR UPDATE",
                scope.sql_values,
            )
            await asyncio.wait_for(
                db.create_independent_task(
                    repo.ensure_session_path("session", "tenant", "console"),
                ),
                timeout=3,
            )
        with pytest.raises(ConflictError, match="filename"):
            await repo.ensure_session_path("session", "tenant", "zhaohu")
        session = SafeJSONSession(str(state_dir))
        async with session.execution("session", "tenant") as state:
            assert state.state["example"] == "before"
            await state.commit_state({**state.state, "example": "after"})
        assert json.loads(original.read_text())["example"] == "after"

        updated = specs[0].model_copy(update={"name": "renamed"})
        assert (
            await repo.update_chat_if_exists(updated, expected_chat=specs[0])
            == updated
        )
        assert (await manager._archive_store.read_page(specs[0].id)).messages[
            0
        ].get_text_content() == "old archive"
        await manager._archive_store.commit(
            specs[1].id,
            [Msg("user", "delete me", "user")],
        )
        assert await manager.delete_chats(
            [specs[1].id],
            expected_chats={specs[1].id: specs[1]},
        )
        assert not await repo.pending_resource_cleanup()
        assert not (
            await manager._archive_store.read_page(specs[1].id)
        ).messages
        assert original.is_file()
        assert await manager._archive_store.read_page(specs[0].id)
        assert set(root.iterdir()) == {state_dir, root / "dialog"}
    finally:
        runtime.reset_runtime()
