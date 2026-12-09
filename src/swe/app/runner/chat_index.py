# -*- coding: utf-8 -*-
"""Best-effort indexing of newly committed visible chat text."""

from datetime import datetime, timezone
import logging
from struct import calcsize
from sys import getsizeof

from swe.content.store import (
    ChatDocument,
    ContentScope,
    _document_body,
    _json_size,
    get_content_store,
)
from .chat_search import chat_search_enabled
from .hidden_context_injection import HIDDEN_CONTEXT_METADATA_KEY

_LIST_HEADER_BYTES = getsizeof([])
_LIST_SLOT_BYTES = calcsize("P")
_TEXT_HEADER_BYTES = str.__sizeof__("é") - 1

logger = logging.getLogger(__name__)


def memory_messages(state):
    agent = state.get("agent", {}) if isinstance(state, dict) else {}
    memory = agent.get("memory", {}) if isinstance(agent, dict) else {}
    entries = memory.get("content", []) if isinstance(memory, dict) else []
    if not isinstance(entries, list):
        return []
    return [
        entry[0] if isinstance(entry, (list, tuple)) and entry else entry
        for entry in entries
    ]


def begin_capture(execution, request):
    if (
        not chat_search_enabled()
        or getattr(request, "channel", None) != "console"
        or getattr(request, "skip_history", False)
    ):
        return
    try:
        execution.chat_index_existing = {
            message.get("id")
            for message in memory_messages(execution.state)
            if isinstance(message, dict) and message.get("id")
        }
    except Exception:
        logger.warning("Failed to initialize chat indexing", exc_info=True)


def admitted(execution, turn_id, is_new):
    try:
        if is_new and hasattr(execution, "chat_index_existing"):
            turn = execution.state.get("turn_states", {}).get(turn_id, {})
            execution.chat_index_user = (
                turn_id,
                turn.get("message"),
                _turn_timestamp(turn.get("created_at"))
                or datetime.now(timezone.utc),
                _turn_timestamp(turn.get("search_index_at")),
                turn.get("search_revision", 1),
            )
    except Exception:
        logger.warning(
            "Failed to capture admitted chat message",
            exc_info=True,
        )


def _turn_timestamp(value):
    if isinstance(value, str):
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result if result.tzinfo else result.replace(tzinfo=timezone.utc)
    return None


def index_message(
    owner,
    chat,
    message,
    message_key,
    occurred_at,
    index_at=None,
    revision=1,
):
    reservation = None
    try:
        if not chat_search_enabled():
            return
        if not isinstance(message, dict):
            message = message.to_dict()
        if not isinstance(message, dict):
            return
        scope = getattr(
            getattr(getattr(owner, "_chat_manager", None), "_repo", None),
            "scope",
            None,
        )
        if (
            scope is None
            or chat is None
            or getattr(chat, "channel", None) != "console"
        ):
            return
        role = message.get("role")
        if role not in {"user", "assistant"} or not message_key:
            return
        store = get_content_store()
        if store is None:
            return
        document = ChatDocument(
            ContentScope(
                scope.service_unit_id,
                scope.source_id,
                scope.tenant_id,
                scope.agent_id,
            ),
            str(chat.id),
            str(chat.user_id),
            str(message_key),
            role,
            occurred_at,
            index_at,
            revision,
        )
        reservation = store.reserve(document)
        if reservation is None:
            return
        content = message.get("content")
        metadata = message.get("metadata")
        marker = (
            metadata.get(HIDDEN_CONTEXT_METADATA_KEY)
            if isinstance(metadata, dict)
            else None
        )
        if (
            role == "user"
            and isinstance(marker, dict)
            and isinstance(marker.get("visible_text"), str)
            and isinstance(marker.get("suffix"), str)
        ):
            content = marker["visible_text"]
        _submit_visible_text(reservation, document, content)
    except Exception:
        if reservation is not None:
            reservation.discard()
        logger.warning("Failed to index committed chat message", exc_info=True)


def _text_character_width(text: str) -> int:
    if text.isascii():
        return 1
    # CPython compact non-ASCII strings have the same header at every width.
    # Cached representations can add bytes, so round up to a supported width.
    data_bytes = str.__sizeof__(text) - _TEXT_HEADER_BYTES
    if data_bytes <= len(text):
        return 1
    if data_bytes <= 2 * len(text):
        return 2
    return 4


