# -*- coding: utf-8 -*-
"""Conversation-history extraction for Jev requests.

History windows only include user messages. Messages marked as blocked or
denied remain in the conversation state and therefore remain in the window.
"""

from __future__ import annotations

from typing import Any, Iterable


def _content_text(content: Any) -> str:
    """Extract user-visible text without trimming the original content."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
            continue
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            value = block.get("text")
            if isinstance(value, str) and value:
                parts.append(value)
    return "\n".join(parts)


_INTERNAL_FOLLOW_UP_METADATA_KEY = "swe_internal_follow_up"
_HIDDEN_CONTEXT_METADATA_KEY = "console_hidden_context_v1"
_MISSING = object()


def _message_field(message: Any, key: str, default: Any = None) -> Any:
    """Read one field from a message dict or Msg-like object."""
    if isinstance(message, dict):
        return message.get(key, default)
    try:
        if hasattr(message, key):
            return getattr(message, key)
    except Exception:
        return default
    to_dict = getattr(message, "to_dict", None)
    if callable(to_dict):
        try:
            payload = to_dict()
        except Exception:
            return default
        if isinstance(payload, dict):
            return payload.get(key, default)
    return default


def message_text(message: Any) -> str:
    """Return the raw text of an agentscope Msg or message dict."""
    if message is None:
        return ""
    if isinstance(message, dict):
        return _content_text(message.get("content"))
    get_text = getattr(message, "get_text_content", None)
    if callable(get_text):
        try:
            text = get_text()
        except Exception:
            text = None
        if isinstance(text, str):
            return text
    return _content_text(_message_field(message, "content", ""))


def _metadata_dicts(message: Any) -> list[dict[str, Any]]:
    """Return message metadata dictionaries, including nested markers."""
    metadata = _message_field(message, "metadata")
    if not isinstance(metadata, dict):
        return []
    dicts = [metadata]
    nested = metadata.get("metadata")
    if isinstance(nested, dict):
        dicts.append(nested)
    return dicts


def _skip_or_redact_user_text(message: Any) -> tuple[bool, str]:
    """Return ``(skip, text)`` honoring hidden and internal metadata."""
    metadata_dicts = _metadata_dicts(message)
    for metadata in metadata_dicts:
        if metadata.get(_INTERNAL_FOLLOW_UP_METADATA_KEY):
            return True, ""
    for metadata in metadata_dicts:
        marker = metadata.get(_HIDDEN_CONTEXT_METADATA_KEY, _MISSING)
        if marker is _MISSING:
            continue
        if isinstance(marker, dict) and isinstance(
            marker.get("visible_text"),
            str,
        ):
            return False, marker["visible_text"]
        # Fail closed: never forward content that may carry a hidden suffix.
        return True, ""
    return False, message_text(message)


def _turn_order(index: int, turn: Any) -> tuple[int, int]:
    order = turn.get("admission_order")
    if isinstance(order, int) and not isinstance(order, bool):
        return (order, index)
    return (index, index)


def _entry_from_message(
    message: Any,
    *,
    fallback_id: str = "",
) -> dict[str, str] | None:
    if _message_field(message, "role") != "user":
        return None
    skip, text = _skip_or_redact_user_text(message)
    if skip:
        return None
    if not isinstance(text, str):
        text = ""
    message_id = str(_message_field(message, "id") or fallback_id or "")
    if not text and not message_id:
        return None
    timestamp = _message_field(message, "timestamp")
    return {
        "id": message_id,
        "text": text,
        "timestamp": str(timestamp) if timestamp else "",
    }


def _turn_user_messages_from_state(
    state: dict[str, Any],
    *,
    chat_id: str | None = None,
) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    turn_states = state.get("turn_states")
    if not isinstance(turn_states, dict):
        return entries
    indexed = list(enumerate(turn_states.items()))
    indexed.sort(key=lambda item: _turn_order(item[0], item[1][1]))
    for _, (turn_id, turn) in indexed:
        if not isinstance(turn, dict):
            continue
        stored_chat_id = turn.get("chat_id")
        if (
            chat_id
            and isinstance(stored_chat_id, str)
            and stored_chat_id
            and stored_chat_id != chat_id
        ):
            continue
        entry = _entry_from_message(
            turn.get("message"),
            fallback_id=str(turn_id),
        )
        if entry is None:
            continue
        key = entry["id"] or f"turn-{len(entries)}"
        if key in seen:
            continue
        seen.add(key)
        entries.append(entry)
    return entries


def user_messages_from_state(
    state: Any,
    *,
    chat_id: str | None = None,
) -> list[dict[str, str]]:
    """Extract chronological user messages from durable session state."""
    if not isinstance(state, dict):
        return []
    turn_entries = _turn_user_messages_from_state(state, chat_id=chat_id)
    memory = state.get("agent", {}).get("memory", {})
    content = memory.get("content") if isinstance(memory, dict) else None
    memory_entries = _entries_from_memory_content(content)
    if not turn_entries:
        return memory_entries
    if not memory_entries:
        return turn_entries
    turn_ids = {entry["id"] for entry in turn_entries if entry.get("id")}
    older = [
        entry
        for entry in memory_entries
        if not entry.get("id") or entry["id"] not in turn_ids
    ]
    return older + turn_entries


def _entries_from_memory_content(content: Any) -> list[dict[str, str]]:
    if not isinstance(content, (list, tuple)):
        return []
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in content:
        message = item[0] if isinstance(item, (list, tuple)) and item else item
        entry = _entry_from_message(message)
        if entry is None:
            continue
        key = entry["id"] or f"memory-{len(entries)}"
        if key in seen:
            continue
        seen.add(key)
        entries.append(entry)
    return entries


def recent_user_texts(
    entries: Iterable[dict[str, str]],
    *,
    exclude_id: str | None = None,
    limit: int = 3,
) -> list[str]:
    """Return the last *limit* non-empty user messages, chronological."""
    if limit <= 0:
        return []
    filtered = [
        entry
        for entry in entries
        if not exclude_id or entry.get("id") != exclude_id
    ]
    return [entry.get("text", "") for entry in filtered[-limit:]]


def previous_user_texts(
    state: Any,
    *,
    chat_id: str | None,
    exclude_id: str | None,
    limit: int,
) -> list[str]:
    """Read previous user messages from session state."""
    return recent_user_texts(
        user_messages_from_state(state, chat_id=chat_id),
        exclude_id=exclude_id,
        limit=limit,
    )


def memory_user_texts(memory_content: Any) -> list[str]:
    """Return chronological user texts from an agent memory content list."""
    return [
        entry.get("text", "")
        for entry in _entries_from_memory_content(memory_content)
    ]


def build_conversation_history(texts: Iterable[str]) -> list[dict[str, str]]:
    """Build the Jev conversation_history payload from user texts."""
    return [{"role": "user", "content": text} for text in texts]
