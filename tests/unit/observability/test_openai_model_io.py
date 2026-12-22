# -*- coding: utf-8 -*-
"""OpenAI request snapshots follow actual SDK attempts."""

import asyncio
import io
from types import SimpleNamespace as Obj

import pytest
from pydantic import BaseModel

from swe.config.context import (
    reset_current_task_progress_chat_id,
    set_current_task_progress_chat_id,
)
from swe.observability.context import bind_context
from swe.observability.emitter import JsonlEmitter
from swe.observability.instrumentation import (
    ObservabilityModelWrapper,
    observe_openai_response,
    record_model_retry,
)
from swe.observability.models import ObservabilityContext, Scope
from swe.providers.openai_chat_model_compat import _ObservableOpenAICompletions


@pytest.fixture
def snapshots(monkeypatch):
    from swe.observability import model_io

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
            documents.append((self.document, payload))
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
    return documents


def context():
    return ObservabilityContext.new_run(
        capture_enabled=True,
        model_io_enabled=True,
        scope=Scope("svc", "source", "tenant", "agent"),
        business_ref={"chat_id": "chat"},
    ).new_attempt()


class Answer(BaseModel):
    value: str


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["create", "parse", "stream"])
async def test_openai_model_request_includes_current_chat_id(method):
    calls = []

    class Manager:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    class SDK:
        async def create(self, **kwargs):
            calls.append(kwargs)
            return Obj(choices=[])

        async def parse(self, **kwargs):
            calls.append(kwargs)
            return Obj(choices=[])

        def stream(self, **kwargs):
            calls.append(kwargs)
            return Manager()

    completions = _ObservableOpenAICompletions(SDK())
    token = set_current_task_progress_chat_id("chat-123")
    try:
        kwargs = {
            "model": "model",
            "messages": [],
            "extra_headers": {"X-Existing": "kept"},
        }
        if method == "stream":
            async with completions.stream(**kwargs):
                pass
        else:
            await getattr(completions, method)(**kwargs)
    finally:
        reset_current_task_progress_chat_id(token)

    assert calls[0]["extra_headers"] == {
        "X-Existing": "kept",
        "X-Session-Id": "chat-123",
    }


@pytest.mark.asyncio
async def test_openai_model_request_omits_session_header_without_chat_id():
    calls = []

    class SDK:
        async def create(self, **kwargs):
            calls.append(kwargs)
            return Obj(choices=[])

    await _ObservableOpenAICompletions(SDK()).create(
        model="model",
        messages=[],
    )

    assert "extra_headers" not in calls[0]


@pytest.mark.asyncio
async def test_openai_model_request_uses_each_agent_chat_id_in_sequence():
    from swe.agents.react_agent import _bind_chat_id_context
    from swe.config.context import get_current_task_progress_chat_id

    class Agent:
        def __init__(self, chat_id):
            self._request_context = {"chat_id": chat_id}

        @_bind_chat_id_context
        async def model_call(self):
            return get_current_task_progress_chat_id()

    assert await Agent("chat-one").model_call() == "chat-one"
    assert await Agent("chat-two").model_call() == "chat-two"
    assert get_current_task_progress_chat_id() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["create", "parse", "stream"])
async def test_actual_openai_boundary_captures_kwargs_and_response(
    snapshots,
    method,
):
    class Manager:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    class SDK:
        async def create(self, **kwargs):
            return Obj(
                choices=[
                    Obj(message=Obj(content="answer"), finish_reason="stop"),
                ],
            )

        async def parse(self, **kwargs):
            return Obj(
                choices=[
                    Obj(
                        message=Obj(
                            content="answer",
                            parsed=Answer(value="yes"),
                        ),
                        finish_reason="stop",
                    ),
                ],
            )

        def stream(self, **kwargs):
            return Manager()

    completion = _ObservableOpenAICompletions(SDK())

    class Model:
        stream = False

        async def __call__(self, messages):
            kwargs = {
                "model": "model",
                "messages": messages,
                "temperature": 0.2,
                "response_format": Answer,
            }
            if method == "stream":
                async with completion.stream(**kwargs):
                    observe_openai_response(
                        Obj(
                            choices=[
                                Obj(
                                    index=0,
                                    delta=Obj(content="answer"),
                                    finish_reason="stop",
                                ),
                            ],
                        ),
                    )
            else:
                await getattr(completion, method)(**kwargs)
            return Obj(content=[{"type": "text", "text": "answer"}])

    with bind_context(context()):
        await ObservabilityModelWrapper(
            Model(),
            provider_key="p",
            model_key="m",
            count_requests=True,
        )([{"role": "user", "content": "question"}])
    request_docs = [
        (d, p)
        for d, p in snapshots
        if p["boundary"] == "model.request_attempt"
    ]
    assert len(request_docs) == 2
    assert request_docs[0][1]["kwargs"]["temperature"] == 0.2
    assert (
        request_docs[0][1]["kwargs"]["response_format"]["properties"]["value"][
            "type"
        ]
        == "string"
    )
    assert (
        request_docs[1][1]["result"]["choices"][0]["message"]["content"]
        == "answer"
    )
    assert request_docs[0][0].span_id == request_docs[1][0].span_id


