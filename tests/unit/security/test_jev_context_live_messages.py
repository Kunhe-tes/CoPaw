# -*- coding: utf-8 -*-
"""Live Msg fallback tests for Jev conversation history."""

from __future__ import annotations

from agentscope.message import Msg

from swe.app.jev.shell import build_shell_state
from swe.app.runner.hidden_context_injection import (
    HIDDEN_CONTEXT_METADATA_KEY,
    append_hidden_context_to_user_message,
)
from swe.security.jev.context import (
    _entry_from_message,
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


def test_malformed_msg_content_falls_back_to_block_text_extraction():
    malformed = Msg("user", ["hello"], "user")
    malformed.id = "m-malformed"
    assert memory_user_texts([(malformed, [])]) == ["hello"]
    entry = _entry_from_message(malformed)
    assert entry is not None
    assert entry["text"] == "hello"


class _ToDictOnlyMessage:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def to_dict(self) -> dict:
        return dict(self._payload)


def test_to_dict_only_message_is_extracted():
    message = _ToDictOnlyMessage(
        {
            "id": "adapter-1",
            "role": "user",
            "content": "adapter text",
            "timestamp": "2026-01-01T00:00:00Z",
        },
    )
    entry = _entry_from_message(message)
    assert entry == {
        "id": "adapter-1",
        "text": "adapter text",
        "timestamp": "2026-01-01T00:00:00Z",
    }
    assert memory_user_texts([(message, [])]) == ["adapter text"]


def test_internal_follow_up_messages_are_skipped():
    normal = _live_user("real question", "m1")
    follow_up = Msg(
        name="system-follow-up",
        role="user",
        content="internal continuation",
        metadata={"swe_internal_follow_up": True},
    )
    follow_up.id = "m2"
    assert memory_user_texts(
        [(normal, []), (follow_up, [])],
    ) == ["real question"]
    state = {
        "turn_states": {
            "turn-follow-up": {
                "message": follow_up,
            },
            "turn-normal": {
                "message": normal,
            },
        },
        "agent": {
            "memory": {
                "content": [(normal, []), (follow_up, [])],
            },
        },
    }
    entries = user_messages_from_state(state)
    assert [entry["text"] for entry in entries] == ["real question"]
    assert [entry["id"] for entry in entries] == ["m1"]
    assert (
        user_messages_from_state(
            {"turn_states": {"turn-follow-up": {"message": follow_up}}},
        )
        == []
    )


def test_hidden_context_message_uses_visible_text_only():
    base = _live_user("visible question", "m-hard")
    hidden = append_hidden_context_to_user_message(
        base,
        ["internal directive that must not leak"],
    )
    assert HIDDEN_CONTEXT_METADATA_KEY in hidden.metadata
    entry = _entry_from_message(hidden)
    assert entry is not None
    assert entry["text"] == "visible question"
    assert "internal directive" not in entry["text"]
    assert memory_user_texts([(hidden, [])]) == ["visible question"]

    suffix = (
        "\n\n<CONSOLE-HIDDEN-CONTEXT>\nsecret directive"
        "\n</CONSOLE-HIDDEN-CONTEXT>"
    )
    dict_message = {
        "id": "m-dict",
        "role": "user",
        "content": "visible question" + suffix,
        "metadata": {
            HIDDEN_CONTEXT_METADATA_KEY: {
                "visible_text": "visible question",
                "suffix": suffix,
            },
        },
    }
    assert memory_user_texts([dict_message]) == ["visible question"]


def test_hidden_context_message_without_visible_text_is_skipped():
    message = Msg(
        name="user",
        role="user",
        content=(
            "visible\n\n<CONSOLE-HIDDEN-CONTEXT>\nsecret"
            "\n</CONSOLE-HIDDEN-CONTEXT>"
        ),
        metadata={HIDDEN_CONTEXT_METADATA_KEY: {"suffix": "secret"}},
    )
    message.id = "m-bad-marker"
    assert memory_user_texts([(message, [])]) == []
    assert _entry_from_message(message) is None
