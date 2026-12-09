# -*- coding: utf-8 -*-
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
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


def tool():
    return ToolDocument(
        SCOPE,
        "chat",
        "run",
        "attempt",
        "span",
        "input",
        NOW,
        "shell",
    )


def approval():
    return ApprovalDocument(SCOPE, "chat", "approval-id", "requested", NOW)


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

    tool_document = tool()
    approval_document = approval()
    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(client) as store:
            tool_reservation = store.reserve(tool_document)
            approval_reservation = store.reserve(approval_document)
            assert tool_reservation and approval_reservation
            assert tool_reservation.grow(1024)
            assert approval_reservation.grow(1024)
            assert tool_reservation.submit({"payload": {"command": "pwd"}})
            assert approval_reservation.submit(
                {"content": {"decision": "approved"}},
            )
            await store.join()
            assert await store.read_tool(tool_document) == {
                "payload": {"command": "pwd"},
            }
            assert await store.read_approval(approval_document) == {
                "content": {"decision": "approved"},
            }
    assert len(writes) == 2
    by_kind = {item["doc_kind"]: item for item in writes}
    assert {item["partition_at"] for item in writes} == {
        "2026-11-30T17:00:00",
    }
    assert by_kind["tool_io"]["tool_key"] == "shell"
    assert by_kind["approval_context"]["approval_request_id"] == "approval-id"
    assert by_kind["approval_context"]["fact_type"] == "requested"


@pytest.mark.asyncio
async def test_conditionally_writes_mixed_documents_in_submission_order(
    monkeypatch,
):
    claims = []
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
            write = store._write

            async def record_claim(item):
                claims.append(item.reservation.document.kind)
                await write(item)

            monkeypatch.setattr(store, "_write", record_claim)
            contents = {"messages": [{"content": "原值"}]}
            occurred_at = NOW.replace(microsecond=123456)
            documents = [
                (model(), contents),
                (approval(), {"content": {"command": "pwd"}}),
                (tool(), {"payload": {"command": "pwd"}}),
                (chat(), {"text": "visible"}),
                (model(), contents),
            ]
            reservations = [
                store.reserve(replace(document, occurred_at=occurred_at))
                for document, _ in reversed(documents)
            ]
            for lease, (_, payload) in zip(reversed(reservations), documents):
                assert lease.grow(256)
                assert lease.submit(payload)
            await store.join()
            assert len(writes) == len(documents)
            assert claims == [
                "model_io",
                "approval_context",
                "tool_io",
                "chat_message",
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
async def test_releases_budget_after_write_timeout():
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
@pytest.mark.parametrize("document", [chat(), model(), tool(), approval()])
async def test_any_document_kind_can_use_the_default_budget(document):
    async with httpx.AsyncClient() as client:
        async with ContentStore(client) as store:
            reservation = store.reserve(document)
            # A capture can account for temporary copies as well as its
            # retained payload. No large payload is needed to test the ledger.
            budget = 157_286_400
            size = (budget - store.reserved_bytes) // 3
            assert reservation.grow(size)
            assert budget - 3 < store.reserved_bytes <= budget
            assert not reservation.grow(1)
            assert store.reserved_bytes == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("document", "mib"),
    [
        (chat(), 1),
        (model(), 16),
        (replace(model(), direction="output"), 4),
        (tool(), 16),
        (replace(tool(), direction="output"), 4),
        (approval(), 16),
        (replace(approval(), fact_type="decision"), 4),
    ],
)
async def test_shared_budget_preserves_document_size_limit(document, mib):
    async with httpx.AsyncClient() as client:
        async with ContentStore(client) as store:
            assert document.body_limit == mib * 1024 * 1024
            reservation = store.reserve(document)
            assert reservation.grow(document.body_limit + 1)
            text = "x" * document.body_limit
            assert not reservation.submit({"text": text})
            assert reservation.oversize
            assert store.reserved_bytes == 0


@pytest.mark.asyncio
async def test_model_capture_keeps_output_after_input_exhausts_budget(
    monkeypatch,
):
    from swe.observability import model_io

    written = []

    def handler(request):
        written.append(json.loads(request.content))
        return httpx.Response(201)

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(client, budget_bytes=4096) as store:
            monkeypatch.setattr(model_io, "get_content_store", lambda: store)
            context = SimpleNamespace(
                scope=SCOPE,
                model_io_enabled=True,
                business_ref={"chat_id": "chat"},
                obs_run_id="run",
                obs_attempt_id="attempt",
            )
            capture = model_io.ModelCapture(
                SimpleNamespace(
                    _context=context,
                    span_id="span",
                    _started_at=NOW.isoformat(),
                ),
            )
            capture.input([{"content": "x" * 4096}], (), {})
            capture.observe({"content": "answer"})
            capture.finish(complete=True)

            assert capture.direction_states() == {
                "model_io_input_state": "dropped",
                "model_io_output_state": "queued",
                "model_io_output_es_doc_id": replace(
                    model(),
                    direction="output",
                ).document_id,
            }
            await store.join()
            assert [body["direction"] for body in written] == ["output"]
            assert store.reserved_bytes == 0


@pytest.mark.asyncio
async def test_shared_budget_covers_capture_queue_and_write(monkeypatch):
    from swe.performance_metrics import METRICS

    dropped = []
    monkeypatch.setattr(
        METRICS,
        "record_content_drop",
        lambda *args: dropped.append(args),
    )
    entered = asyncio.Event()
    finish = asyncio.Event()

    async def handler(request):
        assert request.method == "PUT"
        entered.set()
        await finish.wait()
        return httpx.Response(409)

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(client, budget_bytes=8192) as store:
            writing = store.reserve(model())
            assert writing.grow(400)
            assert writing.submit({"messages": []})
            await asyncio.wait_for(entered.wait(), 1)
            assert store.reserved_bytes == 2224

            queued = store.reserve(chat())
            assert queued.grow(300)
            assert queued.submit({"text": "visible"})
            capturing = store.reserve(tool())
            assert capturing.grow(300)
            assert store.reserved_bytes == 6072

            rejected = store.reserve(approval())
            assert rejected.grow(365)
            assert store.reserved_bytes == 8191
            assert not rejected.grow(1)
            assert store.reserved_bytes == 6072
            assert dropped == [("approval_context", "budget")]

            finish.set()
            await store.join()
            assert store.reserved_bytes == 1924
            assert capturing.submit({"command": "pwd"})
            await store.join()
            assert store.reserved_bytes == 0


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