@pytest.mark.asyncio
async def test_retry_and_partial_tool_deltas_are_isolated(snapshots):
    class SDK:
        async def create(self, **kwargs):
            return Obj(choices=[])

    completion = _ObservableOpenAICompletions(SDK())

    class Model:
        stream = False

        async def __call__(self, messages):
            await completion.create(
                model="m",
                messages=messages,
                temperature=0,
            )
            record_model_retry(1, "empty", 0)
            await completion.create(
                model="m",
                messages=messages,
                temperature=1,
                stream=True,
            )
            for fragment in ('{"x":', "1}"):
                observe_openai_response(
                    Obj(
                        choices=[
                            Obj(
                                index=0,
                                delta=Obj(
                                    tool_calls=[
                                        Obj(
                                            index=0,
                                            id=(
                                                "call"
                                                if fragment.startswith("{")
                                                else None
                                            ),
                                            function=Obj(
                                                name=(
                                                    "tool"
                                                    if fragment.startswith("{")
                                                    else None
                                                ),
                                                arguments=fragment,
                                            ),
                                        ),
                                    ],
                                ),
                                finish_reason=None,
                            ),
                        ],
                    ),
                )
            raise asyncio.CancelledError()

    with bind_context(context()):
        with pytest.raises(asyncio.CancelledError):
            await ObservabilityModelWrapper(
                Model(),
                provider_key="p",
                model_key="m",
                count_requests=True,
            )([])
    attempts = [
        (d, p)
        for d, p in snapshots
        if p["boundary"] == "model.request_attempt"
    ]
    assert len(attempts) == 4
    assert attempts[0][0].span_id != attempts[2][0].span_id
    assert attempts[0][1]["kwargs"]["temperature"] == 0
    assert attempts[2][1]["kwargs"]["temperature"] == 1
    assert attempts[1][1]["result"]["choices"] == []
    assert attempts[1][1]["completeness"] == "complete"
    assert (
        attempts[3][1]["result"]["choices"][0]["message"]["tool_calls"][0][
            "function"
        ]["arguments"]
        == '{"x":1}'
    )
    assert attempts[3][1]["completeness"] == "partial"


@pytest.mark.asyncio
async def test_parallel_requests_keep_their_own_documents(snapshots):
    class SDK:
        async def create(self, **kwargs):
            await asyncio.sleep(0)
            return Obj(
                choices=[
                    Obj(
                        message=Obj(content=kwargs["model"]),
                        finish_reason="stop",
                    ),
                ],
            )

    completion = _ObservableOpenAICompletions(SDK())

    class Model:
        stream = False

        async def __call__(self, messages):
            await completion.create(
                model=messages[0]["content"],
                messages=messages,
            )
            return Obj(
                content=[{"type": "text", "text": messages[0]["content"]}],
            )

    async def invoke(name):
        with bind_context(context()):
            await ObservabilityModelWrapper(
                Model(),
                provider_key="p",
                model_key="m",
                count_requests=True,
            )([{"role": "user", "content": name}])

    await asyncio.gather(invoke("one"), invoke("two"))
    attempts = [
        (d, p)
        for d, p in snapshots
        if p["boundary"] == "model.request_attempt"
    ]
    inputs = {
        d.span_id: p["kwargs"]["model"]
        for d, p in attempts
        if d.direction == "input"
    }
    outputs = {
        d.span_id: p["result"]["choices"][0]["message"]["content"]
        for d, p in attempts
        if d.direction == "output"
    }
    assert len(inputs) == 2
    assert inputs == outputs


