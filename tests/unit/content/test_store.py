# -*- coding: utf-8 -*-
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest

from swe.content import search
from swe.content.store import (
    ChatDocument,
    ContentIdentityMismatch,
    ContentScope,
    ContentStore,
    ContentUnavailable,
    ModelDocument,
    ToolDocument,
    ApprovalDocument,
    start_content_store,
    stop_content_store,
)

SCOPE = ContentScope("service", "source", "tenant", "agent")
NOW = datetime(2026, 12, 1, 1, tzinfo=timezone(timedelta(hours=8)))


def model(span="span"):
    return ModelDocument(SCOPE, "chat", "run", "attempt", span, "input", NOW)


def search_response(document_id, source=None, fields=None):
    hit = {"_id": document_id}
    if source is not None:
        hit["_source"] = source
    if fields is not None:
        hit["fields"] = fields
    return {
        "timed_out": False,
        "_shards": {"failed": 0},
        "hits": {"hits": [hit]},
    }


def chat():
    return ChatDocument(SCOPE, "chat", "user", "message", "assistant", NOW)


@pytest.mark.asyncio
async def test_tool_and_approval_documents_round_trip_with_stable_identity():
    stored = {}
    writes = []

    def handler(request):
        path = request.url.path
        if request.method == "PUT":
            document = json.loads(request.content)
            writes.append(document)
            stored[path] = document
            return httpx.Response(201)
        document_id = json.loads(request.content)["query"]["ids"]["values"][0]
        return httpx.Response(
            200,
            json=search_response(
                document_id,
                stored[f"/swe-content-v1/_doc/{document_id}"],
            ),
        )

    tool = ToolDocument(
        SCOPE,
        "chat",
        "run",
        "attempt",
        "span",
        "input",
        NOW,
        "shell",
    )
    approval = ApprovalDocument(
        SCOPE,
        "chat",
        "approval-id",
        "requested",
        NOW,
    )
    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(client) as store:
            tool_reservation = store.reserve(tool)
            approval_reservation = store.reserve(approval)
            assert tool_reservation and approval_reservation
            assert tool_reservation.grow(1024)
            assert approval_reservation.grow(1024)
            assert tool_reservation.submit({"payload": {"command": "pwd"}})
            assert approval_reservation.submit(
                {"content": {"decision": "approved"}},
            )
            await store.join()
            assert await store.read_tool(tool) == {
                "payload": {"command": "pwd"},
            }
            assert await store.read_approval(approval) == {
                "content": {"decision": "approved"},
            }
    assert [item["doc_kind"] for item in writes] == [
        "tool_io",
        "approval_context",
    ]
    assert {item["partition_at"] for item in writes} == {
        "2026-11-30T17:00:00",
    }
    assert writes[0]["tool_key"] == "shell"
    assert writes[1]["approval_request_id"] == "approval-id"
    assert writes[1]["fact_type"] == "requested"


@pytest.mark.asyncio
async def test_conditionally_writes_chat_before_model_and_reads_by_template():
    writes = []
    stored = {}

    def handler(request):
        path = request.url.path
        assert path.startswith("/swe-content-v1/_doc/")
        if request.method == "PUT":
            assert dict(request.url.params) == {"op_type": "create"}
            document = json.loads(request.content)
            writes.append(document)
            if path in stored:
                return httpx.Response(409)
            stored[path] = document
            return httpx.Response(201)
        document_id = json.loads(request.content)["query"]["ids"]["values"][0]
        return httpx.Response(
            200,
            json=search_response(
                document_id,
                stored[f"/swe-content-v1/_doc/{document_id}"],
            ),
        )

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(client) as store:
            contents = {"messages": [{"content": "原值"}]}
            occurred_at = NOW.replace(microsecond=123456)
            for document, payload in [
                (model(), contents),
                (chat(), {"text": "visible"}),
                (model(), contents),
            ]:
                lease = store.reserve(
                    replace(document, occurred_at=occurred_at),
                )
                assert lease.grow(256)
                assert lease.submit(payload)
            await store.join()
            assert [item["doc_kind"] for item in writes] == [
                "chat_message",
                "model_io",
                "model_io",
            ]
            assert {item["partition_at"] for item in writes} == {
                "2026-11-30T17:00:00",
            }
            assert {item["occurred_at"] for item in writes} == {
                "2026-11-30T17:00:00.123456+00:00",
            }
            assert await store.read_model(model()) == contents
            stored[f"/swe-content-v1/_doc/{model().document_id}"][
                "tenant_id"
            ] = "different"
            with pytest.raises(ContentIdentityMismatch):
                await store.read_model(model())


