# -*- coding: utf-8 -*-
import io
import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel

from swe.content import store as content
from swe.observability.context import bind_context
from swe.observability.emitter import JsonlEmitter
from swe.observability.instrumentation import (
    Observability,
    ObservabilityModelWrapper,
)
from swe.observability.models import Scope, ObservabilityContext


@pytest.mark.asyncio
async def test_model_io_capture_preserves_input_and_result(monkeypatch):
    from swe.observability import model_io

    documents = []

    class Reservation:
        def __init__(self, document):
            self.document = document
            self.oversize = False

        def grow(self, size):
            return True

        def submit(self, payload, *, json_size=None):
            documents.append(payload)
            return True

        def discard(self, reason="capture"):
            pass

    class Store:
        def reserve(self, document):
            return Reservation(document)

    monkeypatch.setenv("SWE_AGENTOBS_CONTENT_ENABLED", "true")
    monkeypatch.setattr(model_io, "get_content_store", Store)
    monkeypatch.setattr(
        "swe.observability.instrumentation.default_emitter",
        lambda: JsonlEmitter(stream=io.StringIO()),
    )

    class Answer(BaseModel):
        value: str

    class Model:
        stream = False

        async def __call__(self, messages, **kwargs):
            return SimpleNamespace(
                content=[{"type": "text", "text": "answer"}],
            )

    context = (
        Observability()
        .admit_run(
            scope=Scope("svc", "source", "tenant", "agent"),
            business_ref={"chat_id": "chat"},
            enabled=True,
        )
        .new_attempt()
    )
    assert ObservabilityContext.from_carrier(
        context.to_carrier(),
    ).model_io_enabled
    with bind_context(context):
        await ObservabilityModelWrapper(
            Model(),
            provider_key="p",
            model_key="m",
        )(
            [{"role": "user", "content": "question"}],
            tools=[{"name": "tool"}],
            structured_model=Answer,
        )
    assert documents[0]["messages"][0]["content"] == "question"
    assert documents[0]["kwargs"]["tools"][0]["name"] == "tool"
    assert (
        documents[0]["kwargs"]["structured_model"]["properties"]["value"][
            "type"
        ]
        == "string"
    )
    assert documents[1]["result"]["content"][0]["text"] == "answer"
    assert documents[1]["completeness"] == "complete"


@pytest.mark.asyncio
async def test_failed_stream_retains_only_delivered_output(monkeypatch):
    from swe.observability import model_io
    from swe.observability.instrumentation import (
        record_model_response_observation,
    )

    documents = []

    class Reservation:
        def __init__(self, document):
            self.document = document
            self.oversize = False

        def grow(self, size):
            return True

        def replace_size(self, size):
            return True

        def submit(self, payload, *, json_size=None):
            documents.append(payload)
            return True

        def discard(self, reason="capture"):
            pass

    class Store:
        def reserve(self, document):
            return Reservation(document)

    monkeypatch.setattr(model_io, "get_content_store", Store)
    monkeypatch.setattr(
        "swe.observability.instrumentation.default_emitter",
        lambda: JsonlEmitter(stream=io.StringIO()),
    )

    class Model:
        stream = True

        async def __call__(self, messages):
            async def chunks():
                yield SimpleNamespace(
                    content=[{"type": "text", "text": "partial"}],
                )
                record_model_response_observation(SimpleNamespace(content=[]))
                raise RuntimeError("failure")

            return chunks()

    context = ObservabilityContext.new_run(
        capture_enabled=True,
        model_io_enabled=True,
        scope=Scope("svc", "source", "tenant", "agent"),
        business_ref={"chat_id": "chat"},
    ).new_attempt()
    with bind_context(context):
        stream = await ObservabilityModelWrapper(
            Model(),
            provider_key="p",
            model_key="m",
        )([])
        with pytest.raises(RuntimeError):
            async for _ in stream:
                pass
    assert documents[1]["result"]["content"][0]["text"] == "partial"
    assert documents[1]["completeness"] == "partial"


@pytest.mark.parametrize(
    "observability,model_io,expected",
    [
        (False, False, False),
        (False, True, False),
        (True, False, False),
        (True, True, True),
    ],
)
def test_admission_freezes_both_switches(
    monkeypatch,
    observability,
    model_io,
    expected,
):
    monkeypatch.setenv("SWE_AGENTOBS_ENABLED", str(observability))
    monkeypatch.setenv("SWE_AGENTOBS_CONTENT_ENABLED", str(model_io))
    context = Observability().prepare_run(
        scope=Scope("svc", "source", "tenant", "agent"),
    )
    monkeypatch.setenv("SWE_AGENTOBS_CONTENT_ENABLED", "false")
    restored = ObservabilityContext.from_carrier(context.to_carrier())
    assert restored.new_attempt().model_io_enabled is expected