@pytest.mark.asyncio
async def test_successful_retry_keeps_empty_and_successful_outputs(snapshots):
    class SDK:
        async def create(self, **kwargs):
            return Obj(
                choices=(
                    []
                    if kwargs["temperature"] == 0
                    else [
                        Obj(
                            message=Obj(content="success"),
                            finish_reason="stop",
                        ),
                    ]
                ),
            )

    completion = _ObservableOpenAICompletions(SDK())

    class Model:
        stream = False

        async def __call__(self, messages):
            await completion.create(
                model="m",
                messages=messages,
                temperature=0,
            )
            record_model_retry(1, "empty", 0)
            await completion.create(
                model="m",
                messages=messages,
                temperature=1,
            )
            return Obj(content=[{"type": "text", "text": "success"}])

    with bind_context(context()):
        await ObservabilityModelWrapper(
            Model(),
            provider_key="p",
            model_key="m",
            count_requests=True,
        )([])
    outputs = [p for d, p in snapshots if d.direction == "output"]
    attempts = [p for p in outputs if p["boundary"] == "model.request_attempt"]
    assert attempts[0]["result"]["choices"] == []
    assert (
        attempts[1]["result"]["choices"][0]["message"]["content"] == "success"
    )
    assert (
        next(p for p in outputs if p["boundary"] == "model.call")["result"][
            "content"
        ][0]["text"]
        == "success"
    )


@pytest.mark.asyncio
async def test_real_compat_model_records_request_before_normalization(
    snapshots,
):
    from openai.types.chat import ChatCompletion
    from swe.providers.openai_chat_model_compat import OpenAIChatModelCompat

    response = ChatCompletion.model_validate(
        {
            "id": "response",
            "object": "chat.completion",
            "created": 1,
            "model": "actual",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "raw answer"},
                },
            ],
        },
    )

    class SDK:
        async def create(self, **kwargs):
            return response

    model = OpenAIChatModelCompat("model", api_key="test", stream=False)
    model.client = Obj(chat=Obj(completions=SDK()))
    with bind_context(context()):
        result = await ObservabilityModelWrapper(
            model,
            provider_key="p",
            model_key="m",
            count_requests=True,
        )([{"role": "user", "content": "question"}], temperature=0.3)
    assert result.content[0]["text"] == "raw answer"
    requests = [
        (d, p)
        for d, p in snapshots
        if p["boundary"] == "model.request_attempt"
    ]
    assert requests[0][1]["kwargs"]["temperature"] == 0.3
    assert (
        requests[1][1]["result"]["choices"][0]["message"]["content"]
        == "raw answer"
    )


@pytest.mark.asyncio
async def test_real_compat_stream_merges_chunks(snapshots):
    from openai.types.chat import ChatCompletionChunk
    from swe.providers.openai_chat_model_compat import OpenAIChatModelCompat

    chunks = [
        ChatCompletionChunk.model_validate(
            {
                "id": "resp",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": text, "refusal": text},
                        "finish_reason": reason,
                    },
                ],
            },
        )
        for text, reason in [("hello", None), (" world", "stop")]
    ]

    class Stream:
        async def __aenter__(self):
            self.iterator = iter(chunks)
            return self

        async def __aexit__(self, *args):
            return None

        def __aiter__(self):
            return self

        async def __anext__(self):
            try:
                return next(self.iterator)
            except StopIteration as exc:
                raise StopAsyncIteration from exc

    class SDK:
        async def create(self, **kwargs):
            return Stream()

    model = OpenAIChatModelCompat("model", api_key="test", stream=True)
    model.client = Obj(chat=Obj(completions=SDK()))
    with bind_context(context()):
        stream = await ObservabilityModelWrapper(
            model,
            provider_key="p",
            model_key="m",
            count_requests=True,
        )([{"role": "user", "content": "question"}])
        results = [result async for result in stream]
    assert results[-1].content[0]["text"] == "hello world"
    output = next(
        p
        for d, p in snapshots
        if d.direction == "output" and p["boundary"] == "model.request_attempt"
    )
    assert (
        output["result"]["choices"][0]["message"]["content"] == "hello world"
    )
    assert (
        output["result"]["choices"][0]["message"]["refusal"] == "hello world"
    )
    assert output["completeness"] == "complete"