@pytest.mark.asyncio
async def test_model_media_manifest_avoids_body_and_falls_back_for_old_documents():
    document = model()
    stored = {}
    reads = []
    payload = {
        "messages": [
            {"type": "image", "media_reference": "/uploads/example.png"},
        ],
    }

    def handler(request):
        if request.method == "PUT":
            assert (
                request.url.path
                == f"/test-content/_doc/{document.document_id}"
            )
            stored.update(json.loads(request.content))
            return httpx.Response(201)
        assert request.url.path == "/test-content/_doc/_search"
        body = json.loads(request.content)
        reads.append(body)
        if body["_source"] is False:
            manifest = stored.get("model_media_manifest")
            fields = {"model_media_manifest": [manifest]} if manifest else {}
            return httpx.Response(
                200,
                json=search_response(document.document_id, fields=fields),
            )
        return httpx.Response(
            200,
            json=search_response(document.document_id, stored),
        )

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(
            client,
            index_template="test-content",
        ) as store:
            lease = store.reserve(document)
            assert lease.grow(512)
            assert lease.submit(payload)
            await store.join()

            assert await store.model_contains_media(
                document,
                "/uploads/example.png",
            )
            assert not await store.model_contains_media(
                document,
                "/uploads/other.png",
            )
            restricted = {
                "size": 2,
                "query": {"ids": {"values": [document.document_id]}},
                "_source": False,
                "stored_fields": ["model_media_manifest"],
            }
            assert reads == [restricted, restricted]

            manifest = json.loads(stored["model_media_manifest"])
            manifest["identity"] = "different"
            stored["model_media_manifest"] = json.dumps(manifest)
            with pytest.raises(ContentIdentityMismatch):
                await store.model_contains_media(
                    document,
                    "/uploads/example.png",
                )
            assert reads[-1] == restricted

            stored.pop("model_media_manifest")
            assert await store.model_contains_media(
                document,
                "/uploads/example.png",
            )
            assert reads[-2:] == [
                restricted,
                {
                    "size": 2,
                    "query": {"ids": {"values": [document.document_id]}},
                    "_source": True,
                },
            ]


@pytest.mark.asyncio
async def test_releases_budget_after_timeout_and_reserves_capacity_for_chat():
    attempts = []

    async def handler(request):
        attempts.append(request.method)
        await asyncio.sleep(10)

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(
            client,
            budget_bytes=8192,
            chat_reserve_bytes=4096,
            timeout=0.01,
        ) as store:
            too_large = store.reserve(model("large"))
            assert not too_large.grow(8192)
            capture = store.reserve(model())
            assert capture.grow(700)
            assert capture.submit({"messages": []})
            message = store.reserve(chat())
            assert message.grow(800)
            assert message.submit({"text": "visible"})
            await store.join()
            assert attempts == ["PUT", "PUT"]
            assert store.reserved_bytes == 0
            with pytest.raises(ContentUnavailable):
                await store.read_model(model())
            assert attempts == ["PUT", "PUT", "POST"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    ["duplicate", "shard", "timeout", "wrong_id"],
)
async def test_document_search_rejects_incomplete_or_ambiguous_results(
    failure,
):
    document = model()
    result = search_response(document.document_id, document.identity)
    if failure == "duplicate":
        result["hits"]["hits"].append(result["hits"]["hits"][0])
    elif failure == "shard":
        result["_shards"]["failed"] = 1
    elif failure == "timeout":
        result["timed_out"] = True
    else:
        result["hits"]["hits"][0]["_id"] = "wrong"
    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json=result),
        ),
    ) as client:
        async with ContentStore(client) as store:
            with pytest.raises(ContentUnavailable):
                await store.read_model(document)


@pytest.mark.asyncio
async def test_tool_content_cannot_use_capacity_reserved_for_chat():
    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(lambda _: httpx.Response(201)),
    ) as client:
        async with ContentStore(
            client,
            budget_bytes=8192,
            chat_reserve_bytes=4096,
        ) as store:
            tool = ToolDocument(
                SCOPE,
                "chat",
                "run",
                "attempt",
                "span",
                "input",
                NOW,
                "shell",
            )
            tool_reservation = store.reserve(tool)
            assert not tool_reservation.grow(1400)

            chat_reservation = store.reserve(chat())
            assert chat_reservation.grow(1300)
            assert chat_reservation.submit({"text": "visible"})

            remaining_tool = store.reserve(
                ToolDocument(
                    SCOPE,
                    "chat",
                    "run",
                    "attempt",
                    "second-span",
                    "input",
                    NOW,
                    "shell",
                ),
            )
            assert remaining_tool.grow(100)
            assert remaining_tool.submit({"command": "pwd"})
            await store.join()


