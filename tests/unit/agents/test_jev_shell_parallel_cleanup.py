# -*- coding: utf-8 -*-
"""Parallel Jev shell approval cleanup keeps sibling denied marks."""

from __future__ import annotations

from agentscope.message import Msg

from swe.app.jev import shell as jev_shell
from swe.security.tool_guard.models import TOOL_GUARD_DENIED_MARK


def _tool_use(call_id: str, command: str) -> dict:
    return {
        "type": "tool_use",
        "id": call_id,
        "name": "execute_shell_command",
        "input": {"command": command},
    }


def _pending_artifact(call_id: str) -> Msg:
    return Msg(
        "system",
        [
            {
                "type": "tool_result",
                "id": call_id,
                "name": "execute_shell_command",
                "output": {
                    "isError": True,
                    "error_type": "approval_required",
                    "content": [{"type": "text", "text": "needs approval"}],
                },
            },
        ],
        "system",
    )


def _waiting_card(request_id: str) -> Msg:
    return Msg(
        "Friday",
        "waiting",
        "assistant",
        metadata={
            "approval_action": {
                "requestId": request_id,
                "toolName": "execute_shell_command",
            },
        },
    )


def _state_with_parallel_approvals() -> dict:
    source = Msg(
        "Friday",
        [
            _tool_use("call-1", "rm -rf one"),
            _tool_use("call-2", "rm -rf two"),
        ],
        "assistant",
    )
    pending_one = _pending_artifact("call-1")
    pending_two = _pending_artifact("call-2")
    waiting_one = _waiting_card("approval-1")
    waiting_two = _waiting_card("approval-2")
    return {
        "agent": {
            "memory": {
                "content": [
                    [source.to_dict(), [TOOL_GUARD_DENIED_MARK]],
                    [pending_one.to_dict(), [TOOL_GUARD_DENIED_MARK]],
                    [waiting_one.to_dict(), []],
                    [pending_two.to_dict(), [TOOL_GUARD_DENIED_MARK]],
                    [waiting_two.to_dict(), []],
                ],
            },
        },
    }


def _has_pending_artifact(state: dict, call_id: str) -> bool:
    for entry in state["agent"]["memory"]["content"]:
        payload = entry[0]
        content = payload.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if (
                isinstance(block, dict)
                and block.get("type") == "tool_result"
                and block.get("id") == call_id
            ):
                output = block.get("output")
                if (
                    isinstance(output, dict)
                    and output.get("error_type") == "approval_required"
                ):
                    return True
    return False


def _has_approval_card(state: dict, request_id: str) -> bool:
    for entry in state["agent"]["memory"]["content"]:
        payload = entry[0]
        metadata = payload.get("metadata")
        if not isinstance(metadata, dict):
            continue
        action = metadata.get("approval_action")
        if isinstance(action, dict) and action.get("requestId") == request_id:
            return True
    return False


def _shared_source_entry(state: dict) -> list:
    def _has_tool_use_id(entry: dict, call_id: str) -> bool:
        content = entry.get("content")
        if not isinstance(content, list):
            return False
        return any(
            isinstance(block, dict)
            and block.get("type") == "tool_use"
            and block.get("id") == call_id
            for block in content
        )

    return next(
        entry
        for entry in state["agent"]["memory"]["content"]
        if entry[0].get("role") == "assistant"
        and _has_tool_use_id(entry[0], "call-1")
        and _has_tool_use_id(entry[0], "call-2")
    )


def test_rejecting_one_parallel_shell_keeps_sibling_denied_mark():
    state = _state_with_parallel_approvals()
    jev_shell.apply_shell_rejection_to_state(
        state,
        request_id="approval-1",
        tool_call={
            "id": "call-1",
            "name": "execute_shell_command",
            "input": {"command": "rm -rf one"},
        },
        detail="rejected one",
    )
    assert not _has_pending_artifact(state, "call-1")
    assert not _has_approval_card(state, "approval-1")
    assert _has_pending_artifact(state, "call-2")
    assert _has_approval_card(state, "approval-2")
    pending_two = next(
        entry
        for entry in state["agent"]["memory"]["content"]
        if entry[0].get("role") == "system"
        and entry[0]["content"][0].get("id") == "call-2"
    )
    assert TOOL_GUARD_DENIED_MARK in pending_two[1]
    shared_source = _shared_source_entry(state)
    assert TOOL_GUARD_DENIED_MARK in shared_source[1]

    # Sibling can still be resolved and cleaned up afterwards.
    jev_shell.apply_shell_rejection_to_state(
        state,
        request_id="approval-2",
        tool_call={
            "id": "call-2",
            "name": "execute_shell_command",
            "input": {"command": "rm -rf two"},
        },
        detail="rejected two",
    )
    assert not _has_pending_artifact(state, "call-2")
    assert not _has_approval_card(state, "approval-2")
    assert not any(
        _has_pending_artifact(state, call_id)
        for call_id in ("call-1", "call-2")
    )
    shared_source = _shared_source_entry(state)
    assert TOOL_GUARD_DENIED_MARK not in shared_source[1]


class _Memory:
    def __init__(self, content):
        self.content = content

    async def add(self, msg):
        self.content.append((msg, []))