@pytest.mark.asyncio
async def test_openai_media_payloads_are_sanitized(snapshots):
    class SDK:
        async def create(self, **kwargs):
            return Obj(
                choices=[Obj(message=Obj(audio={"data": "output-secret"}))],
            )

    completion = _ObservableOpenAICompletions(SDK())

    class Model:
        stream = False

        async def __call__(self, messages):
            return await completion.create(model="model", messages=messages)

    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64,input-secret"},
                },
                {
                    "type": "input_audio",
                    "input_audio": {"data": "audio-secret", "format": "wav"},
                },
            ],
        },
    ]
    with bind_context(context()):
        await ObservabilityModelWrapper(
            Model(),
            provider_key="p",
            model_key="m",
            count_requests=True,
        )(messages)

    request_payloads = [
        p for _, p in snapshots if p["boundary"] == "model.request_attempt"
    ]
    assert len(request_payloads) == 2
    assert "secret" not in repr(request_payloads)
    blocks = request_payloads[0]["kwargs"]["messages"][0]["content"]
    assert blocks == [
        {"type": "image", "media_reference": None},
        {"type": "audio", "media_reference": None},
    ]
    assert request_payloads[1]["result"]["choices"][0]["message"]["audio"] == {
        "type": "audio",
        "media_reference": None,
    }


@pytest.fixture
async def content_store(monkeypatch):
    import json

    import httpx

    from swe.content.store import ContentStore
    from swe.observability import model_io

    written = {}
    documents = {}

    class RecordingStore(ContentStore):
        def reserve(self, document):
            documents[document.document_id] = document
            return super().reserve(document)

    async def es(request):
        if request.method == "PUT":
            written[request.url.path.rsplit("/", 1)[-1]] = json.loads(
                request.content,
            )
            return httpx.Response(201)
        [document_id] = json.loads(request.content)["query"]["ids"]["values"]
        return httpx.Response(
            200,
            json={
                "timed_out": False,
                "_shards": {"failed": 0},
                "hits": {
                    "hits": [
                        {"_id": document_id, "_source": written[document_id]},
                    ],
                },
            },
        )

    async with httpx.AsyncClient(
        base_url="http://elasticsearch",
        transport=httpx.MockTransport(es),
    ) as client:
        async with RecordingStore(client) as store:
            monkeypatch.setattr(model_io, "get_content_store", lambda: store)
            monkeypatch.setattr(
                "swe.observability.instrumentation.default_emitter",
                lambda: JsonlEmitter(stream=io.StringIO()),
            )
            yield store, documents, written


