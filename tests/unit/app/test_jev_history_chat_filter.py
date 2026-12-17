# -*- coding: utf-8 -*-
"""History filtering tests for Jev notices across chats."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from agentscope.message import Msg

from swe.app.runner.api import (
    _archive_store,
    _build_chat_history,
    _filter_archived_turn_messages,
    _turn_state_jev_notice_message,
    _turn_state_messages_from_state,
)
from swe.app.runner.models import ChatSpec


def _turn(
    turn_id: str,
    text: str,
    *,
    chat_id: str | None = "chat-1",
    role: str = "user",
    jev: dict | None = None,
) -> dict:
    turn = {
        "status": "completed",
        "message": {
            "id": turn_id,
            "name": "user",
            "role": role,
            "content": text,
            "metadata": {},
        },
        "created_at": "2026-12-16T00:00:00Z",
    }
    if chat_id is not None:
        turn["chat_id"] = chat_id
    if jev is not None:
        turn["jev"] = jev
    return turn


def test_jev_notices_are_filtered_by_chat_id():
    state = {
        "turn_states": {
            "turn-1": _turn("turn-1", "chat one input", chat_id="chat-1"),
            "turn-2": _turn(
                "turn-2",
                "chat two blocked",
                chat_id="chat-2",
                jev={
                    "status": "blocked",
                    "notice": {"text": "chat two blocked notice"},
                },
            ),
            "turn-3": _turn(
                "turn-3",
                "chat two pending",
                chat_id="chat-2",
                jev={
                    "status": "pending_approval",
                    "request_id": "approval-chat-2",
                    "approval_action": {
                        "requestId": "approval-chat-2",
                        "toolName": "用户输入检查",
                    },
                    "notice": {"text": "chat two pending notice"},
                },
            ),
        },
    }

    chat_one = _turn_state_messages_from_state(
        state,
        session_id="session-1",
        chat_id="chat-1",
    )
    chat_one_ids = {message.id for message in chat_one}
    assert "turn-1" in chat_one_ids
    assert "turn-2" not in chat_one_ids
    assert "turn-3" not in chat_one_ids
    assert "turn-2:jev" not in chat_one_ids
    assert "turn-3:jev" not in chat_one_ids
    chat_one_text = str([m.model_dump(mode="json") for m in chat_one])
    assert "chat two blocked" not in chat_one_text
    assert "approval-chat-2" not in chat_one_text
    assert "chat two blocked notice" not in chat_one_text

    chat_two = _turn_state_messages_from_state(
        state,
        session_id="session-1",
        chat_id="chat-2",
    )
    chat_two_ids = {message.id for message in chat_two}
    assert "turn-1" not in chat_two_ids
    assert "turn-2" in chat_two_ids
    assert "turn-3" in chat_two_ids
    assert "turn-2:jev" in chat_two_ids
    assert "turn-3:jev" in chat_two_ids
    chat_two_text = str([m.model_dump(mode="json") for m in chat_two])
    assert "chat two blocked notice" in chat_two_text
    assert "approval-chat-2" in chat_two_text
    assert "chat one input" not in chat_two_text


def test_legacy_turn_state_without_chat_id_remains_visible():
    state = {
        "turn_states": {
            "turn-legacy": _turn(
                "turn-legacy",
                "legacy input",
                chat_id=None,
                jev={
                    "status": "blocked",
                    "notice": {"text": "legacy notice"},
                },
            ),
        },
    }
    messages = _turn_state_messages_from_state(
        state,
        session_id="session-1",
        chat_id="chat-1",
    )
    text = str([m.model_dump(mode="json") for m in messages])
    assert "legacy input" in text
    assert "legacy notice" in text


def test_filtered_anchor_does_not_emit_orphan_notice():
    state = {
        "turn_states": {
            "turn-invalid": _turn(
                "turn-invalid",
                "not a user anchor",
                chat_id="chat-1",
                role="assistant",
                jev={
                    "status": "blocked",
                    "notice": {"text": "orphan notice"},
                },
            ),
            "turn-other": _turn(
                "turn-other",
                "other chat",
                chat_id="chat-2",
                jev={
                    "status": "blocked",
                    "notice": {"text": "other chat notice"},
                },
            ),
        },
    }
    messages = _turn_state_messages_from_state(
        state,
        session_id="session-1",
        chat_id="chat-1",
    )
    assert messages == []


@pytest.mark.asyncio
async def test_build_chat_history_isolates_turn_states_between_chats():
    state = {
        "turn_states": {
            "turn-1": _turn(
                "turn-1",
                "chat one input",
                chat_id="chat-1",
                jev={
                    "status": "blocked",
                    "notice": {"text": "chat one notice"},
                },
            ),
            "turn-2": _turn(
                "turn-2",
                "chat two input",
                chat_id="chat-2",
                jev={
                    "status": "blocked",
                    "notice": {"text": "chat two notice"},
                },
            ),
        },
    }
    chat_one_spec = ChatSpec(
        id="chat-1",
        session_id="session-1",
        user_id="user-1",
    )
    chat_two_spec = ChatSpec(
        id="chat-2",
        session_id="session-1",
        user_id="user-1",
    )

    history_one = await _build_chat_history(
        chat_one_spec,
        session=SimpleNamespace(),
        workspace=SimpleNamespace(),
        status_override="idle",
        state=state,
    )
    history_two = await _build_chat_history(
        chat_two_spec,
        session=SimpleNamespace(),
        workspace=SimpleNamespace(),
        status_override="idle",
        state=state,
    )

    one_ids = {message.id for message in history_one.messages}
    assert one_ids == {"turn-1", "turn-1:jev"}
    one_text = str([m.model_dump(mode="json") for m in history_one.messages])
    assert "chat one notice" in one_text
    assert "chat two" not in one_text

    two_ids = {message.id for message in history_two.messages}
    assert two_ids == {"turn-2", "turn-2:jev"}
    two_text = str([m.model_dump(mode="json") for m in history_two.messages])
    assert "chat two notice" in two_text
    assert "chat one" not in two_text


@pytest.mark.asyncio
async def test_archived_anchor_drops_paired_jev_notice_and_approval_card(
    tmp_path,
):
    chat_id = str(uuid.uuid4())
    state = {
        "turn_states": {
            "turn-archived": _turn(
                "turn-archived",
                "archived input",
                chat_id=chat_id,
                jev={
                    "status": "pending_approval",
                    "approval_action": {
                        "requestId": "approval-archived",
                        "toolName": "用户输入检查",
                    },
                    "notice": {"text": "archived pending notice"},
                },
            ),
            "turn-live": _turn(
                "turn-live",
                "live input",
                chat_id=chat_id,
                jev={
                    "status": "blocked",
                    "notice": {"text": "live notice"},
                },
            ),
        },
    }
    messages = _turn_state_messages_from_state(
        state,
        session_id="session-1",
        chat_id=chat_id,
    )
    assert [m.id for m in messages] == [
        "turn-archived",
        "turn-archived:jev",
        "turn-live",
        "turn-live:jev",
    ]

    workspace = SimpleNamespace(workspace_dir=tmp_path)
    store = _archive_store(workspace)
    assert store is not None
    archived = Msg(
        name="user",
        role="user",
        content="archived input",
        timestamp="2026-12-16T00:00:00+00:00",
    )
    archived.id = "turn-archived"
    await store.commit(chat_id, [archived])

    result = await _filter_archived_turn_messages(
        workspace,
        chat_id,
        messages,
    )

    assert [m.id for m in result] == ["turn-live", "turn-live:jev"]
    result_text = str([m.model_dump(mode="json") for m in result])
    assert "approval-archived" not in result_text
    assert "archived pending notice" not in result_text
    assert "live notice" in result_text


@pytest.mark.asyncio
async def test_build_chat_history_drops_archived_anchor_and_paired_jev_output(
    tmp_path,
):
    chat_id = str(uuid.uuid4())
    earlier = Msg("Friday", "earlier answer", "assistant")
    earlier.id = "memory-earlier"
    state = {
        "turn_states": {
            "turn-archived": _turn(
                "turn-archived",
                "archived input",
                chat_id=chat_id,
                jev={
                    "status": "pending_approval",
                    "request_id": "approval-archived",
                    "approval_action": {
                        "requestId": "approval-archived",
                        "toolName": "用户输入检查",
                    },
                    "notice": {"text": "archived pending notice"},
                },
            ),
            "turn-live": _turn(
                "turn-live",
                "live input",
                chat_id=chat_id,
                jev={
                    "status": "blocked",
                    "notice": {"text": "live notice"},
                },
            ),
        },
        "agent": {
            "memory": {
                "content": [[earlier.to_dict(), []]],
            },
        },
    }
    workspace = SimpleNamespace(workspace_dir=tmp_path)
    store = _archive_store(workspace)
    assert store is not None
    archived = Msg(
        name="user",
        role="user",
        content="archived input",
        timestamp="2026-12-16T00:00:00+00:00",
    )
    archived.id = "turn-archived"
    await store.commit(chat_id, [archived])

    spec = ChatSpec(
        id=chat_id,
        session_id="session-1",
        user_id="user-1",
    )
    history = await _build_chat_history(
        spec,
        session=SimpleNamespace(),
        workspace=workspace,
        status_override="idle",
        state=state,
    )

    by_id = {message.id: message for message in history.messages}
    assert set(by_id) == {
        "turn-live",
        "turn-live:jev",
        "memory-earlier",
    }
    assert "turn-archived" not in by_id
    assert "turn-archived:jev" not in by_id

    def _text(message):
        content = message.content
        if isinstance(content, str):
            return content
        parts = []
        for block in content:
            block_type = (
                block.get("type")
                if isinstance(block, dict)
                else getattr(block, "type", None)
            )
            if block_type != "text":
                continue
            value = (
                block.get("text")
                if isinstance(block, dict)
                else getattr(block, "text", None)
            )
            if isinstance(value, str):
                parts.append(value)
        return "\n".join(parts)

    assert _text(by_id["turn-live"]) == "live input"
    assert _text(by_id["turn-live:jev"]) == "live notice"
    assert _text(by_id["memory-earlier"]) == "earlier answer"

    def _has_approval_action(message):
        metadata = message.metadata or {}
        for candidate in (metadata, metadata.get("metadata")):
            if isinstance(candidate, dict) and "approval_action" in candidate:
                return True
        return False

    assert all(not _has_approval_action(m) for m in history.messages)
    for message in history.messages:
        assert "archived pending notice" not in _text(message)
        assert "approval-archived" not in str(message.metadata or {})


@pytest.mark.asyncio
async def test_orphan_notice_follows_anchor_archive_membership(tmp_path):
    chat_id = str(uuid.uuid4())
    workspace = SimpleNamespace(workspace_dir=tmp_path)
    store = _archive_store(workspace)
    assert store is not None

    archived_notice = _turn_state_jev_notice_message(
        "turn-archived",
        _turn(
            "turn-archived",
            "archived input",
            chat_id=chat_id,
            jev={
                "status": "blocked",
                "notice": {"text": "archived notice"},
            },
        ),
        chat_id=chat_id,
    )
    live_notice = _turn_state_jev_notice_message(
        "turn-live",
        _turn(
            "turn-live",
            "live input",
            chat_id=chat_id,
            jev={
                "status": "blocked",
                "notice": {"text": "live notice"},
            },
        ),
        chat_id=chat_id,
    )
    assert archived_notice is not None
    assert live_notice is not None
    assert archived_notice.metadata["jev_anchor_id"] == "turn-archived"
    assert live_notice.metadata["jev_anchor_id"] == "turn-live"

    archived = Msg(
        name="user",
        role="user",
        content="archived input",
        timestamp="2026-12-16T00:00:00+00:00",
    )
    archived.id = "turn-archived"
    await store.commit(chat_id, [archived])

    result = await _filter_archived_turn_messages(
        workspace,
        chat_id,
        [archived_notice, live_notice],
    )

    assert [m.id for m in result] == ["turn-live:jev"]