@pytest.mark.asyncio
async def test_missing_document_is_distinct_from_missing_service_route():
    responses = iter(
        [
            httpx.Response(
                200,
                json={
                    "timed_out": False,
                    "_shards": {"failed": 0},
                    "hits": {"hits": []},
                },
            ),
            httpx.Response(
                404,
                json={"error": {"type": "index_not_found_exception"}},
            ),
            httpx.Response(404, text="unknown gateway route"),
        ],
    )
    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(lambda _: next(responses)),
    ) as client:
        async with ContentStore(client) as store:
            assert await store.read_model(model()) is None
            with pytest.raises(ContentUnavailable):
                await store.read_model(model())
            with pytest.raises(ContentUnavailable):
                await store.read_model(model())


@pytest.mark.asyncio
async def test_transfer_exception_and_encoded_overflow_do_not_stop_writer():
    attempted = []

    def handler(request):
        attempted.append(request.url.path)
        if len(attempted) == 1:
            raise RuntimeError("transport failure")
        return httpx.Response(201)

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(client) as store:
            for span, text in [
                ("large", "\0" * 2048),
                ("failed", "first"),
                ("succeeded", "survives"),
            ]:
                lease = store.reserve(model(span))
                assert lease.grow(len(text) * 4 + 400)
                assert lease.submit({"text": text})
            await asyncio.wait_for(store.join(), 1)
            assert attempted == [
                f"/swe-content-v1/_doc/{model(span).document_id}"
                for span in ("failed", "succeeded")
            ]
            assert store.reserved_bytes == 0


@pytest.mark.asyncio
async def test_cross_day_revision_sends_original_partition_and_external_version(
    monkeypatch,
):
    original = chat()
    revised = replace(
        original,
        occurred_at=NOW + timedelta(days=1),
        initial_occurred_at=NOW,
        revision=3,
    )
    writes = []

    def handler(request):
        assert request.url.path == f"/test-content/_doc/{original.document_id}"
        writes.append((dict(request.url.params), json.loads(request.content)))
        return httpx.Response(201 if len(writes) == 1 else 409)

    monkeypatch.setenv("SWE_CONTENT_ELASTICSEARCH_URL", "http://es")
    monkeypatch.setenv(
        "SWE_CONTENT_ELASTICSEARCH_INDEX_TEMPLATE",
        "test-content",
    )
    monkeypatch.setattr(
        httpx,
        "AsyncHTTPTransport",
        lambda **_: httpx.MockTransport(handler),
    )
    store = await start_content_store()
    try:
        for document in (revised, replace(revised, revision=2), original):
            assert store.reserve(document).submit({"text": "body"})
        await store.join()
        assert [params for params, _ in writes] == [
            {"version_type": "external", "version": "3"},
            {"version_type": "external", "version": "2"},
            {"op_type": "create"},
        ]
        assert {item["partition_at"] for _, item in writes} == {
            "2026-11-30T17:00:00",
        }
        assert writes[0][1]["occurred_at"] == "2026-12-01T17:00:00+00:00"
    finally:
        await stop_content_store(store)


@pytest.mark.asyncio
@pytest.mark.parametrize("template", ["", "..", "_all", "a,b", "a/b", "a*"])
async def test_rejects_invalid_template_names(monkeypatch, template):
    monkeypatch.setenv("SWE_CONTENT_ELASTICSEARCH_URL", "http://es")
    monkeypatch.setenv("SWE_CONTENT_ELASTICSEARCH_INDEX_TEMPLATE", template)
    assert await start_content_store() is None


@pytest.mark.asyncio
async def test_search_uses_template_and_utc_partition_bounds(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 3, 23, 59, tzinfo=tz)

    monkeypatch.setattr(search, "datetime", Clock)

    def handler(request):
        assert request.url.path == "/test-content/_doc/_search"
        filters = json.loads(request.content)["query"]["bool"]["filter"]
        assert filters == [
            {"term": {"doc_kind": "chat_message"}},
            {"term": {"service_unit_id": "service"}},
            {"term": {"source_id": "source"}},
            {"term": {"tenant_id": "tenant"}},
            {"term": {"agent_id": "agent"}},
            {"term": {"user_id": "user"}},
            {
                "range": {
                    "partition_at": {
                        "gte": "2026-11-04T00:00:00+00:00",
                        "lt": "2026-12-04T00:00:00+00:00",
                    },
                },
            },
        ]
        return httpx.Response(404, json={"error": "template unavailable"})

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        store = ContentStore(client, index_template="test-content")
        with pytest.raises(ContentUnavailable):
            await store.search_messages(SCOPE, "user", "body", 0, 10)
