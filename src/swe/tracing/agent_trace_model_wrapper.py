# -*- coding: utf-8 -*-
"""Observe actual model inputs without changing model or stream results."""

from __future__ import annotations

import logging
from typing import Any

from ..utils.close_aware_stream import CloseAwareStream
from .agent_trace_capture import (
    current_capture,
    record_chat_input,
    write_payload,
)
from .chat_projection import latest_message_window, project_chat_input

logger = logging.getLogger(__name__)


class AgentTraceModelWrapper:
    def __init__(self, model: Any):
        self._model = model

    def __getattr__(self, name: str) -> Any:
        return getattr(self._model, name)

    @property
    def stream(self):
        return self._model.stream

    @stream.setter
    def stream(self, value):
        self._model.stream = value

    async def __call__(self, messages, *args, **kwargs):
        capture = current_capture()
        if capture is None:
            return await self._model(messages, *args, **kwargs)
        try:
            tools = kwargs.get("tools", args[0] if args else None)
            choice = kwargs.get(
                "tool_choice",
                args[1] if len(args) > 1 else None,
            )
            latest_messages = latest_message_window(messages)
            if latest_messages is not None:
                payload = project_chat_input(latest_messages, tools, choice)
                record_chat_input(payload)
                write_payload(
                    capture.span,
                    "cmb.input.arguments",
                    payload,
                )
        except Exception:
            logger.warning("Agent chat input projection failed", exc_info=True)
        result = await self._model(messages, *args, **kwargs)
        if hasattr(result, "__aiter__"):
            stream = self._observe_stream(result, capture)
            close = getattr(result, "aclose", None)
            return (
                CloseAwareStream(stream, close) if callable(close) else stream
            )
        self._snapshot(capture, result)
        return result

    @staticmethod
    def _snapshot(capture, response):
        if current_capture() is not capture:
            return
        try:
            capture.snapshot(response)
        except Exception:
            logger.warning(
                "Agent chat output projection failed",
                exc_info=True,
            )

    async def _observe_stream(self, stream, capture):
        try:
            async for chunk in stream:
                self._snapshot(capture, chunk)
                yield chunk
        finally:
            close = getattr(stream, "aclose", None)
            if callable(close):
                await close()
