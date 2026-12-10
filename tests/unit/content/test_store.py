# -*- coding: utf-8 -*-
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event
from time import monotonic
from types import SimpleNamespace
import json

import httpx
import pytest

from swe.content import search
import swe.content.store as content_store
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
from swe.performance_metrics import METRICS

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
            {"role": "system", "content": "规则"},
            {"role": "user", "content": "hello"},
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
            fields = {
                field: [stored[field]]
                for field in body["stored_fields"]
                if field in stored
            }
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

            read_stats = {**restricted, "stored_fields": ["model_input_bytes"]}
            assert await store.read_model_input_bytes(document) == {
                "system": 6,
                "user": 5,
            }
            assert reads[-1] == read_stats
            stored.pop("model_input_bytes")
            assert await store.read_model_input_bytes(document) is None
            assert reads[-2:] == [read_stats, read_stats]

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
async def test_growing_reservation_preserves_extra_bytes():
    async with httpx.AsyncClient(base_url="http://es") as client:
        async with ContentStore(client) as store:
            reservation = store.reserve(model())
            assert reservation.replace_size(100, extra_bytes=400)
            before = store.reserved_bytes
            assert reservation.grow(10)
            assert store.reserved_bytes == before + 30
            assert reservation.grow(-10)
            assert store.reserved_bytes == before
            reservation.discard()
            assert store.reserved_bytes == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "metric",
    ["record_content_drop", "record_content_timing"],
)
async def test_writer_drains_when_metrics_fail(monkeypatch, metric):
    def fail_metric(*_args):
        raise ValueError("metric failed")

    attempts = []

    def handler(request):
        attempts.append(request.url.path)
        return httpx.Response(500)

    monkeypatch.setattr(METRICS, metric, fail_metric)
    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(client) as store:
            for index in range(3):
                reservation = store.reserve(model(str(index)))
                assert reservation.grow(1024)
                assert reservation.submit({"text": "snapshot"})

            await asyncio.wait_for(store.join(), 1)
            assert len(attempts) == 3
            assert store.reserved_bytes == 0


@pytest.mark.asyncio
async def test_encoder_survives_cancellation(monkeypatch):
    monkeypatch.setattr(content_store, "_WRITER_COUNT", 1)
    encoders = content_store._Encoders()
    started = Event()
    release = Event()
    queued_ran = Event()

    def blocking_encode():
        started.set()
        assert release.wait(2)
        return b"encoded"

    def queued_encode():
        queued_ran.set()
        return b"queued"

    try:
        running = encoders.submit(blocking_encode)
        assert await asyncio.to_thread(started.wait, 1)
        queued = encoders.submit(queued_encode)
        assert running.cancel()
        assert queued.cancel()
        await asyncio.sleep(0)
        release.set()
        assert (
            await asyncio.wait_for(encoders.submit(lambda: b"next"), 1)
            == b"next"
        )
        assert not queued_ran.is_set()
    finally:
        release.set()
        encoders.close()


