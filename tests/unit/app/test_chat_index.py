# -*- coding: utf-8 -*-
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from swe.app.runner import chat_index
from swe.app.runner.hidden_context_injection import HIDDEN_CONTEXT_METADATA_KEY
from swe.content.store import ContentStore


class Reservation:
    def __init__(self):
        self.payload = None
        self.size = 0

    def replace_size(self, size, *, extra_bytes=0):
        self.size = size
        return self.size < 10000

    def submit(self, payload, *, json_size):
        self.payload = payload

    def discard(self, reason="capture"):
        pass


class Store:
    def __init__(self):
        self.writes = []

    def reserve(self, document):
        reservation = Reservation()
        self.writes.append((document, reservation))
        return reservation


def test_committed_messages_filter_history_and_hidden_text(monkeypatch):
    monkeypatch.setenv("SWE_CHAT_SEARCH_ENABLED", "true")
    store = Store()
    monkeypatch.setattr(chat_index, "get_content_store", lambda: store)
    scope = SimpleNamespace(
        service_unit_id="s",
        source_id="source",
        tenant_id="t",
        agent_id="a",
    )
    owner = SimpleNamespace(
        _chat_manager=SimpleNamespace(_repo=SimpleNamespace(scope=scope)),
    )
    chat = SimpleNamespace(id="c", user_id="u", channel="console")
    old = {"id": "old", "role": "assistant", "content": "old"}
    execution = SimpleNamespace(
        state={
            "agent": {"memory": {"content": [[old, []]]}},
            "turn_states": {},
        },
    )
    request = SimpleNamespace(channel="console", skip_history=False)
    chat_index.begin_capture(execution, request)
    user = {
        "id": "q",
        "role": "user",
        "content": "visible secret",
        "metadata": {
            HIDDEN_CONTEXT_METADATA_KEY: {
                "visible_text": "visible",
                "suffix": " secret",
            },
        },
    }
    execution.state["turn_states"]["q"] = {"message": user}
    chat_index.admitted(execution, "q", True)
    chat_index.index_admitted(owner, execution, chat)
    execution.state["agent"]["memory"]["content"].append(
        [
            {
                "id": "new",
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "secret"},
                    {"type": "text", "text": "answer"},
                    {"type": "tool_use", "input": "secret"},
                ],
            },
            [],
        ],
    )
    chat_index.index_committed(owner, execution, chat)
    chat_index.index_committed(owner, execution, chat)
    assert [
        (doc.message_key, reservation.payload)
        for doc, reservation in store.writes
    ] == [("q", {"text": "visible"}), ("new", {"text": "answer"})]
    assert store.writes[0][0].scope == chat_index.ContentScope(
        "s",
        "source",
        "t",
        "a",
    )


def test_disabled_and_reconnect_do_not_index(monkeypatch):
    monkeypatch.setenv("SWE_CHAT_SEARCH_ENABLED", "true")
    execution = SimpleNamespace(
        state={
            "turn_states": {
                "q": {"message": {"role": "user", "content": "x"}},
            },
        },
    )
    chat_index.begin_capture(
        execution,
        SimpleNamespace(channel="console", skip_history=False),
    )
    chat_index.admitted(execution, "q", False)
    assert not hasattr(execution, "chat_index_user")
    monkeypatch.setenv("SWE_CHAT_SEARCH_ENABLED", "false")
    execution = SimpleNamespace(state={})
    chat_index.begin_capture(
        execution,
        SimpleNamespace(channel="console", skip_history=False),
    )
    assert not hasattr(execution, "chat_index_existing")


def test_writer_failure_does_not_interrupt_chat(monkeypatch):
    monkeypatch.setenv("SWE_CHAT_SEARCH_ENABLED", "true")
    monkeypatch.setattr(
        chat_index,
        "get_content_store",
        lambda: (_ for _ in ()).throw(RuntimeError("unavailable")),
    )
    scope = SimpleNamespace(
        service_unit_id="s",
        source_id="source",
        tenant_id="t",
        agent_id="a",
    )
    owner = SimpleNamespace(
        _chat_manager=SimpleNamespace(_repo=SimpleNamespace(scope=scope)),
    )
    chat = SimpleNamespace(id="c", user_id="u", channel="console")
    chat_index.index_message(
        owner,
        chat,
        {"role": "assistant", "content": "answer"},
        "id",
        datetime.now(timezone.utc),
    )


