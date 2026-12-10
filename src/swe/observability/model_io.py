# -*- coding: utf-8 -*-
"""Bounded snapshots at the logical model boundary."""

import logging
from dataclasses import dataclass
from datetime import datetime
from sys import getsizeof

from agentscope.model import ChatResponse
from pydantic import BaseModel

from swe.content.store import (
    ContentScope,
    ModelDocument,
    _json_size,
    get_content_store,
)

from .model_media import media_descriptor

logger = logging.getLogger(__name__)


class _BudgetExceeded(Exception):
    pass


@dataclass
class _JsonSize:
    bytes: int = 0


def _copy(value, reservation, seen=None, *, size: _JsonSize | None = None):
    """Charge before retaining each value and optionally tally its JSON bytes."""
    if seen is None:
        seen = set()
    if value is None or isinstance(value, (bool, int, float)):
        if not reservation.grow(32):
            raise _BudgetExceeded
        if size is not None:
            size.bytes += _json_size(value)
        return value
    if isinstance(value, str):
        encoded_size = _json_size(value)
        if not reservation.grow(encoded_size + 16):
            raise _BudgetExceeded
        if size is not None:
            size.bytes += encoded_size
        return value
    if isinstance(value, bytes):
        # Account for the retained descriptor even when the binary is empty.
        if not reservation.grow(256):
            raise _BudgetExceeded
        result = {"type": "binary", "available": False}
        if size is not None:
            size.bytes += _json_size(result)
        return result
    if isinstance(value, type) and issubclass(value, BaseModel):
        return _copy(value.model_json_schema(), reservation, seen, size=size)
    if isinstance(value, dict):
        descriptor = media_descriptor(value)
        if descriptor is not None:
            value = descriptor
    identity = id(value)
    if identity in seen:
        if size is not None:
            size.bytes += _json_size(None)
        return None
    seen.add(identity)
    try:
        if isinstance(value, (list, tuple)):
            if not reservation.grow(len(value) * 8 + 64):
                raise _BudgetExceeded
            result = [
                _copy(item, reservation, seen, size=size) for item in value
            ]
            if size is not None:
                size.bytes += 2 + max(0, len(result) - 1)
            return result
        public_only = not isinstance(value, dict)
        fields = getattr(value, "__dict__", None) if public_only else value
        if isinstance(fields, dict):
            return _copy_fields(
                fields,
                reservation,
                seen,
                public_only=public_only,
                size=size,
            )
        if size is not None:
            size.bytes += _json_size(None)
        return None
    finally:
        seen.remove(identity)


def _copy_fields(
    fields,
    reservation,
    seen,
    *,
    public_only,
    size,
    copy_content=None,
):
    if not reservation.grow(len(fields) * 32 + 64):
        raise _BudgetExceeded
    result = {}
    for key, item in fields.items():
        if not isinstance(key, str) or (public_only and key.startswith("_")):
            continue
        encoded_size = _json_size(key)
        if not reservation.grow(encoded_size + 16):
            raise _BudgetExceeded
        if size is not None:
            size.bytes += encoded_size + 1
        if key == "audio" and isinstance(item, dict) and "data" in item:
            # This SDK output contains encoded sound with no stable local reference.
            item = {"type": "audio", "media_reference": None}
        if key == "content" and copy_content is not None:
            result[key] = copy_content()
        else:
            result[key] = _copy(item, reservation, seen, size=size)
    if size is not None:
        size.bytes += 2 + max(0, len(result) - 1)
    return result


class _SnapshotCharge:
    """Track the new snapshot while the reservation also holds the old one."""

    def __init__(self, reservation):
        self.reservation = reservation
        self.retained = 0

    def grow(self, amount):
        if not self.reservation.grow(amount):
            return False
        self.retained += amount
        return True


_EMPTY_TEXT_CONTENT = [{"type": "text", "text": ""}]
_TEXT_CONTENT_OVERHEAD = _json_size(_EMPTY_TEXT_CONTENT) - 2


def _plain_text(value):
    """Return the immutable text for the supported ChatResponse shape."""
    if type(value) is not ChatResponse or value.get("type") != "chat":
        return None
    blocks = value.get("content")
    if type(blocks) is not list or len(blocks) != 1:
        return None
    block = blocks[0]
    if (
        type(block) is dict
        and set(block) == {"type", "text"}
        and type(block["type"]) is str
        and block["type"] == "text"
        and type(block["text"]) is str
    ):
        return block["text"]
    return None


