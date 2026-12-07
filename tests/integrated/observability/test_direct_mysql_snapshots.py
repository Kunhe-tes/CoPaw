# -*- coding: utf-8 -*-
"""Direct snapshot and fact-event contract against disposable MySQL."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, Request

from swe.content.store import (
    ApprovalDocument,
    ContentScope,
    ContentStore,
    ModelDocument,
    ToolDocument,
)
from swe.database import DatabaseConfig, DatabaseConnection
from swe.observability.query import router
from swe.observability.store import ObservabilityStore, REQUIRED_TABLES

_DB_HOST = os.getenv("SWE_AGENTOBS_TEST_DB_HOST")
_ES_URL = os.getenv("SWE_AGENTOBS_TEST_ES_URL")
pytestmark = pytest.mark.skipif(
    not _DB_HOST,
    reason="set SWE_AGENTOBS_TEST_DB_HOST to a disposable MySQL *_test database",
)


def _test_db_config() -> DatabaseConfig:
    database = os.getenv("SWE_AGENTOBS_TEST_DB_NAME", "")
    if not database.endswith("_test"):
        raise RuntimeError(
            "Agent observability integration DB name must end in _test",
        )
    return DatabaseConfig(
        host=_DB_HOST or "",
        port=int(os.getenv("SWE_AGENTOBS_TEST_DB_PORT", "3306")),
        user=os.getenv("SWE_AGENTOBS_TEST_DB_USER", "root"),
        password=os.getenv("SWE_AGENTOBS_TEST_DB_PASSWORD", ""),
        database=database,
        min_connections=1,
        max_connections=3,
        ssl_disabled=True,
        time_zone="+08:00",
        acquire_timeout=5,
        connect_timeout=5,
        read_timeout=10,
        write_timeout=10,
        cleanup_timeout=1,
    )


_SPAN_COLUMNS = (
    "span_id",
    "run_id",
    "attempt_id",
    "parent_span_id",
    "span_type",
    "operation",
    "kind",
    "name",
    "step_index",
    "tool_key",
    "model_key",
    "provider_key",
    "request_model_key",
    "response_model_key",
    "model_key_source",
    "streaming",
    "finish_reason",
    "started_at",
    "ended_at",
    "status",
    "technical_status",
    "has_error",
    "error_type",
    "quality",
    "duration_us",
    "time_to_first_chunk_us",
    "time_to_first_visible_text_us",
    "input_tokens",
    "output_tokens",
    "content_state",
    "es_doc_id",
    "tool_input_state",
    "tool_input_es_doc_id",
    "tool_output_state",
    "tool_output_es_doc_id",
    "model_input_state",
    "model_input_es_doc_id",
    "model_output_state",
    "model_output_es_doc_id",
    "metadata_text",
)


def _span_snapshot(
    span_id,
    run_id,
    attempt_id,
    span_type,
    operation,
    kind,
    name,
    *,
    tool_key=None,
    status,
    ended_at,
    has_error=None,
    error_type=None,
    input_tokens=None,
    output_tokens=None,
    duration_us=None,
    quality="complete",
    model_input_es_doc_id=None,
    model_output_es_doc_id=None,
    tool_input_es_doc_id=None,
    tool_output_es_doc_id=None,
):
    snapshot = dict.fromkeys(_SPAN_COLUMNS)
    snapshot.update(
        span_id=span_id,
        run_id=run_id,
        attempt_id=attempt_id,
        span_type=span_type,
        operation=operation,
        kind=kind,
        name=name,
        tool_key=tool_key,
        started_at="2026-12-06 12:00:01.000000",
        ended_at=ended_at,
        status=status,
        has_error=has_error,
        error_type=error_type,
        quality=quality,
        duration_us=duration_us,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        model_input_state="queued" if model_input_es_doc_id else None,
        model_input_es_doc_id=model_input_es_doc_id,
        model_output_state="queued" if model_output_es_doc_id else None,
        model_output_es_doc_id=model_output_es_doc_id,
        tool_input_state="queued" if tool_input_es_doc_id else None,
        tool_input_es_doc_id=tool_input_es_doc_id,
        tool_output_state="queued" if tool_output_es_doc_id else None,
        tool_output_es_doc_id=tool_output_es_doc_id,
        metadata_text="{}",
    )
    return tuple(snapshot[column] for column in _SPAN_COLUMNS)


async def _install_schema_if_missing(connection: DatabaseConnection) -> None:
    existing = await connection.fetch_all(
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME LIKE 'swe_agentobs_%'",
        (connection.config.database,),
    )
    existing_names = {row["TABLE_NAME"] for row in existing}
    present = existing_names & REQUIRED_TABLES
    if present == REQUIRED_TABLES:
        return
    if present:
        raise AssertionError(
            f"partial observability schema already exists: {sorted(present)}",
        )
    ddl = (
        Path(__file__).resolve().parents[3]
        / "scripts/sql/agent_observability_schema.sql"
    ).read_text()
    for statement in ddl.split(";"):
        if statement.strip():
            await connection.execute(statement)


async def _assert_api_content(api, path, expected):
    response = await api.get(path)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "available"
    assert expected in json.dumps(response.json()["payload"])


async def _assert_source_denied(api, path):
    response = await api.get(
        path,
        headers={"X-Test-Source": "other-source"},
    )
    assert response.status_code == 404


async def _verify_content_api(
    monkeypatch,
    store,
    run_id,
    logical_span_id,
    tool_span_id,
    event_ids,
    documents,
):
    if not _ES_URL:
        return
    index_name = f"swe-agentobs-contract-test-{uuid4().hex}"
    username = os.getenv("SWE_AGENTOBS_TEST_ES_USERNAME")
    auth = (
        (username, os.getenv("SWE_AGENTOBS_TEST_ES_PASSWORD", ""))
        if username
        else None
    )
    async with httpx.AsyncClient(
        base_url=_ES_URL,
        auth=auth,
        transport=httpx.AsyncHTTPTransport(retries=0),
        follow_redirects=False,
        timeout=5,
        trust_env=False,
    ) as client:
        try:
            response = await client.put(f"/{index_name}")
            response.raise_for_status()
            async with ContentStore(
                client,
                index_template=index_name,
                timeout=5,
            ) as content_store:
                payloads = (
                    {"messages": [{"role": "user", "content": "api input"}]},
                    {"choices": [{"message": {"content": "api output"}}]},
                    {"arguments": {"command": "api tool input"}},
                    {"result": "api tool output"},
                    {"content": {"request": "api approval request"}},
                    {"content": {"decision": "approved"}},
                )
                for document, payload in zip(documents, payloads):
                    reservation = content_store.reserve(document)
                    assert reservation is not None
                    assert reservation.grow(len(json.dumps(payload)) + 256)
                    assert reservation.submit(payload)
                await content_store.join()

                monkeypatch.setattr(
                    "swe.content.store.get_content_store",
                    lambda: content_store,
                )
                monkeypatch.setenv("CMB_CAAS_SERVICEUNITID", "swe")
                app = FastAPI()
                app.state.agent_observability_store = store

                @app.middleware("http")
                async def bind_source(request: Request, call_next):
                    request.state.source_id = request.headers.get(
                        "X-Test-Source",
                        "agentobs-integration",
                    )
                    return await call_next(request)

                app.include_router(router)
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                    headers={"X-User-Role": "manager"},
                ) as api:
                    detail = await api.get(
                        f"/agent-observability/runs/{run_id}",
                    )
                    assert detail.status_code == 200, detail.text
                    assert len(detail.json()["spans"]) == 3
                    for direction, expected in (
                        ("input", "api input"),
                        ("output", "api output"),
                    ):
                        await _assert_api_content(
                            api,
                            f"/agent-observability/runs/{run_id}/spans/"
                            f"{logical_span_id}/model-io?direction={direction}",
                            expected,
                        )
                    for direction, expected in (
                        ("input", "api tool input"),
                        ("output", "api tool output"),
                    ):
                        await _assert_api_content(
                            api,
                            f"/agent-observability/runs/{run_id}/spans/"
                            f"{tool_span_id}/tool-io?direction={direction}",
                            expected,
                        )
                    for event_id, expected in zip(
                        event_ids,
                        ("api approval request", "approved"),
                    ):
                        await _assert_api_content(
                            api,
                            f"/agent-observability/runs/{run_id}/events/"
                            f"{event_id}/content",
                            expected,
                        )
                    await _assert_source_denied(
                        api,
                        f"/agent-observability/runs/{run_id}/spans/"
                        f"{tool_span_id}/tool-io?direction=input",
                    )
                    await _assert_source_denied(
                        api,
                        f"/agent-observability/runs/{run_id}/events/"
                        f"{event_ids[0]}/content",
                    )
                    await _assert_source_denied(
                        api,
                        f"/agent-observability/runs/{run_id}/spans/"
                        f"{logical_span_id}/model-io?direction=input",
                    )
                    missing = await client.delete(
                        f"/{index_name}/_doc/{documents[1].document_id}",
                    )
                    missing.raise_for_status()
                    missing_snapshot = await api.get(
                        f"/agent-observability/runs/{run_id}/spans/"
                        f"{logical_span_id}/model-io?direction=output",
                    )
                    assert missing_snapshot.status_code == 200
                    assert missing_snapshot.json() == {
                        "status": "not_saved",
                        "reason": "snapshot_missing",
                    }
        finally:
            deleted = await client.delete(f"/{index_name}")
            assert deleted.is_success or deleted.status_code == 404


# pylint: disable=too-many-statements
@pytest.mark.asyncio
async def test_direct_mysql_snapshot_upsert_and_run_query_contract(
    monkeypatch,
):
    connection = DatabaseConnection(_test_db_config())
    await connection.connect()
    run_id, attempt_id = str(uuid4()), str(uuid4())
    logical_span_id, request_span_id, tool_span_id = (
        str(uuid4()) for _ in range(3)
    )
    event_id = str(uuid4())
    approval_id = str(uuid4())
    content_scope = ContentScope(
        "swe",
        "agentobs-integration",
        "tenant-test",
        "agent-test",
    )
    snapshot_time = datetime(2026, 12, 6, 12, 0, 1)
    model_input = ModelDocument(
        content_scope,
        "chat-test",
        run_id,
        attempt_id,
        logical_span_id,
        "input",
        snapshot_time,
    )
    model_output = ModelDocument(
        content_scope,
        "chat-test",
        run_id,
        attempt_id,
        logical_span_id,
        "output",
        snapshot_time,
    )
    tool_input = ToolDocument(
        content_scope,
        "chat-test",
        run_id,
        attempt_id,
        tool_span_id,
        "input",
        snapshot_time,
        "shell",
    )
    tool_output = ToolDocument(
        content_scope,
        "chat-test",
        run_id,
        attempt_id,
        tool_span_id,
        "output",
        snapshot_time,
        "shell",
    )
    approval_request = ApprovalDocument(
        content_scope,
        "chat-test",
        approval_id,
        "requested",
        snapshot_time,
    )
    approval_decision = ApprovalDocument(
        content_scope,
        "chat-test",
        approval_id,
        "resolved",
        datetime(2026, 12, 6, 12, 0, 3),
    )
    schema_ready = False
    try:
        await _install_schema_if_missing(connection)
        store = ObservabilityStore(connection)
        schema_ready = (await store.readiness())["ready"]
        assert schema_ready

        async with connection.transaction() as tx:
            run_values = (
                run_id,
                b"swe",
                b"agentobs-integration",
                b"tenant-test",
                b"agent-test",
                b"chat-test",
                b"question-test",
                b"session-test",
                None,
                1,
                1,
                "2026-12-06 12:00:00.000000",
                None,
                "running",
                "complete",
                None,
                None,
                "{}",
            )
            run_sql = (
                "INSERT INTO swe_agentobs_runs (run_id,service_unit_key,source_key,"
                "tenant_key,agent_key,chat_key,root_question_key,session_key,"
                "predecessor_run_id,capture_enabled,content_capture_enabled,"
                "started_at,ended_at,status,quality,terminal_fact_source,"
                "duration_us,metadata_text) VALUES ("
                + ",".join(["%s"] * len(run_values))
                + ") ON DUPLICATE KEY UPDATE service_unit_key=VALUES(service_unit_key),"
                "source_key=VALUES(source_key),tenant_key=VALUES(tenant_key),"
                "agent_key=VALUES(agent_key),chat_key=VALUES(chat_key),"
                "root_question_key=VALUES(root_question_key),session_key=VALUES(session_key),"
                "predecessor_run_id=VALUES(predecessor_run_id),"
                "capture_enabled=VALUES(capture_enabled),"
                "content_capture_enabled=VALUES(content_capture_enabled),"
                "started_at=VALUES(started_at),ended_at=VALUES(ended_at),"
                "status=VALUES(status),quality=VALUES(quality),"
                "terminal_fact_source=VALUES(terminal_fact_source),"
                "duration_us=VALUES(duration_us),metadata_text=VALUES(metadata_text)"
            )
            await tx.execute(run_sql, run_values)
            accepted_runs = await store.list_runs(
                service_unit_id="swe",
                source_ids=["agentobs-integration"],
                limit=10,
            )
            assert len(accepted_runs) == 1
            assert accepted_runs[0]["run_id"] == run_id
            assert accepted_runs[0]["status"] == "running"
            attempt_values = (
                attempt_id,
                run_id,
                1,
                None,
                approval_id.encode(),
                "2026-12-06 12:00:00.000000",
                None,
                "running",
                1,
                None,
                "{}",
            )
            attempt_sql = (
                "INSERT INTO swe_agentobs_attempts (attempt_id,run_id,"
                "attempt_index,predecessor_attempt_id,approval_request_key,"
                "started_at,ended_at,status,content_capture_enabled,duration_us,"
                "metadata_text) VALUES ("
                + ",".join(["%s"] * len(attempt_values))
                + ") ON DUPLICATE KEY UPDATE run_id=VALUES(run_id),"
                "attempt_index=VALUES(attempt_index),"
                "predecessor_attempt_id=VALUES(predecessor_attempt_id),"
                "approval_request_key=VALUES(approval_request_key),"
                "started_at=VALUES(started_at),ended_at=VALUES(ended_at),"
                "status=VALUES(status),"
                "content_capture_enabled=VALUES(content_capture_enabled),"
                "duration_us=VALUES(duration_us),metadata_text=VALUES(metadata_text)"
            )
            await tx.execute(attempt_sql, attempt_values)
            span_placeholders = ",".join(["%s"] * len(_SPAN_COLUMNS))
            span_updates = ",".join(
                f"{column}=VALUES({column})" for column in _SPAN_COLUMNS[1:]
            )
            span_sql = (
                "INSERT INTO swe_agentobs_spans ("
                + ",".join(_SPAN_COLUMNS)
                + f") VALUES ({span_placeholders}) ON DUPLICATE KEY UPDATE "
                + span_updates
            )
            span_snapshots = (
                _span_snapshot(
                    logical_span_id,
                    run_id,
                    attempt_id,
                    "LLM",
                    "chat",
                    "client",
                    "Model call",
                    status="succeeded",
                    ended_at="2026-12-06 12:00:02.000000",
                    duration_us=1_000_000,
                    model_input_es_doc_id=model_input.document_id,
                    model_output_es_doc_id=model_output.document_id,
                ),
                _span_snapshot(
                    request_span_id,
                    run_id,
                    attempt_id,
                    "LLM",
                    "request_attempt",
                    "client",
                    "Model request",
                    status="running",
                    ended_at=None,
                    quality="partial",
                ),
                _span_snapshot(
                    request_span_id,
                    run_id,
                    attempt_id,
                    "LLM",
                    "request_attempt",
                    "client",
                    "Model request",
                    status="succeeded",
                    ended_at="2026-12-06 12:00:02.000000",
                    input_tokens=7,
                    output_tokens=11,
                    duration_us=1_000_000,
                ),
                _span_snapshot(
                    tool_span_id,
                    run_id,
                    attempt_id,
                    "Tool",
                    "tool",
                    "internal",
                    "shell",
                    tool_key="shell",
                    status="failed",
                    ended_at="2026-12-06 12:00:02.000000",
                    has_error=1,
                    error_type="RuntimeError",
                    duration_us=1_000_000,
                    tool_input_es_doc_id=tool_input.document_id,
                    tool_output_es_doc_id=tool_output.document_id,
                ),
            )
            for snapshot in span_snapshots:
                await tx.execute(span_sql, snapshot)
            event_sql = (
                "INSERT IGNORE INTO swe_agentobs_events (event_id,schema_version,"
                "event_name,entity_kind,entity_id,phase_key,local_seq,run_id,"
                "attempt_id,service_unit_key,source_key,tenant_key,agent_key,"
                "approval_request_id,occurred_at,producer_id,content_state,"
                "es_doc_id,metadata_text) VALUES ("
                + ",".join(["%s"] * 19)
                + ")"
            )
            event_values = (
                event_id,
                2,
                "approval.requested",
                "approval",
                approval_id,
                "requested",
                0,
                run_id,
                attempt_id,
                b"swe",
                b"agentobs-integration",
                b"tenant-test",
                b"agent-test",
                approval_id,
                "2026-12-06 12:00:01.000000",
                "mysql-integration-test",
                "queued",
                approval_request.document_id,
                '{"fact_type":"requested"}',
            )
            assert await tx.execute(event_sql, event_values) == 1
            assert await tx.execute(event_sql, event_values) == 0
            waiting_values = list(run_values)
            waiting_values[13] = "waiting_approval"
            await tx.execute(run_sql, tuple(waiting_values))
            waiting_runs = await store.list_runs(
                service_unit_id="swe",
                source_ids=["agentobs-integration"],
                limit=10,
            )
            assert waiting_runs[0]["status"] == "waiting_approval"

            resolved_event_id = str(uuid4())
            resolved_event_values = (
                resolved_event_id,
                2,
                "approval.resolved",
                "approval",
                approval_id,
                "resolved",
                0,
                run_id,
                attempt_id,
                b"swe",
                b"agentobs-integration",
                b"tenant-test",
                b"agent-test",
                approval_id,
                "2026-12-06 12:00:03.000000",
                "mysql-integration-test",
                "queued",
                approval_decision.document_id,
                '{"decision":"approved"}',
            )
            assert await tx.execute(event_sql, resolved_event_values) == 1

            terminal_values = list(run_values)
            terminal_values[12] = "2026-12-06 12:00:02.000000"
            terminal_values[13] = "succeeded"
            terminal_values[16] = 2_000_000
            await tx.execute(run_sql, tuple(terminal_values))
            terminal_attempt = list(attempt_values)
            terminal_attempt[6] = "2026-12-06 12:00:02.000000"
            terminal_attempt[7] = "succeeded"
            terminal_attempt[9] = 2_000_000
            await tx.execute(attempt_sql, tuple(terminal_attempt))

        runs = await store.list_runs(
            service_unit_id="swe",
            source_ids=["agentobs-integration"],
            limit=10,
        )
        assert len(runs) == 1
        assert runs[0]["run_id"] == run_id
        assert runs[0]["status"] == "succeeded"
        assert (runs[0]["llm_calls"], runs[0]["request_attempt_count"]) == (
            1,
            1,
        )
        assert (runs[0]["input_tokens"], runs[0]["output_tokens"]) == (7, 11)
        assert (runs[0]["tool_calls"], runs[0]["error_span_count"]) == (1, 1)
        assert (
            await store.list_runs(
                service_unit_id="swe",
                source_ids=["other-source"],
                limit=10,
            )
            == []
        )
        attempts = await store.list_attempts(run_id=run_id)
        assert attempts[0]["approval_request_key"].decode() == approval_id
        spans = await store.list_spans(run_id=run_id)
        assert len(spans) == 3
        logical_span = next(
            span for span in spans if span["span_id"] == logical_span_id
        )
        tool_span = next(
            span for span in spans if span["span_id"] == tool_span_id
        )
        assert logical_span["model_input_state"] == "queued"
        assert logical_span["model_input_es_doc_id"] == model_input.document_id
        assert logical_span["model_output_state"] == "queued"
        assert (
            logical_span["model_output_es_doc_id"] == model_output.document_id
        )
        assert tool_span["tool_input_state"] == "queued"
        assert tool_span["tool_input_es_doc_id"] == tool_input.document_id
        assert tool_span["tool_output_state"] == "queued"
        assert tool_span["tool_output_es_doc_id"] == tool_output.document_id
        assert tool_span["tool_key"].decode() == "shell"
        events = await store.list_events(
            run_id=run_id,
            source_ids=["agentobs-integration"],
            limit=1,
        )
        assert len(events) == 1
        assert events[0]["event_name"] == "approval.resolved"
        previous_page = await store.list_events(
            run_id=run_id,
            source_ids=["agentobs-integration"],
            limit=1,
            before=(events[0]["occurred_at"], events[0]["event_id"]),
        )
        assert len(previous_page) == 1
        assert previous_page[0]["event_id"] == event_id
        assert previous_page[0]["content_state"] == "queued"
        assert previous_page[0]["es_doc_id"] == approval_request.document_id
        assert events[0]["es_doc_id"] == approval_decision.document_id
        await _verify_content_api(
            monkeypatch,
            store,
            run_id,
            logical_span_id,
            tool_span_id,
            (event_id, resolved_event_id),
            (
                model_input,
                model_output,
                tool_input,
                tool_output,
                approval_request,
                approval_decision,
            ),
        )
    finally:
        if connection.is_connected and schema_ready:
            async with connection.transaction() as tx:
                await tx.execute(
                    "DELETE FROM swe_agentobs_events WHERE run_id=%s",
                    (run_id,),
                )
                await tx.execute(
                    "DELETE FROM swe_agentobs_spans WHERE run_id=%s",
                    (run_id,),
                )
                await tx.execute(
                    "DELETE FROM swe_agentobs_attempts WHERE run_id=%s",
                    (run_id,),
                )
                await tx.execute(
                    "DELETE FROM swe_agentobs_runs WHERE run_id=%s",
                    (run_id,),
                )
        if connection.is_connected:
            await connection.close()
