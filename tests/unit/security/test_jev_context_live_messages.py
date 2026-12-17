# -*- coding: utf-8 -*-
"""Live Msg fallback tests for Jev conversation history."""

from __future__ import annotations

from agentscope.message import Msg

from swe.app.jev.shell import build_shell_state
from swe.security.jev.context import (
    memory_user_texts,
    previous_user_texts,
    user_messages_from_state,
)


def _live_user(text: str, msg_id: str) -> Msg:
    message = Msg("user", text, "user")
    message.id = msg_id
    return message


def test_memory_user_texts_reads_live_msg_entries():
    user_one = _live_user("live one", "m1")
    user_two = _live_user("live two", "m2")
    assistant = Msg("Friday", "assistant answer", "assistant")
    assistant.id = "a1"
    content = [
        (user_one, []),
        [user_two, []],
        (assistant, []),
    ]
    assert memory_user_texts(content) == ["live one", "live two"]


def test_user_messages_from_state_merges_live_msg_memory():
    user_one = _live_user("live one", "m1")
    user_two = _live_user("live two", "m2")
    state = {
        "turn_states": {
            "turn-1": {
                "chat_id": "chat-1",
                "message": {
                    "id": "turn-1",
                    "name": "user",
                    "role": "user",
                    "content": "current",
                    "metadata": {},
                },
            },
        },
        "agent": {
            "memory": {
                "content": [
                    (user_one, []),
                    [user_two, []],
                ],
            },
        },
    }
    entries = user_messages_from_state(state, chat_id="chat-1")
    assert [entry["text"] for entry in entries] == [
        "live one",
        "live two",
        "current",
    ]
    assert previous_user_texts(
        state,
        chat_id="chat-1",
        exclude_id="turn-1",
        limit=2,
    ) == ["live one", "live two"]


def test_build_shell_state_falls_back_to_live_msg_history():
    first = _live_user("first question", "m1")
    second = _live_user("second question", "m2")
    current = _live_user("current question", "m3")
    state = build_shell_state(
        {},
        memory_content=[(first, []), (second, []), (current, [])],
        command="ls",
        working_directory="/workspace",
    )
    assert state["current_user_input"] == "current question"
    assert state["conversation_history"] == [
        {"role": "user", "content": "first question"},
        {"role": "user", "content": "second question"},
    ]
    assert state["command"] == "ls"
    assert state["working_directory"] == "/workspace"