def _submit_visible_text(reservation, document, content):
    blocks = ()
    if isinstance(content, str):
        blocks = (content,)
    elif isinstance(content, list):
        blocks = (
            block.get("text")
            for block in content
            if isinstance(block, dict) and block.get("type", "text") == "text"
        )

    # An empty JSON string contributes the two quotes for all the text.
    envelope_size = _json_size(_document_body(document, {"text": ""})) - 2
    text_size = 2
    parts = []
    characters = 0
    width = 1
    for block in blocks:
        if not isinstance(block, str) or not block:
            continue
        separator_size = 2 if parts else 0  # JSON encodes the newline as \n.
        remaining = document.body_limit - envelope_size - text_size
        block_size = len(block) + separator_size
        # Every character takes at least one byte. Skip sizing a block that
        # already exceeds the document limit.
        if block_size <= remaining:
            block_size = _json_size(block) - 2 + separator_size
        if block_size > remaining:
            reservation.discard("oversize")
            return
        text_size += block_size
        characters += len(block) + bool(parts)
        width = max(width, _text_character_width(block))
        if parts:
            string_size = _TEXT_HEADER_BYTES + width * characters
        else:
            string_size = getsizeof(block)
        body_size = envelope_size + text_size
        retained_extra = max(0, string_size - body_size)
        # Budget for the list header and overallocated reference slots.
        parts_size = _LIST_HEADER_BYTES + 2 * _LIST_SLOT_BYTES * (
            len(parts) + 1
        )
        if not reservation.replace_size(
            body_size,
            extra_bytes=retained_extra + parts_size,
        ):
            return
        parts.append(block)

    if not parts:
        if document.revision <= 1:
            reservation.discard()
            return
        if envelope_size + text_size > document.body_limit:
            reservation.discard("oversize")
            return
    text = "\n".join(parts)
    parts.clear()
    body_size = envelope_size + text_size
    if not reservation.replace_size(
        body_size,
        extra_bytes=max(0, getsizeof(text) - body_size),
    ):
        return
    reservation.submit({"text": text}, json_size=text_size)


def index_admitted(owner, execution, chat):
    try:
        pending = getattr(execution, "chat_index_user", None)
        if pending:
            execution.chat_index_user = None
            message_key, message, occurred_at, index_at, revision = pending
            index_message(
                owner,
                chat,
                message,
                message_key,
                occurred_at,
                index_at,
                revision,
            )
    except Exception:
        logger.warning("Failed to index admitted chat message", exc_info=True)


def index_committed(owner, execution, chat):
    try:
        existing = getattr(execution, "chat_index_existing", None)
        if existing is None:
            return
        now = datetime.now(timezone.utc)
        for message in memory_messages(execution.state):
            if (
                not isinstance(message, dict)
                or message.get("role") != "assistant"
            ):
                continue
            message_id = message.get("id")
            if message_id and message_id not in existing:
                existing.add(message_id)
                index_message(owner, chat, message, message_id, now)
    except Exception:
        logger.warning(
            "Failed to index committed assistant messages",
            exc_info=True,
        )


def index_stop_append(owner, runtime, message):
    try:
        index_message(
            owner,
            runtime.chat,
            message,
            message.id,
            datetime.now(timezone.utc),
        )
    except Exception:
        logger.warning("Failed to index stop append", exc_info=True)


async def index_existing_chat(owner, execution, request, session_id, user_id):
    """Index an admitted turn even if runtime setup later exits early."""
    try:
        if not getattr(execution, "chat_index_user", None):
            return
        manager = getattr(owner, "_chat_manager", None)
        if manager is None:
            return
        meta = getattr(request, "channel_meta", None) or {}
        chat_id = meta.get("chat_id")
        if chat_id:
            chat = await manager.get_chat(chat_id)
        else:
            chat = await manager.get_chat_by_session(
                session_id,
                "console",
                user_id,
            )
        if (
            chat is not None
            and chat.session_id == session_id
            and chat.user_id == user_id
            and chat.channel == "console"
        ):
            index_admitted(owner, execution, chat)
    except Exception:
        logger.warning("Failed to resolve chat for indexing", exc_info=True)