@pytest.mark.asyncio
async def test_sdk_stream_budget_depends_on_retained_result(content_store):
    from openai.types.chat import ChatCompletionChunk

    store, documents, written = content_store
    text = "a" * (16 * 1024)
    charges = []

    class SDK:
        async def create(self, **kwargs):
            return None

    completion = _ObservableOpenAICompletions(SDK())

    class Model:
        stream = False

        def __init__(self, frames):
            self.frames = frames

        async def __call__(self, messages):
            await completion.create(model="m", messages=messages, stream=True)
            await store.join()
            width = len(text) // self.frames
            for offset in range(0, len(text), width):
                last = offset + width == len(text)
                observe_openai_response(
                    ChatCompletionChunk.model_validate(
                        {
                            "id": "response",
                            "object": "chat.completion.chunk",
                            "created": 1,
                            "model": "m",
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {
                                        "content": text[
                                            offset : offset + width
                                        ],
                                    },
                                    "finish_reason": "stop" if last else None,
                                },
                            ],
                        },
                    ),
                )
            charges.append(store.reserved_bytes)

    for frames in (1, 32, 1024):
        with bind_context(context()):
            await ObservabilityModelWrapper(
                Model(frames),
                provider_key="p",
                model_key="m",
                count_requests=True,
            )([])
        await store.join()
        assert store.reserved_bytes == 0

    output_ids = [
        doc_id
        for doc_id, value in written.items()
        if value["direction"] == "output"
        and value["payload"]["boundary"] == "model.request_attempt"
    ]
    assert len(output_ids) == 3
    for doc_id in output_ids:
        payload = await store.read_model(documents[doc_id])
        assert payload["result"] == {
            "choices": [
                {
                    "index": 0,
                    "message": {"content": text},
                    "finish_reason": "stop",
                },
            ],
        }
    assert max(charges) - min(charges) <= 1024, charges


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "finish_reason", "completeness"),
    [
        (asyncio.CancelledError, None, "partial"),
        (RuntimeError, None, "partial"),
        (RuntimeError, "tool_calls", "complete"),
    ],
)
async def test_sdk_stream_preserves_choices_and_tool_calls(
    content_store,
    error,
    finish_reason,
    completeness,
):
    store, documents, written = content_store

    class SDK:
        async def create(self, **kwargs):
            return None

    completion = _ObservableOpenAICompletions(SDK())

    class Model:
        stream = False

        async def __call__(self, messages):
            await completion.create(model="m", messages=messages, stream=True)
            for index, word in enumerate(("first", "second")):
                observe_openai_response(
                    Obj(
                        choices=[
                            Obj(
                                index=2,
                                delta=Obj(
                                    tool_calls=[
                                        Obj(
                                            index=tool_index,
                                            function=Obj(arguments=word),
                                        )
                                        for tool_index in (1, 0)
                                    ],
                                    reasoning_content=word,
                                ),
                                finish_reason=finish_reason if index else None,
                            ),
                            Obj(
                                index=0,
                                delta=Obj(refusal=word, reasoning=word),
                                finish_reason="stop" if index else None,
                            ),
                        ],
                    ),
                )
            raise error()

    with bind_context(context()):
        with pytest.raises(error):
            await ObservabilityModelWrapper(
                Model(),
                provider_key="p",
                model_key="m",
                count_requests=True,
            )([])
    await store.join()
    assert store.reserved_bytes == 0
    [output_id] = [
        doc_id
        for doc_id, value in written.items()
        if value["direction"] == "output"
        and value["payload"]["boundary"] == "model.request_attempt"
    ]
    output = await store.read_model(documents[output_id])
    assert output["completeness"] == completeness
    tool_choice = {
        "index": 2,
        "message": {
            "tool_calls": [
                {"index": index, "function": {"arguments": "firstsecond"}}
                for index in (1, 0)
            ],
            "reasoning_content": "firstsecond",
        },
    }
    if finish_reason:
        tool_choice["finish_reason"] = finish_reason
    assert output["result"]["choices"] == [
        tool_choice,
        {
            "index": 0,
            "message": {
                "refusal": "firstsecond",
                "reasoning": "firstsecond",
            },
            "finish_reason": "stop",
        },
    ]


@pytest.mark.asyncio
async def test_sdk_stream_drops_when_concat_peak_exceeds_budget(monkeypatch):
    import httpx

    from swe.content.store import ContentStore
    from swe.observability import model_io
    from swe.observability.instrumentation import _current_model_call

    async with httpx.AsyncClient(
        base_url="http://elasticsearch",
        transport=httpx.MockTransport(lambda _: httpx.Response(201)),
    ) as client:
        async with ContentStore(client, budget_bytes=72 * 1024) as store:
            monkeypatch.setattr(model_io, "get_content_store", lambda: store)
            monkeypatch.setattr(
                "swe.observability.instrumentation.default_emitter",
                lambda: JsonlEmitter(stream=io.StringIO()),
            )

            class Model:
                stream = False

                async def __call__(self, messages):
                    from swe.observability.instrumentation import (
                        record_openai_request,
                    )

                    record_openai_request(
                        streaming=True,
                        request_model="m",
                        kwargs={},
                    )
                    await store.join()
                    capture = _current_model_call.get().request.capture
                    frame = Obj(
                        choices=[Obj(index=0, delta=Obj(content="x" * 8192))],
                    )
                    observe_openai_response(frame)
                    assert (
                        capture.result["choices"][0]["message"]["content"]
                        == "x" * 8192
                    )
                    retained_bytes = store.reserved_bytes
                    assert 2 * retained_bytes < 72 * 1024
                    observe_openai_response(frame)
                    assert capture.result is None
                    assert capture.states == {
                        "input": "queued",
                        "output": "dropped",
                    }

            with bind_context(context()):
                await ObservabilityModelWrapper(
                    Model(),
                    provider_key="p",
                    model_key="m",
                    count_requests=True,
                )([])
            await store.join()
            assert store.reserved_bytes == 0
