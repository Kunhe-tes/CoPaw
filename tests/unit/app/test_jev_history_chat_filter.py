# -*- coding: utf-8 -*-
"""History filtering tests for Jev notices across chats."""

from __future__ import annotations

from swe.app.runner.api import _turn_state_messages_from_state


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
