# -*- coding: utf-8 -*-
"""Content contract against disposable Elasticsearch."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
import re
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest

from swe.content.store import (
    ApprovalDocument,
    ChatDocument,
    ContentIdentityMismatch,
    ContentScope,
    ContentStore,
    ContentUnavailable,
    ModelDocument,
    ToolDocument,
)
from swe.performance_metrics import METRICS

_ES_URL = os.getenv("SWE_AGENTOBS_TEST_ES_URL")
pytestmark = pytest.mark.skipif(
    not _ES_URL,
    reason="set SWE_AGENTOBS_TEST_ES_URL to a disposable Elasticsearch endpoint",
)

_SCOPE = ContentScope(
    "swe-agentobs-contract-test",
    "agentobs-contract-test-source",
    "agentobs-contract-test-tenant",
    "agentobs-contract-test-agent",
)
_NOW = datetime(2026, 12, 6, 12, tzinfo=timezone(timedelta(hours=8)))


def _documents():
    return (
        ModelDocument(
            _SCOPE,
            "contract-test-chat",
            "run-model",
            "attempt",
            "span-model",
            "input",
            _NOW,
        ),
        ModelDocument(
            _SCOPE,
            "contract-test-chat",
            "run-model",
            "attempt",
            "span-model",
            "output",
            _NOW,
        ),
        ToolDocument(
            _SCOPE,
            "contract-test-chat",
            "run-tool",
            "attempt",
            "span-tool",
            "input",
            _NOW,
            "contract-test-tool",
        ),
        ToolDocument(
            _SCOPE,
            "contract-test-chat",
            "run-tool",
            "attempt",
            "span-tool",
            "output",
            _NOW,
            "contract-test-tool",
        ),
        ApprovalDocument(
            _SCOPE,
            "contract-test-chat",
            "approval-request-contract-test",
            "requested",
            _NOW,
        ),
        ApprovalDocument(
            _SCOPE,
            "contract-test-chat",
            "approval-request-contract-test",
            "resolved",
            _NOW,
        ),
    )


def _es_auth():
    username = os.getenv("SWE_AGENTOBS_TEST_ES_USERNAME")
    return (
        (username, os.getenv("SWE_AGENTOBS_TEST_ES_PASSWORD", ""))
        if username
        else None
    )


async def _assert_oversize_is_not_saved(store, document):
    if isinstance(document, ToolDocument):
        oversized = ToolDocument(
            _SCOPE,
            "contract-test-chat",
            f"oversize-{document.run_id}",
            "attempt",
            f"oversize-{document.span_id}",
            document.direction,
            _NOW,
            document.tool_key,
        )
    elif isinstance(document, ModelDocument):
        oversized = ModelDocument(
            _SCOPE,
            "contract-test-chat",
            f"oversize-{document.run_id}",
            "attempt",
            f"oversize-{document.span_id}",
            document.direction,
            _NOW,
        )
    else:
        oversized = ApprovalDocument(
            _SCOPE,
            "contract-test-chat",
            f"oversize-{document.approval_request_id}",
            document.fact_type,
            _NOW,
        )
    body_limit = document.body_limit
    reservation = store.reserve(oversized)
    assert reservation is not None
    assert reservation.grow(body_limit + 256)
    assert not reservation.submit({"content": "x" * (body_limit + 1)})
    assert reservation.oversize
    assert store.reserved_bytes == 0
    if isinstance(oversized, ToolDocument):
        assert await store.read_tool(oversized) is None
    elif isinstance(oversized, ApprovalDocument):
        assert await store.read_approval(oversized) is None
    else:
        assert await store.read_model(oversized) is None


async def _assert_late_chat_writes_preserve_newest(store, client, index_name):
    first = ChatDocument(
        _SCOPE,
        "chat",
        "user",
        "contract-chat",
        "assistant",
        _NOW,
    )
    latest = replace(
        first,
        revision=3,
        occurred_at=_NOW + timedelta(days=1),
        initial_occurred_at=_NOW,
    )
    older = replace(latest, revision=2)
    first_waiting = asyncio.Event()
    latest_written = asyncio.Event()
    puts = []
    written = []
    put = client.put

    async def delay_older_writes(path, *, params, content, **kwargs):
        if params == {"op_type": "create"}:
            first_waiting.set()
        if params.get("version") != "3":
            await latest_written.wait()
        response = await put(path, params=params, content=content, **kwargs)
        puts.append((path, params, json.loads(content), response.status_code))
        if params.get("version") == "3":
            latest_written.set()
        return response

    with (
        patch.object(client, "put", new=delay_older_writes),
        patch.object(METRICS, "increment", side_effect=written.append),
    ):
        assert store.reserve(first).submit({"text": "initial content"})
        await asyncio.wait_for(first_waiting.wait(), 1)
        assert store.reserve(latest).submit({"text": "latest content"})
        assert store.reserve(older).submit({"text": "older content"})
        await asyncio.wait_for(store.join(), 3)

    assert store.reserved_bytes == 0
    assert written == ["content_chat_message_written"] * 3
    assert len(puts) == 3
    assert puts[0][1] == {"version_type": "external", "version": "3"}
    assert puts[0][3] == 201
    assert {tuple(sorted(params.items())) for _, params, _, _ in puts[1:]} == {
        (("op_type", "create"),),
        (("version", "2"), ("version_type", "external")),
    }
    assert [status for _, _, _, status in puts[1:]] == [409, 409]
    assert {path for path, _, _, _ in puts} == {
        f"/{index_name}/_doc/{first.document_id}",
    }
    assert {body["partition_at"] for _, _, body, _ in puts} == {
        first.partition_at_text,
    }
    assert puts[0][2]["occurred_at"] != puts[0][2]["partition_at"]
    response = await client.post(f"/{index_name}/_refresh")
    response.raise_for_status()
    hit = await store._search_document(first)
    assert hit["_source"]["text"] == "latest content"
    response = await client.get(f"/{index_name}/_doc/{first.document_id}")
    response.raise_for_status()
    assert response.json()["_version"] == 3


@pytest.mark.asyncio
async def test_elasticsearch_content_write_read_identity_limits_and_failure_contract():
    index_prefix = os.getenv(
        "SWE_AGENTOBS_TEST_ES_INDEX_TEMPLATE",
        "swe-agentobs-contract-test",
    )
    if not re.fullmatch(
        r"swe-agentobs-contract-test[a-z0-9_-]*",
        index_prefix,
    ):
        raise RuntimeError(
            "Elasticsearch integration index must use the disposable test prefix",
        )
    index_name = f"{index_prefix}-{uuid4().hex}"

    async with httpx.AsyncClient(
        base_url=_ES_URL,
        auth=_es_auth(),
        transport=httpx.AsyncHTTPTransport(retries=0),
        follow_redirects=False,
        timeout=3,
        trust_env=False,
    ) as client:
        response = await client.put(
            f"/{index_name}",
            json={"settings": {"refresh_interval": "-1"}},
        )
        response.raise_for_status()
        try:
            async with ContentStore(
                client,
                index_template=index_name,
                timeout=3,
            ) as store:
                documents = _documents()
                payloads = (
                    {
                        "messages": [
                            {"role": "user", "content": "raw model input"},
                        ],
                    },
                    {
                        "choices": [
                            {"message": {"content": "raw model output"}},
                        ],
                    },
                    {"payload": {"command": "contract-test-command"}},
                    {"payload": {"stdout": "contract-test-output"}},
                    {"content": {"request": "contract-test-approval"}},
                    {"content": {"decision": "approved"}},
                )
                for document, payload in zip(documents, payloads):
                    reservation = store.reserve(document)
                    assert reservation is not None
                    assert reservation.grow(len(json.dumps(payload)) + 256)
                    assert reservation.submit(payload)
                await asyncio.wait_for(store.join(), 30)
                assert store.reserved_bytes == 0
                assert await store.read_model(documents[0]) is None
                response = await client.post(f"/{index_name}/_refresh")
                response.raise_for_status()
                assert await store.read_model(documents[0]) == payloads[0]
                assert await store.read_model(documents[1]) == payloads[1]
                assert await store.read_tool(documents[2]) == payloads[2]
                assert await store.read_tool(documents[3]) == payloads[3]
                assert await store.read_approval(documents[4]) == payloads[4]
                assert await store.read_approval(documents[5]) == payloads[5]

                mismatched = ModelDocument(
                    _SCOPE,
                    "contract-test-chat",
                    "run-model",
                    "another-attempt",
                    "span-model",
                    "input",
                    _NOW,
                )
                with pytest.raises(ContentIdentityMismatch):
                    await store.read_model(mismatched)

                for document in documents:
                    await _assert_oversize_is_not_saved(store, document)

                missing = ModelDocument(
                    _SCOPE,
                    "contract-test-chat",
                    "run-missing",
                    "attempt",
                    "span-missing",
                    "input",
                    _NOW,
                )
                assert await store.read_model(missing) is None
                await _assert_late_chat_writes_preserve_newest(
                    store,
                    client,
                    index_name,
                )

            unavailable_index = f"{index_prefix}-missing-{uuid4().hex}"
            async with ContentStore(
                client,
                index_template=unavailable_index,
                timeout=3,
            ) as store:
                with pytest.raises(ContentUnavailable):
                    await store.read_model(documents[0])
        finally:
            deleted = await client.delete(f"/{index_name}")
            assert deleted.is_success or deleted.status_code == 404