def _suffix_json_size(text, offset, charge):
    if offset == len(text):
        return 0
    # Bound the live slice and its JSON/UTF-8 buffers to one chunk. Each
    # code point can use four bytes in memory or six after JSON escaping.
    scratch = 24 * min(4096, len(text) - offset) + 256
    if not charge.grow(scratch):
        raise _BudgetExceeded
    size = sum(
        _json_size(text[start : start + 4096]) - 2
        for start in range(offset, len(text), 4096)
    )
    if not charge.grow(-scratch):
        raise _BudgetExceeded
    return size


class _LogicalSnapshot:
    def __init__(self, reservation):
        self.reservation = reservation
        self.result = None
        self.json_size = None
        self.text_size = None
        self.content_charge = 0

    def observe(self, value):
        text = _plain_text(value)
        append = False
        if text is not None and self.text_size is not None:
            previous_text = self.result["content"][0]["text"]
            append = text.startswith(previous_text)
            offset = len(previous_text)
            del previous_text

        charge = _SnapshotCharge(self.reservation)
        size = _JsonSize()
        text_size = None
        had_snapshot = self.json_size is not None
        if text is None:
            result = _copy(value, charge, size=size)
        else:
            if append:
                text_size = self.text_size + _suffix_json_size(
                    text,
                    offset,
                    charge,
                )
            else:
                text_size = _json_size(text)
            result = _copy_fields(
                value,
                charge,
                {id(value)},
                public_only=False,
                size=size,
                copy_content=lambda: self._copy_text(
                    text,
                    text_size,
                    size,
                    charge,
                    append,
                ),
            )
        # Keep the previous snapshot charged until its replacement is built.
        # This makes the temporary old/new peak visible to the shared budget.
        if had_snapshot and not self.reservation.replace_size(charge.retained):
            raise _BudgetExceeded
        self.result = result
        self.json_size = size.bytes
        self.text_size = text_size

    def _copy_text(self, text, text_size, size, charge, append):
        size.bytes += _TEXT_CONTENT_OVERHEAD + text_size
        if append and text_size == self.text_size:
            # These copied containers and the immutable string are still owned
            # by the capture. The next frame's containers stay with the caller.
            charge.retained += self.content_charge
            return self.result["content"]

        # Reuse the upstream immutable string and build fresh containers.
        # The previous string remains charged until the snapshot is replaced.
        content_charge = (
            _retained_size(_EMPTY_TEXT_CONTENT)
            - getsizeof("")
            + max(getsizeof(text), text_size + 16)
        )
        if not charge.grow(content_charge):
            raise _BudgetExceeded
        self.content_charge = content_charge
        return [{"type": "text", "text": text}]


