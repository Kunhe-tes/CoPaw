# -*- coding: utf-8 -*-
"""Task-owned capture state; a child task cannot mutate its parent's chat."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import json
import logging
from typing import Any

from .agent_trace_sdk import get_current_span
from .chat_projection import chat_limit, project_chat_output, project_message
from .sanitizer import _redact_trace_text

logger = logging.getLogger(__name__)
_current: ContextVar[ChatCapture | None] = ContextVar(
    "agent_chat_capture",
    default=None,
)
_authorized_capture_task: ContextVar[asyncio.Task[Any] | None] = ContextVar(
    "agent_chat_capture_task",
    default=None,
)
_capture_task_handoff: ContextVar[asyncio.Task[Any] | None] = ContextVar(
    "agent_chat_capture_task_handoff",
    default=None,
)
_chat_input_holder: ContextVar[dict[str, Any] | None] = ContextVar(
    "agent_chat_input_holder",
    default=None,
)


@contextmanager
def chat_input_capture_holder(span: Any = None):
    """Keep projected chat input available until the SDK decorator finalizes.

    The holder is owned by the task that creates it.  Only that task, or a
    model-call child task explicitly authorized through the capture handoff
    scopes, may write the captured input.
    """
    holder: dict[str, Any] = {
        "task": _current_task(),
        "span": span,
        "explicit_span": span is not None,
        "capture": None,
        "payload": None,
    }
    token = _chat_input_holder.set(holder)
    try:
        yield holder
    finally:
        _chat_input_holder.reset(token)


def _current_task() -> asyncio.Task[Any] | None:
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None


def _chat_input_holder_accessible(
    holder: dict[str, Any],
    task: asyncio.Task[Any] | None,
) -> bool:
    owner = holder.get("task")
    capture = _current.get()
    bound_capture = holder.get("capture")
    span = holder.get("span")
    if owner is task:
        if bound_capture is not None and capture is not None:
            if capture is not bound_capture:
                return False
        if (
            span is not None
            and capture is not None
            and getattr(capture, "span", None) is not span
        ):
            return False
        return True
    if _authorized_capture_task.get() is not task:
        return False
    if capture is None or getattr(capture, "task", None) is not owner:
        return False
    if bound_capture is not None and capture is not bound_capture:
        return False
    return span is None or getattr(capture, "span", None) is span


def record_chat_input(payload: Any) -> None:
    """Store the latest projected model input for the active chat call."""
    holder = _chat_input_holder.get()
    if holder is None:
        return
    if not _chat_input_holder_accessible(holder, _current_task()):
        logger.debug(
            "Ignored chat input capture from a task not owning the holder",
        )
        return
    holder["payload"] = payload


def current_chat_input_payload() -> Any | None:
    """Return the projected model input captured for the active chat call."""
    holder = _chat_input_holder.get()
    if holder is None:
        return None
    if not _chat_input_holder_accessible(holder, _current_task()):
        return None
    return holder.get("payload")


def write_payload(span: Any, key: str, payload: Any) -> None:
    try:
        span.set_attribute(
            key,
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )
    except Exception:
        logger.warning("Agent trace payload capture failed", exc_info=True)


def capture_safely(function):
    """Projection failures must never replace a business result or exception."""

    @wraps(function)
    def call(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception:
            logger.warning("Agent trace capture failed", exc_info=True)
            return None

    return call


def _snapshot_value(value, budget, depth=0):
    if budget[0] <= 0 or depth > 20:
        budget[1] = True
        return None
    if isinstance(value, str):
        # Immutable strings need no copy. Redact the complete value before
        # cutting it, or exact secrets/patterns could become unrecognizable.
        if len(value) > budget[0] // 4:
            encoded = value.encode("utf-8")
            if len(encoded) > budget[0]:
                encoded = _redact_trace_text(value).encode("utf-8")
                if len(encoded) > budget[0]:
                    budget[1] = True
                    encoded = encoded[: budget[0]]
                value = encoded.decode("utf-8", errors="ignore")
            budget[0] -= len(encoded)
        else:
            budget[0] -= len(value.encode("utf-8"))
        return value
    budget[0] -= 16
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if budget[0] <= 0:
                budget[1] = True
                break
            key = _snapshot_value(str(key), budget, depth + 1)
            result[key] = _snapshot_value(item, budget, depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        result = []
        for item in value:
            if budget[0] <= 0:
                budget[1] = True
                break
            result.append(_snapshot_value(item, budget, depth + 1))
        return result
    return value if isinstance(value, (int, float, bool, type(None))) else None


_turn_capture: ContextVar[tuple[Any, Any] | None] = ContextVar(
    "agent_turn_capture",
    default=None,
)


@contextmanager
def turn_capture_scope(capture):
    token = _turn_capture.set((asyncio.current_task(), capture))
    try:
        yield
    finally:
        _turn_capture.reset(token)


def mark_turn_cancelled():
    state = _turn_capture.get()
    if state is not None and state[0] is asyncio.current_task():
        state[1].cancelled = True


@dataclass
class ChatCapture:
    span: Any
    task: Any
    last_output: Any = None
    snapshot_truncated: bool = False

    @capture_safely
    def snapshot(self, response: Any) -> None:
        # Detach one bounded snapshot without serializing cumulative JSON per token.
        budget = [chat_limit(), False]
        self.last_output = _snapshot_value(project_message(response), budget)
        self.snapshot_truncated = budget[1]


def current_capture() -> ChatCapture | None:
    capture = _current.get()
    task = asyncio.current_task()
    if capture is None or (
        capture.task is not task and _authorized_capture_task.get() is not task
    ):
        return None
    return capture


@contextmanager
def model_call_capture_handoff_scope():
    """Pass capture permission from the chat owner into its model-call task."""
    capture = _current.get()
    task = asyncio.current_task()
    if capture is None or task is not capture.task:
        yield
        return
    token = _capture_task_handoff.set(task)
    try:
        yield
    finally:
        _capture_task_handoff.reset(token)


@contextmanager
def model_call_capture_task_scope():
    """Authorize only the handed-off model-call task to write the capture."""
    capture = _current.get()
    task = asyncio.current_task()
    if (
        capture is None
        or task is capture.task
        or _capture_task_handoff.get() is not capture.task
    ):
        yield
        return
    handoff_token = _capture_task_handoff.set(None)
    task_token = _authorized_capture_task.set(task)
    try:
        yield
    finally:
        _authorized_capture_task.reset(task_token)
        _capture_task_handoff.reset(handoff_token)


@contextmanager
def chat_capture_scope():
    span = get_current_span()
    if span is None or not getattr(span, "is_recording", False):
        yield
        return
    capture = ChatCapture(span, asyncio.current_task())
    token = _current.set(capture)
    holder = _chat_input_holder.get()
    bound_holder = None
    previous_capture = None
    previous_span = None
    span_bound = False
    if holder is not None and holder.get("task") is capture.task:
        bound_holder = holder
        previous_capture = holder.get("capture")
        holder["capture"] = capture
        if not holder.get("explicit_span"):
            previous_span = holder.get("span")
            holder["span"] = span
            span_bound = True
    try:
        yield
    except BaseException as exc:
        status = (
            "cancelled"
            if isinstance(exc, (asyncio.CancelledError, GeneratorExit))
            else "failed"
        )
        output = capture_safely(project_chat_output)(
            capture.last_output,
            status,
        )
        output = output or {
            "schema_version": 2,
            "capture": {"capture_error": True},
        }
        output.update(status=status, complete=False)
        if capture.snapshot_truncated:
            output["capture"]["truncated"] = True
            output["text_truncated"] = True
        write_payload(span, "cmb.output.arguments", output)
        raise
    finally:
        if bound_holder is not None:
            bound_holder["capture"] = previous_capture
            if span_bound:
                bound_holder["span"] = previous_span
        _current.reset(token)


class TurnCapture:
    """Keep the latest visible snapshot per message, within one turn budget."""

    @capture_safely
    def __init__(self, span, messages):
        from .chat_projection import project_chat_input

        self.span = span
        self.messages = {}
        self.truncated = False
        self.cancelled = False
        self.snapshot_sizes = {}
        self.retained_bytes = 0
        self.enabled = span is not None and getattr(
            span,
            "is_recording",
            False,
        )
        if self.enabled:
            write_payload(
                span,
                "cmb.input.arguments",
                project_chat_input(messages, [], None),
            )

    @capture_safely
    def observe(self, message, last):
        if not self.enabled or getattr(message, "role", None) != "assistant":
            return
        metadata = getattr(message, "metadata", None) or {}
        if metadata.get("retry_status") or any(
            marker in str(metadata.get(key, "")).lower()
            for key in ("event_type", "message_type", "kind", "type")
            for marker in ("progress", "tool", "approval")
        ):
            return
        blocks = getattr(message, "content", [])
        if isinstance(blocks, list) and any(
            b.get("type") in {"tool_use", "tool_result"}
            for b in blocks
            if isinstance(b, dict)
        ):
            return
        key = getattr(message, "id", None) or "current"
        limit = chat_limit()
        budget = [limit, False]
        snapshot = _snapshot_value(project_message(message), budget)
        size = limit - budget[0]
        self.retained_bytes -= self.snapshot_sizes.pop(key, 0)
        self.messages[key] = snapshot
        self.snapshot_sizes[key] = size
        self.retained_bytes += size
        self.truncated |= budget[1]
        # Account only for the replaced snapshot; never re-project the turn.
        while self.retained_bytes > limit and len(self.messages) > 1:
            oldest = next(k for k in self.messages if k != key)
            del self.messages[oldest]
            self.retained_bytes -= self.snapshot_sizes.pop(oldest)
            self.truncated = True

    @capture_safely
    def finish(self, status):
        if not self.enabled:
            return
        from .chat_projection import bounded_payload

        if self.cancelled:
            status = "cancelled"
        payload = bounded_payload(
            {
                "schema_version": 2,
                "messages": [
                    project_chat_output(message, status)
                    for message in self.messages.values()
                ],
                "status": status,
                "complete": status == "completed",
            },
        )
        payload["capture"]["truncated"] |= self.truncated
        write_payload(self.span, "cmb.output.arguments", payload)