async def test_live_msg_memory_rejection_keeps_sibling_mark():
    source = Msg(
        "Friday",
        [_tool_use("call-1", "rm -rf one")],
        "assistant",
    )
    source_two = Msg(
        "Friday",
        [_tool_use("call-2", "rm -rf two")],
        "assistant",
    )
    pending_two = _pending_artifact("call-2")
    waiting_two = _waiting_card("approval-2")
    memory = _Memory(
        [
            (source, [TOOL_GUARD_DENIED_MARK]),
            (_pending_artifact("call-1"), [TOOL_GUARD_DENIED_MARK]),
            (_waiting_card("approval-1"), []),
            (source_two, [TOOL_GUARD_DENIED_MARK]),
            (pending_two, [TOOL_GUARD_DENIED_MARK]),
            (waiting_two, []),
        ],
    )
    await jev_shell.apply_shell_rejection_to_memory(
        memory,
        request_id="approval-1",
        tool_call={
            "id": "call-1",
            "name": "execute_shell_command",
            "input": {"command": "rm -rf one"},
        },
    )
    remaining = memory.content
    pending_two_marks = next(
        entry[1] for entry in remaining if entry[0] is pending_two
    )
    assert TOOL_GUARD_DENIED_MARK in pending_two_marks
    assert any(entry[0] is waiting_two for entry in remaining)
    source_marks = next(entry[1] for entry in remaining if entry[0] is source)
    assert TOOL_GUARD_DENIED_MARK not in source_marks
    source_two_marks = next(
        entry[1] for entry in remaining if entry[0] is source_two
    )
    assert TOOL_GUARD_DENIED_MARK in source_two_marks


async def test_live_msg_memory_shared_source_mark_kept_then_cleared():
    shared_source = Msg(
        "Friday",
        [
            _tool_use("call-1", "rm -rf one"),
            _tool_use("call-2", "rm -rf two"),
        ],
        "assistant",
    )
    pending_one = _pending_artifact("call-1")
    pending_two = _pending_artifact("call-2")
    waiting_one = _waiting_card("approval-1")
    waiting_two = _waiting_card("approval-2")
    memory = _Memory(
        [
            (shared_source, [TOOL_GUARD_DENIED_MARK]),
            (pending_one, [TOOL_GUARD_DENIED_MARK]),
            (waiting_one, []),
            (pending_two, [TOOL_GUARD_DENIED_MARK]),
            (waiting_two, []),
        ],
    )
    await jev_shell.apply_shell_rejection_to_memory(
        memory,
        request_id="approval-1",
        tool_call={
            "id": "call-1",
            "name": "execute_shell_command",
            "input": {"command": "rm -rf one"},
        },
    )
    remaining = memory.content
    shared_source_marks = next(
        entry[1] for entry in remaining if entry[0] is shared_source
    )
    assert TOOL_GUARD_DENIED_MARK in shared_source_marks
    pending_two_marks = next(
        entry[1] for entry in remaining if entry[0] is pending_two
    )
    assert TOOL_GUARD_DENIED_MARK in pending_two_marks
    assert all(entry[0] is not pending_one for entry in remaining)
    assert all(entry[0] is not waiting_one for entry in remaining)
    assert any(entry[0] is waiting_two for entry in remaining)

    await jev_shell.apply_shell_rejection_to_memory(
        memory,
        request_id="approval-2",
        tool_call={
            "id": "call-2",
            "name": "execute_shell_command",
            "input": {"command": "rm -rf two"},
        },
    )
    remaining = memory.content
    shared_source_marks = next(
        entry[1] for entry in remaining if entry[0] is shared_source
    )
    assert TOOL_GUARD_DENIED_MARK not in shared_source_marks
    assert all(entry[0] is not pending_two for entry in remaining)
    assert all(entry[0] is not waiting_two for entry in remaining)
    for entry in remaining:
        msg = entry[0]
        content = getattr(msg, "content", None)
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                output = block.get("output")
                assert not (
                    isinstance(output, dict)
                    and output.get("error_type") == "approval_required"
                )


async def test_approving_one_parallel_shell_keeps_sibling_artifacts():
    source = Msg(
        "Friday",
        [
            _tool_use("call-1", "rm -rf one"),
            _tool_use("call-2", "rm -rf two"),
        ],
        "assistant",
    )
    pending_one = _pending_artifact("call-1")
    pending_two = _pending_artifact("call-2")
    waiting_one = _waiting_card("approval-1")
    waiting_two = _waiting_card("approval-2")
    memory = _Memory(
        [
            (source, [TOOL_GUARD_DENIED_MARK]),
            (pending_one, [TOOL_GUARD_DENIED_MARK]),
            (waiting_one, []),
            (pending_two, [TOOL_GUARD_DENIED_MARK]),
            (waiting_two, []),
        ],
    )
    changed = await jev_shell.cleanup_approved_shell_replay(
        memory,
        request_id="approval-1",
        tool_call={
            "id": "call-1",
            "name": "execute_shell_command",
            "input": {"command": "rm -rf one"},
        },
    )
    assert changed is True
    remaining = memory.content
    assert all(entry[0] is not pending_one for entry in remaining)
    assert any(entry[0] is waiting_one for entry in remaining)
    assert "approval_action" not in (waiting_one.metadata or {})
    assert any(entry[0] is pending_two for entry in remaining)
    assert any(entry[0] is waiting_two for entry in remaining)
    assert "approval_action" in waiting_two.metadata
    assert TOOL_GUARD_DENIED_MARK in source_marks(remaining, source)
    assert TOOL_GUARD_DENIED_MARK in source_marks(remaining, pending_two)


def source_marks(entries, target):
    return next(entry[1] for entry in entries if entry[0] is target)