class ModelCapture:
    """有界捕获一次逻辑模型调用的输入与输出快照。

    ``states`` 分别记录输入与输出方向的写入结果，避免一侧丢弃被另一侧成功
    覆盖；``state`` 是用于列表展示的总体状态（优先反映输出方向）。
    """

    def __init__(self, span):
        self.span = span
        self.output = None
        self.result = None
        self._logical_snapshot = None
        self.finished = False
        self.state = None
        self.states = {"input": None, "output": None}
        self.document_ids = {"input": None, "output": None}
        context = span._context
        try:
            self.store = (
                get_content_store() if context.model_io_enabled else None
            )
        except Exception:
            self.store = None

    def _reserve(self, direction):
        context = self.span._context
        if not context.model_io_enabled:
            self.states[direction] = "disabled"
            return None
        chat_id = context.business_ref.get("chat_id")
        if not self.store or not chat_id or not context.obs_attempt_id:
            self.states[direction] = "unavailable"
            return None
        scope = context.scope
        try:
            document = ModelDocument(
                scope=ContentScope(
                    scope.service_unit_id,
                    scope.source_id,
                    scope.tenant_id,
                    scope.agent_id,
                ),
                chat_id=chat_id,
                run_id=context.obs_run_id,
                attempt_id=context.obs_attempt_id,
                span_id=self.span.span_id,
                direction=direction,
                occurred_at=datetime.fromisoformat(
                    self.span._started_at.replace("Z", "+00:00"),
                ),
            )
            reservation = self.store.reserve(document)
        except Exception:
            self.states[direction] = "dropped"
            return None
        if reservation is None:
            self.states[direction] = "dropped"
        return reservation

    def _commit(
        self,
        direction,
        reservation,
        payload,
        state,
        *,
        json_size=None,
    ):
        """提交一个方向的快照；失败时只把该方向记为丢弃。"""
        try:
            if reservation.submit(payload, json_size=json_size):
                self.states[direction] = state
                self.document_ids[direction] = reservation.document.document_id
                return
        except Exception as exc:
            logger.debug(
                "Model snapshot submit failed span_id=%s direction=%s error=%s",
                self.span.span_id,
                direction,
                type(exc).__name__,
            )
        oversize = reservation.oversize
        reservation.discard()
        self.states[direction] = "oversize" if oversize else "dropped"

    def direction_states(self) -> dict[str, str]:
        """返回非空的按方向状态，供查询侧区分输入与输出的缺失原因。"""
        states = {
            f"model_io_{direction}_state": value
            for direction, value in self.states.items()
            if value is not None
        }
        states.update(
            {
                f"model_io_{direction}_es_doc_id": document_id
                for direction, document_id in self.document_ids.items()
                if document_id is not None
            },
        )
        return states

    def input(self, messages, args, kwargs):
        self._capture_input(
            {
                "version": 1,
                "boundary": "model.call",
                "messages": messages,
                "args": args,
                "kwargs": kwargs,
            },
        )

    def _capture_input(self, value):
        try:
            reservation = self._reserve("input")
            if reservation:
                size = _JsonSize()
                try:
                    payload = _copy(value, reservation, size=size)
                except Exception as exc:
                    if not isinstance(exc, _BudgetExceeded):
                        logger.debug(
                            "Model input snapshot copy failed span_id=%s error=%s",
                            self.span.span_id,
                            type(exc).__name__,
                        )
                    reservation.discard()
                    self.states["input"] = (
                        "oversize" if reservation.oversize else "dropped"
                    )
                else:
                    self._commit(
                        "input",
                        reservation,
                        payload,
                        "queued",
                        json_size=size.bytes,
                    )
            self.output = self._reserve("output")
        except Exception:
            self.output = None
            self.states["output"] = "dropped"

    def observe(self, value):
        if not self.output:
            return
        try:
            if self._logical_snapshot is None:
                self._logical_snapshot = _LogicalSnapshot(self.output)
            self._logical_snapshot.observe(value)
        except Exception:
            oversize = self.output.oversize
            self._logical_snapshot = None
            self.output.discard()
            self.output = None
            self.states["output"] = "oversize" if oversize else "dropped"

    def finish(self, complete):
        if self.finished:
            return self.state
        self.finished = True
        if self.output:
            snapshot = self._logical_snapshot
            payload = {
                "version": 1,
                "boundary": "model.call",
                "completeness": "complete" if complete else "partial",
                "result": None,
            }
            json_size = _json_size(payload)
            if snapshot is not None:
                payload["result"] = snapshot.result
                json_size += snapshot.json_size - _json_size(None)
            self._commit(
                "output",
                self.output,
                payload,
                "queued" if complete else "partial",
                json_size=json_size,
            )
            self.output = None
            self._logical_snapshot = None
        if self.states["output"] is None:
            self.states["output"] = "unknown"
        self.state = self.states["output"] or self.states["input"] or "unknown"
        return self.state


_CONTAINER_BYTES = 64
_LIST_ITEM_BYTES = 8
_FIELD_BYTES = 32
_TEXT_DELTA_FIELDS = {
    "content",
    "reasoning",
    "reasoning_content",
    "refusal",
    "arguments",
    "name",
}


def _field_size(key):
    return _FIELD_BYTES + getsizeof(key)