@pytest.mark.asyncio
async def test_visibility_probe_survives_metrics_failure(monkeypatch):
    document = chat()

    async def search_document(*_args, **_kwargs):
        return {"_id": document.document_id}

    async def no_wait(_seconds):
        pass

    def fail_metric(*_args):
        raise ValueError("metric failed")

    monkeypatch.setattr(ContentStore, "_search_document", search_document)
    monkeypatch.setattr(asyncio, "sleep", no_wait)
    monkeypatch.setattr(METRICS, "record_content_timing", fail_metric)
    async with httpx.AsyncClient(base_url="http://es") as client:
        async with ContentStore(client) as store:
            await store._measure_visibility(document)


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
async def test_two_writers_hold_budget_until_both_are_idle():
    documents = [model("first"), tool(), approval(), chat()]
    entered = [asyncio.Event() for _ in documents]
    finish = [asyncio.Event() for _ in documents]
    attempts = []

    async def handler(request):
        assert request.method == "PUT"
        index = next(
            index
            for index, document in enumerate(documents)
            if request.url.path.endswith(f"/{document.document_id}")
        )
        attempts.append(index)
        entered[index].set()
        await finish[index].wait()
        return httpx.Response(409 if index == 1 else 201)

    mib = 1024 * 1024
    # Account for the base charge and estimate only a tiny body as test data.
    sizes = [mib * amount // 3 - 342 for amount in (30, 30, 50, 20)]
    charges = [1024 + 3 * size for size in sizes]
    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(client, timeout=3) as store:
            first, second, third, capture = [
                store.reserve(document) for document in documents
            ]
            for lease, size in zip((first, second, third, capture), sizes):
                assert lease.grow(size)
            for lease in (first, second, third):
                assert lease.submit({"body": "saved"})

            join = asyncio.create_task(store.join())
            await asyncio.wait_for(entered[0].wait(), 1)
            await asyncio.wait_for(entered[1].wait(), 1)
            assert not entered[2].is_set()
            assert not join.done()
            assert store.reserved_bytes == sum(charges)

            spare = store.reserve(model("spare"))
            assert spare.grow(20 * mib // 3 - 342)
            assert not spare.grow(10)
            assert store.reserved_bytes == sum(charges)

            finish[0].set()
            await asyncio.wait_for(entered[2].wait(), 1)
            assert store.reserved_bytes == sum(charges[1:])
            finish[2].set()
            await asyncio.sleep(0)
            assert not join.done()
            finish[1].set()
            await asyncio.wait_for(join, 1)
            assert sorted(attempts[:2]) == [0, 1]
            assert attempts[2:] == [2]
            assert store.reserved_bytes == charges[3]
            capture.discard()
            assert store.reserved_bytes == 0


@pytest.mark.asyncio
async def test_normal_close_drains_both_writers_before_stopping():
    documents = [model("first"), tool(), approval()]
    entered = [asyncio.Event() for _ in documents]
    finishes = [asyncio.Event() for _ in documents]
    attempts = []

    async def handler(request):
        index = next(
            index
            for index, document in enumerate(documents)
            if request.url.path.endswith(f"/{document.document_id}")
        )
        attempts.append(index)
        entered[index].set()
        await finishes[index].wait()
        return httpx.Response(201)

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        store = ContentStore(client, timeout=1)
        await store.__aenter__()
        try:
            for document in documents:
                reservation = store.reserve(document)
                assert reservation.grow(64)
                assert reservation.submit({"body": "saved"})
            await asyncio.wait_for(entered[0].wait(), 1)
            await asyncio.wait_for(entered[1].wait(), 1)

            close = asyncio.create_task(store.__aexit__(None, None, None))
            await asyncio.sleep(0)
            assert not store._accepting
            assert store.reserve(model("late")) is None
            assert not entered[2].is_set()

            finishes[0].set()
            await asyncio.wait_for(entered[2].wait(), 1)
            finishes[2].set()
            await asyncio.sleep(0)
            assert not close.done()
            finishes[1].set()
            await asyncio.wait_for(close, 1)
        finally:
            for finish in finishes:
                finish.set()

    assert sorted(attempts) == [0, 1, 2]
    assert store.reserved_bytes == 0


@pytest.mark.asyncio
async def test_writer_releases_each_outcome_once(monkeypatch):
    documents = {
        label: model(label)
        for label in (
            "success",
            "conflict",
            "http",
            "connection",
            "timeout",
            "encoding",
        )
    }
    by_path = {
        f"/swe-content-v1/_doc/{document.document_id}": label
        for label, document in documents.items()
    }
    attempted = []
    dropped = []
    written = []
    finished = []
    encode = content_store._Write.encode
    finish = content_store.Reservation._finish

    def encode_with_failure(item, deadline, stop):
        if item.reservation.document.span_id == "encoding":
            raise ValueError("invalid snapshot")
        return encode(item, deadline, stop)

    def record_finish(reservation, reason=None):
        document = reservation.document
        identifier = getattr(
            document,
            "span_id",
            getattr(document, "message_key", "unknown"),
        )
        finished.append((identifier, reservation._state, reason))
        finish(reservation, reason)

    async def handler(request):
        label = by_path[request.url.path]
        attempted.append(label)
        if label == "success":
            return httpx.Response(201)
        if label == "conflict":
            return httpx.Response(409)
        if label == "http":
            return httpx.Response(503)
        if label == "connection":
            raise httpx.ConnectError("connection failed", request=request)
        await asyncio.sleep(1)
        return httpx.Response(201)

    monkeypatch.setattr(content_store._Write, "encode", encode_with_failure)
    monkeypatch.setattr(content_store.Reservation, "_finish", record_finish)
    monkeypatch.setattr(
        METRICS,
        "record_content_drop",
        lambda kind, reason: dropped.append((kind, reason)),
    )
    monkeypatch.setattr(METRICS, "increment", written.append)

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(client, timeout=0.2) as store:
            for document in documents.values():
                reservation = store.reserve(document)
                assert reservation.grow(64)
                assert reservation.submit({"text": "snapshot"})

            oversized = chat()
            oversized_reservation = store.reserve(oversized)
            assert oversized_reservation.grow(oversized.body_limit + 1)
            assert not oversized_reservation.submit(
                {"text": "x" * oversized.body_limit},
            )

            await asyncio.wait_for(store.join(), 2)
            assert store.reserved_bytes == 0

    assert sorted(attempted) == sorted(documents.keys() - {"encoding"})
    assert sorted(dropped) == sorted(
        [
            ("model_io", "http"),
            ("model_io", "connection"),
            ("model_io", "timeout"),
            ("model_io", "encoding"),
            ("chat_message", "oversize"),
        ],
    )
    assert written == ["content_model_io_written"] * 2
    assert {span for span, _, _ in finished} == {
        *documents.keys(),
        "message",
    }
    assert len(finished) == len(documents) + 1


@pytest.mark.asyncio
async def test_timeout_close_cleans_queue_probe_and_inflight_writers(
    monkeypatch,
):
    entered = asyncio.Event()
    release = asyncio.Event()
    blocked_attempts = []
    queued_attempted = []
    dropped = []

    def probe():
        return replace(chat(), message_key="probe")

    blocked = [model("blocked-1"), model("blocked-2")]
    queued = model("queued")

    async def handler(request):
        if request.url.path.endswith(f"/{probe().document_id}"):
            return httpx.Response(201)
        if request.url.path.endswith(f"/{queued.document_id}"):
            queued_attempted.append(request.url.path)
            return httpx.Response(201)
        blocked_attempts.append(request.url.path)
        if len(blocked_attempts) == len(blocked):
            entered.set()
        await release.wait()
        return httpx.Response(201)

    monkeypatch.setattr(
        METRICS,
        "record_content_drop",
        lambda kind, reason: dropped.append((kind, reason)),
    )
    client = httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    )
    store = ContentStore(client, timeout=1)
    await store.__aenter__()
    try:
        assert store.reserve(probe()).submit({"text": "visible"})
        await store.join()
        visibility_probe = store._visibility_probe
        assert visibility_probe is not None
        assert not visibility_probe.done()

        for document in (*blocked, queued):
            reservation = store.reserve(document)
            assert reservation.grow(64)
            assert reservation.submit({"text": "snapshot"})
        await asyncio.wait_for(entered.wait(), 1)

        capture = store.reserve(model("capture"))
        assert capture.grow(2048)
        store._timeout = 0.05
        close_started = monotonic()
        await asyncio.wait_for(store.__aexit__(None, None, None), 1)
        assert monotonic() - close_started < 0.5
    finally:
        release.set()
        await client.aclose()

    assert visibility_probe.cancelled()
    assert sorted(blocked_attempts) == sorted(
        f"/swe-content-v1/_doc/{document.document_id}" for document in blocked
    )
    assert queued_attempted == []
    assert dropped == [
        ("model_io", "shutdown"),
        ("model_io", "shutdown"),
        ("model_io", "shutdown"),
    ]
    assert store.reserved_bytes == 1024 + 3 * 2048
    assert not capture.grow(1)
    assert store.reserved_bytes == 0


@pytest.mark.asyncio
async def test_close_returns_while_cancelled_encoder_still_owns_slot(
    monkeypatch,
):
    encoder_started = Event()
    release_encoder = Event()
    attempted = []
    encode = content_store._Write.encode

    def blocking_encode(item, deadline, stop):
        encoder_started.set()
        assert release_encoder.wait(2)
        return encode(item, deadline, stop)

    async def handler(request):
        attempted.append(request.url.path)
        return httpx.Response(201)

    monkeypatch.setattr(content_store._Write, "encode", blocking_encode)
    client = httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    )
    store = ContentStore(client, timeout=0.05)
    await store.__aenter__()
    try:
        reservation = store.reserve(model("slow-encoder"))
        assert reservation.grow(64)
        assert reservation.submit({"text": "snapshot"})
        await asyncio.wait_for(asyncio.to_thread(encoder_started.wait, 1), 1)

        await asyncio.wait_for(content_store.stop_content_store(store), 0.5)
        assert client.is_closed
        assert store.reserved_bytes > 0
        assert store._in_flight == 1

        release_encoder.set()
        await asyncio.wait_for(store.join(), 1)
        assert store.reserved_bytes == 0
        assert store._in_flight == 0
        assert attempted == []
    finally:
        release_encoder.set()
        await client.aclose()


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
            assert sorted(attempted) == sorted(
                f"/swe-content-v1/_doc/{model(span).document_id}"
                for span in ("failed", "succeeded")
            )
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
        by_revision = {
            params.get("version", "1"): (params, body)
            for params, body in writes
        }
        assert len(writes) == len(by_revision) == 3
        assert by_revision["3"][0] == {
            "version_type": "external",
            "version": "3",
        }
        assert by_revision["2"][0] == {
            "version_type": "external",
            "version": "2",
        }
        assert by_revision["1"][0] == {"op_type": "create"}
        assert {item["partition_at"] for _, item in writes} == {
            "2026-11-30T17:00:00",
        }
        assert (
            by_revision["3"][1]["occurred_at"] == "2026-12-01T17:00:00+00:00"
        )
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