@pytest.mark.asyncio
async def test_chat_index_charges_full_compact_json_and_writes_text(
    monkeypatch,
):
    monkeypatch.setenv("SWE_CHAT_SEARCH_ENABLED", "true")
    scope = chat_index.ContentScope("服务", "source", "tenant", "agent")
    owner = SimpleNamespace(
        _chat_manager=SimpleNamespace(_repo=SimpleNamespace(scope=scope)),
    )
    chat = SimpleNamespace(id="c", user_id="u", channel="console")
    date = datetime(2026, 12, 9, tzinfo=timezone.utc)
    plain = "hello world " * 10000
    escaped = '中文😀"\\\n\r\t\b\f\x00\x1f'
    text = f"{plain}\n{escaped}"
    expected_body = {
        "doc_kind": "chat_message",
        "service_unit_id": "服务",
        "source_id": "source",
        "tenant_id": "tenant",
        "agent_id": "agent",
        "chat_id": "c",
        "user_id": "u",
        "message_key": "answer",
        "role": "assistant",
        "partition_at": "2026-12-09T00:00:00",
        "occurred_at": "2026-12-09T00:00:00+00:00",
        "text": text,
    }
    expected_size = len(
        json.dumps(
            expected_body,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8"),
    )
    requests = []

    def handler(request):
        if request.method == "PUT":
            requests.append(request)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        budget = 1024 + 6 * expected_size
        async with ContentStore(client, budget_bytes=budget) as store:
            monkeypatch.setattr(chat_index, "get_content_store", lambda: store)
            monkeypatch.setattr(
                chat_index.ChatDocument,
                "body_limit",
                expected_size,
            )
            message = {
                "role": "assistant",
                "content": [
                    {"text": plain},
                    {"type": "thinking", "text": "hidden"},
                    {"type": "text", "text": ""},
                    {"type": "text", "text": escaped},
                ],
            }
            chat_index.index_message(owner, chat, message, "answer", date)
            assert (
                store.reserved_bytes
                >= 1024 + 2 * expected_size + text.__sizeof__()
            )
            await store.join()
            assert store.reserved_bytes == 0
            message["content"][-1]["text"] += "x"
            chat_index.index_message(owner, chat, message, "answer", date)
            await store.join()
            assert store.reserved_bytes == 0
            empty = {"role": "assistant", "content": [{"text": ""}]}
            chat_index.index_message(owner, chat, empty, "empty", date)
            chat_index.index_message(
                owner,
                chat,
                empty,
                "answer",
                date,
                revision=2,
            )
            await store.join()
            assert store.reserved_bytes == 0

    assert len(requests) == 2
    assert len(requests[0].content) == expected_size
    assert json.loads(requests[0].content) == expected_body
    assert requests[1].url.path == requests[0].url.path
    assert requests[1].url.params["version"] == "2"
    assert json.loads(requests[1].content) == {**expected_body, "text": ""}


@pytest.mark.asyncio
@pytest.mark.parametrize("parts", [["x" * 120_000, "😀"], ["x"] * 40_000])
async def test_chat_index_reserves_memory_before_joining(parts):
    document = chat_index.ChatDocument(
        chat_index.ContentScope("s", "source", "t", "a"),
        "chat",
        "user",
        "message",
        "assistant",
        datetime.now(timezone.utc),
    )
    content = [{"text": part} for part in parts]
    body = chat_index._document_body(document, {"text": "\n".join(parts)})
    budget = 1024 + 3 * chat_index._json_size(body)

    async with httpx.AsyncClient(base_url="http://es") as client:
        async with ContentStore(client, budget_bytes=budget) as store:
            reservation = store.reserve(document)
            chat_index._submit_visible_text(reservation, document, content)
            assert store.reserved_bytes == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["é", "中", "😀"])
async def test_chat_index_uses_joined_string_width_for_budget(suffix):
    document = chat_index.ChatDocument(
        chat_index.ContentScope("s", "source", "t", "a"),
        "chat",
        "user",
        "message",
        "assistant",
        datetime.now(timezone.utc),
    )
    parts = ["x" * 120_000, suffix]
    joined = "\n".join(parts)
    body = chat_index._document_body(document, {"text": joined})
    body_size = chat_index._json_size(body)
    list_headroom = 256
    budget = (
        1024
        + 3 * body_size
        + max(
            0,
            chat_index._TEXT_HEADER_BYTES
            + chat_index._text_character_width(joined) * len(joined)
            - body_size,
        )
    )
    written = []

    def handler(request):
        if request.method == "PUT":
            written.append(json.loads(request.content)["text"])
        return httpx.Response(409)

    async with httpx.AsyncClient(
        base_url="http://es",
        transport=httpx.MockTransport(handler),
    ) as client:
        async with ContentStore(
            client,
            budget_bytes=budget + list_headroom,
        ) as store:
            reservation = store.reserve(document)
            content = [{"text": part} for part in parts]
            chat_index._submit_visible_text(reservation, document, content)
            await store.join()
            assert written == [joined]
            assert store.reserved_bytes == 0


@pytest.mark.parametrize(
    ("text", "expected_width"),
    [("latin", 1), ("é", 1), ("中", 2), ("🙂", 4)],
)
def test_text_character_width_uses_unicode_code_points(text, expected_width):
    assert chat_index._text_character_width(text) == expected_width