@pytest.fixture
def model_writes():
    writes = {}

    def handler(request):
        if request.method == "PUT":
            writes[request.url.path.rsplit("/", 1)[-1]] = request.content
            return httpx.Response(201)
        document_id = json.loads(request.content)["query"]["ids"]["values"][0]
        return httpx.Response(
            200,
            json={
                "_shards": {"failed": 0},
                "timed_out": False,
                "hits": {
                    "hits": [
                        {
                            "_id": document_id,
                            "_source": json.loads(writes[document_id]),
                        },
                    ],
                },
            },
        )

    return writes, httpx.MockTransport(handler)


@pytest.mark.asyncio
@pytest.mark.parametrize("request_boundary", [False, True])
@pytest.mark.parametrize("limit_delta", [None, 0, -1])
async def test_model_input_reuses_captured_json_size(
    monkeypatch,
    request_boundary,
    limit_delta,
    model_writes,
):
    from swe.observability import model_io

    writes, transport = model_writes
    calls = []
    original_submit = content.Reservation.submit
    original_json_size = content._json_size

    def encode(value):
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")

    def submit(reservation, payload, *, json_size=None):
        document = reservation.document
        if document.direction != "input":
            return original_submit(reservation, payload)
        assert json_size == len(encode(payload))
        calls.append(document)
        bare_body = {
            **document.identity,
            "partition_at": document.partition_at_text,
            "occurred_at": document.occurred_at.isoformat(),
            "payload": payload,
        }
        if limit_delta is not None:
            monkeypatch.setattr(
                content.ModelDocument,
                "body_limit",
                len(encode(bare_body)) + limit_delta,
            )
        return original_submit(reservation, payload, json_size=json_size)

    def bounded_size(value):
        assert len(encode(value)) < 4096
        return original_json_size(value)

    monkeypatch.setattr(content.Reservation, "submit", submit)
    monkeypatch.setattr(content, "_json_size", bounded_size)
    async with httpx.AsyncClient(
        base_url="http://es",
        transport=transport,
    ) as client:
        async with content.ContentStore(client) as store:
            monkeypatch.setattr(model_io, "get_content_store", lambda: store)
            context = ObservabilityContext.new_run(
                capture_enabled=True,
                model_io_enabled=True,
                scope=Scope("svc", "source", "tenant", "agent"),
                business_ref={"chat_id": "chat"},
            ).new_attempt()
            span = SimpleNamespace(
                _context=context,
                _base={"streaming": True},
                span_id="capture",
                _started_at="2026-12-01T00:00:00+00:00",
            )
            text = '中文"\\\n\x01🙂' * 4096
            message = {
                "role": "user",
                "content": [
                    {"type": "text", "text": text},
                    {
                        "type": "image_url",
                        "image_url": {"url": "file:///测试.png"},
                    },
                    b"binary",
                ],
                "extra": SimpleNamespace(visible=None, _hidden=True),
                "flags": (True, False, 17, 2.5),
                0: "ignored",
            }
            if request_boundary:
                capture = model_io.RequestCapture(span)
                capture.input_request({"messages": [message]})
            else:
                capture = model_io.ModelCapture(span)
                capture.input([message], (), {})
            assert len(calls) == 1
            document = calls[0]
            if limit_delta == -1:
                assert capture.direction_states() == {
                    "model_io_input_state": "oversize",
                }
            else:
                assert capture.direction_states() == {
                    "model_io_input_state": "queued",
                    "model_io_input_es_doc_id": document.document_id,
                }

            capture.output.discard()
            await store.join()
            assert store.reserved_bytes == 0
            if limit_delta == -1:
                assert not writes
                return
            encoded = writes[document.document_id]
            stored = json.loads(encoded)
            assert ("model_media_manifest" in stored) == (limit_delta is None)
            if limit_delta == 0:
                assert len(encoded) == document.body_limit
            payload = await store.read_model(document)
            assert payload["boundary"] == (
                "model.request_attempt" if request_boundary else "model.call"
            )
            captured = (payload["kwargs"] if request_boundary else payload)[
                "messages"
            ][0]
            assert captured == {
                "role": "user",
                "content": [
                    {"type": "text", "text": text},
                    {"type": "image", "media_reference": "/测试.png"},
                    {"type": "binary", "available": False},
                ],
                "extra": {"visible": None},
                "flags": [True, False, 17, 2.5],
            }
