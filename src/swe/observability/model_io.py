# -*- coding: utf-8 -*-
"""Bounded snapshots at the logical model boundary."""

from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel

from swe.content.store import (
    ContentScope,
    ModelDocument,
    _json_size,
    get_content_store,
)

from .model_media import media_descriptor


class _BudgetExceeded(Exception):
    pass


@dataclass
class _JsonSize:
    bytes: int = 0


def _copy(value, reservation, seen=None, *, size: _JsonSize | None = None):
    """Charge before retaining each value and optionally tally its JSON bytes."""
    descriptor = media_descriptor(value)
    if descriptor is not None:
        value = descriptor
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


def _copy_fields(fields, reservation, seen, *, public_only, size):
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
        result[key] = _copy(item, reservation, seen, size=size)
    if size is not None:
        size.bytes += 2 + max(0, len(result) - 1)
    return result


class ModelCapture:
    """有界捕获一次逻辑模型调用的输入与输出快照。

    ``states`` 分别记录输入与输出方向的写入结果，避免一侧丢弃被另一侧成功
    覆盖；``state`` 是用于列表展示的总体状态（优先反映输出方向）。
    """

    def __init__(self, span):
        self.span = span
        self.output = None
        self.result = None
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
        except Exception:
            pass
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
                except Exception:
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
            # AgentScope streams expose cumulative model responses.
            if self.result is not None:
                self.result = None
                self.output.replace_size(0)
            self.result = _copy(value, self.output)
        except Exception:
            oversize = self.output.oversize
            self.output.discard()
            self.output = None
            self.result = None
            self.states["output"] = "oversize" if oversize else "dropped"

    def finish(self, complete):
        if self.finished:
            return self.state
        self.finished = True
        if self.output:
            self._commit(
                "output",
                self.output,
                {
                    "version": 1,
                    "boundary": "model.call",
                    "completeness": "complete" if complete else "partial",
                    "result": self.result,
                },
                "queued" if complete else "partial",
            )
            self.output = None
        if self.states["output"] is None:
            self.states["output"] = "unknown"
        self.state = self.states["output"] or self.states["input"] or "unknown"
        return self.state


def _merge_delta(target, delta):
    """Merge OpenAI delta fields, retaining indexed tool calls in order."""
    for key, value in delta.items():
        if value is None:
            continue
        if key == "tool_calls" and isinstance(value, list):
            calls = target.setdefault(key, [])
            for item in value:
                index = item.get("index", 0)
                existing = next(
                    (call for call in calls if call.get("index") == index),
                    None,
                )
                if existing is None:
                    existing = {"index": index}
                    calls.append(existing)
                _merge_delta(existing, item)
        elif isinstance(value, dict):
            _merge_delta(target.setdefault(key, {}), value)
        elif key in {
            "content",
            "reasoning",
            "reasoning_content",
            "refusal",
            "arguments",
            "name",
        } and isinstance(value, str):
            target[key] = target.get(key, "") + value
        else:
            target[key] = value


class RequestCapture(ModelCapture):
    """Capture one actual OpenAI-compatible SDK request and response."""

    def __init__(self, span):
        super().__init__(span)
        self.response_complete = False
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
            frame = _copy(value, self.output)
            if not isinstance(frame, dict):
                return
            if not self.streaming:
                self.result = frame
                self.response_complete = True
                return
            if self.result is None:
                self.result = {"choices": []}
            choices = self.result["choices"]
            for choice in frame.get("choices") or []:
                index = choice.get("index", 0)
                current = next(
                    (item for item in choices if item["index"] == index),
                    None,
                )
                if current is None:
                    current = {"index": index, "message": {}}
                    choices.append(current)
                _merge_delta(current["message"], choice.get("delta") or {})
                if choice.get("finish_reason") is not None:
                    current["finish_reason"] = choice["finish_reason"]
            self.response_complete = bool(choices) and all(
                item.get("finish_reason") is not None for item in choices
            )
        except Exception:
            oversize = self.output.oversize
            self.output.discard()
            self.output = None
            self.result = None
            self.states["output"] = "oversize" if oversize else "dropped"

    def finish(self, complete):
        if self.finished:
            return self.state
        self.finished = True
        complete_result = complete or self.response_complete
        if self.output:
            self._commit(
                "output",
                self.output,
                {
                    "version": 1,
                    "boundary": "model.request_attempt",
                    "completeness": (
                        "complete" if complete_result else "partial"
                    ),
                    "result": self.result,
                },
                "queued" if complete_result else "partial",
            )
            self.output = None
        if self.states["output"] is None:
            self.states["output"] = "unknown"
        self.state = self.states["output"] or self.states["input"] or "unknown"
        return self.state