def _retained_size(value):
    """Estimate an owned subtree without encoding its strings."""
    if isinstance(value, dict):
        return _CONTAINER_BYTES + sum(
            _field_size(key) + _retained_size(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return _CONTAINER_BYTES + sum(
            _LIST_ITEM_BYTES + _retained_size(item) for item in value
        )
    return getsizeof(value)


class _StreamMerge:
    """Keep the merged result and each frame's temporary bytes on one reservation."""

    def __init__(self, reservation):
        self.reservation = reservation
        self.retained = 0
        self.result = None

    def _grow(self, size):
        if not self.reservation.grow(size):
            raise _BudgetExceeded

    def _set(self, target, key, value):
        # Values copied from the frame already have capacity. Charge new
        # entries now, then count the transferred subtree in the retained size.
        if key in target:
            self.retained -= _retained_size(target[key])
        else:
            field_size = _field_size(key)
            self._grow(field_size)
            self.retained += field_size
        target[key] = value
        self.retained += _retained_size(value)

    def _container(self, target, key, factory):
        if key not in target:
            self._grow(_CONTAINER_BYTES)
            self._set(target, key, factory())
        return target[key]

    def _indexed(self, items, index):
        for item in items:
            if item["index"] == index:
                return item
        container_size = _LIST_ITEM_BYTES + _CONTAINER_BYTES
        self._grow(container_size)
        self.retained += container_size
        item = {}
        self._set(item, "index", index)
        items.append(item)
        return item

    def _append_text(self, target, key, value):
        previous = target.get(key, "")
        if not isinstance(previous, str):
            raise TypeError("Expected a text delta")
        if not previous or not value:
            self._set(target, key, previous or value)
            return
        # The prefix, frame fragment and new string coexist during concat.
        # A non-ASCII fragment can widen every code point in the new string.
        width = 1 if previous.isascii() and value.isascii() else 4
        peak = width * (len(previous) + len(value)) + 80
        self._grow(peak)
        merged = previous + value
        self._set(target, key, merged)
        released = peak - getsizeof(merged) + getsizeof(previous)
        del previous
        self._grow(-released)

    def _merge_delta(self, target, delta):
        for key, value in delta.items():
            if value is None:
                continue
            if key == "tool_calls" and isinstance(value, list):
                calls = self._container(target, key, list)
                for item in value:
                    existing = self._indexed(calls, item.get("index", 0))
                    self._merge_delta(existing, item)
            elif isinstance(value, dict):
                self._merge_delta(self._container(target, key, dict), value)
            elif key in _TEXT_DELTA_FIELDS and isinstance(value, str):
                self._append_text(target, key, value)
            else:
                self._set(target, key, value)

    def _merge_frame(self, frame):
        if self.result is None:
            self._grow(_CONTAINER_BYTES)
            self.retained = _CONTAINER_BYTES
            self.result = {}
        choices = self._container(self.result, "choices", list)
        for choice in frame.get("choices") or ():
            current = self._indexed(choices, choice.get("index", 0))
            message = self._container(current, "message", dict)
            self._merge_delta(message, choice.get("delta") or {})
            if choice.get("finish_reason") is not None:
                self._set(current, "finish_reason", choice["finish_reason"])

    def observe(self, value):
        frame = _copy(value, self.reservation)
        if isinstance(frame, dict):
            self._merge_frame(frame)
        # No frame-only data survives this synchronous boundary.
        del frame
        if not self.reservation.replace_size(self.retained):
            raise _BudgetExceeded


class RequestCapture(ModelCapture):
    """Capture one actual OpenAI-compatible SDK request and response."""

    def __init__(self, span):
        super().__init__(span)
        self.response_complete = False
        self._stream = None
        self.streaming = bool(span._base["streaming"])

    def input_request(self, kwargs):
        self._capture_input(
            {
                "version": 1,
                "boundary": "model.request_attempt",
                "kwargs": kwargs,
            },
        )

    def observe(self, value):
        if not self.output:
            return
        try:
            if self.streaming:
                if self._stream is None:
                    self._stream = _StreamMerge(self.output)
                self._stream.observe(value)
                self.result = self._stream.result
                choices = self.result["choices"] if self.result else ()
                self.response_complete = bool(choices) and all(
                    item.get("finish_reason") is not None for item in choices
                )
            else:
                frame = _copy(value, self.output)
                if isinstance(frame, dict):
                    self.result = frame
                    self.response_complete = True
        except Exception:
            self._drop_output()

    def _drop_output(self):
        oversize = self.output.oversize
        self.output.discard()
        self.output = None
        self.result = None
        self._stream = None
        self.states["output"] = "oversize" if oversize else "dropped"

    def finish(self, complete):
        if self.finished:
            return self.state
        self.finished = True
        complete_result = complete or self.response_complete
        if self.output:
            payload = {
                "version": 1,
                "boundary": "model.request_attempt",
                "completeness": "complete" if complete_result else "partial",
                "result": self.result,
            }
            try:
                # JSON escapes and UTF-8 may exceed the in-memory text size.
                if self._stream and not self.output.replace_size(
                    max(self._stream.retained, _json_size(payload)),
                ):
                    raise _BudgetExceeded
            except Exception:
                self._drop_output()
            else:
                self._commit(
                    "output",
                    self.output,
                    payload,
                    "queued" if complete_result else "partial",
                )
                self.output = None
                self._stream = None
                self.result = None
        if self.states["output"] is None:
            self.states["output"] = "unknown"
        self.state = self.states["output"] or self.states["input"] or "unknown"
        return self.state
