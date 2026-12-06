# -*- coding: utf-8 -*-
"""Model, tool, and approval content contract against disposable Elasticsearch."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os

import httpx
import pytest

from swe.content.store import (
    ApprovalDocument,
    ContentIdentityMismatch,
    ContentScope,
    ContentStore,
    ModelDocument,
    ToolDocument,
)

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


@pytest.mark.asyncio
async def test_elasticsearch_content_write_read_identity_limits_and_failure_contract():
    template = os.getenv(
        "SWE_AGENTOBS_TEST_ES_INDEX_TEMPLATE",
        "swe-agentobs-contract-test-v1",
    )
    if not template.startswith("swe-agentobs-contract-test"):
        raise RuntimeError(
            "Elasticsearch integration index template must use the disposable test prefix",
        )

    async with httpx.AsyncClient(
        base_url=_ES_URL,
        auth=(
            (
                os.environ["SWE_AGENTOBS_TEST_ES_USERNAME"],
                os.environ["SWE_AGENTOBS_TEST_ES_PASSWORD"],
            )
            if os.getenv("SWE_AGENTOBS_TEST_ES_USERNAME")
            else None
        ),
        transport=httpx.AsyncHTTPTransport(retries=0),
        follow_redirects=False,
        timeout=3,
        trust_env=False,
    ) as client:
        async with ContentStore(
            client,
            index_template=template,
            timeout=3,
        ) as store:
            documents = _documents()
            payloads = (
                {"messages": [{"role": "user", "content": "raw model input"}]},
                {"choices": [{"message": {"content": "raw model output"}}]},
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

            oversized = ModelDocument(
                _SCOPE,
                "contract-test-chat",
                "run-oversized",
                "attempt",
                "span-oversized",
                "input",
                _NOW,
            )
            oversized_reservation = store.reserve(oversized)
            assert oversized_reservation is not None
            oversized_size = 17 * 1024 * 1024
            assert oversized_reservation.grow(oversized_size)
            assert not oversized_reservation.submit(
                {"content": "x" * oversized_size},
            )
            assert oversized_reservation.oversize
            assert store.reserved_bytes == 0
            assert await store.read_model(oversized) is None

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
