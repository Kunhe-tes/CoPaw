# -*- coding: utf-8 -*-
"""Optional AgentTraceSDK boundary for local development."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping as MappingABC
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Iterator, Mapping, TypeVar

logger = logging.getLogger(__name__)
_ALLOW_MISSING_TRACE_SDK_ENV = "SWE_ALLOW_MISSING_TRACE_SDK"
_TRACE_SDK_AVAILABLE = False
_F = TypeVar("_F", bound=Callable[..., Any])


def _missing_trace_sdk_is_allowed() -> bool:
    return os.environ.get(_ALLOW_MISSING_TRACE_SDK_ENV, "").lower() == "true"


try:
    from trace_sdk import (
        OperationName,
        SpanKind,
        TraceFields,
        execute_tool_traced,
        extract_trace_context,
        global_tracer,
        get_current_span,
        use_trace_context,
    )
    from trace_sdk.global_tracer import shutdown_global_tracer

    _TRACE_SDK_AVAILABLE = True
except ModuleNotFoundError as exc:
    if exc.name != "trace_sdk" or not _missing_trace_sdk_is_allowed():
        raise

    class SpanKind(str, Enum):  # type: ignore[no-redef]
        """Span kinds used by the no-op development tracer."""

        SERVER = "SERVER"
        INTERNAL = "INTERNAL"
        CLIENT = "CLIENT"

    @dataclass(frozen=True)
    class TraceFields:  # type: ignore[no-redef]
        """Trace field contract retained for development imports."""

        task_id: str
        user_id: str
        session_id: str
        agent_id: str
        agent_version: str
        source_id: str

    class OperationName:  # type: ignore[no-redef]
        INVOKE_AGENT = "invoke_agent"
        CHAT = "chat"

    def get_current_span() -> None:
        return None

    class _NoopSpan:
        is_recording = False

        async def __aenter__(self) -> "_NoopSpan":
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        def set_attribute(self, _key: str, _value: Any) -> None:
            return None

    class _NoopGlobalTracer:
        def start_as_current_span(
            self,
            *_args: Any,
            **_kwargs: Any,
        ) -> _NoopSpan:
            return _NoopSpan()

    global_tracer = _NoopGlobalTracer()

    def _noop_decorator(**_config: Any) -> Callable[[_F], _F]:
        def decorate(function: _F) -> _F:
            return function

        return decorate

    execute_tool_traced = _noop_decorator

    def extract_trace_context(*_args: Any, **_kwargs: Any) -> None:
        """Ignore remote context when the optional SDK is unavailable."""
        return None

    @contextmanager
    def use_trace_context(*_args: Any, **_kwargs: Any) -> Iterator[None]:
        """Provide a no-op context manager for the development fallback."""
        yield

    def shutdown_global_tracer() -> None:
        return None


@contextmanager
def use_b3_trace_context(
    headers: Mapping[str, str] | None,
    trace_fields: TraceFields | None,
) -> Iterator[None]:
    """Bind a complete remote B3 parent context for the enclosed SDK span."""
    if not headers or trace_fields is None:
        yield
        return
    extracted = extract_trace_context(
        headers,
        trace_fields_resolver=lambda _headers: trace_fields,
    )
    if extracted is None:
        yield
        return
    with use_trace_context(extracted.span_context, extracted.trace_fields):
        yield


_capture_disabled: ContextVar[bool] = ContextVar(
    "sdk_capture_disabled",
    default=False,
)


@contextmanager
def sdk_capture_policy(enabled: bool):
    """Suppress every nested SDK entry for requests outside the supported scope."""
    token = _capture_disabled.set(not enabled)
    try:
        yield
    finally:
        _capture_disabled.reset(token)


def _scoped_decorator(decorator):
    def configure(**config):
        def decorate(function):
            traced_function = decorator(**config)(function)

            @wraps(traced_function)
            async def call(*args, **kwargs):
                if _capture_disabled.get():
                    return await function(*args, **kwargs)
                return await traced_function(*args, **kwargs)

            return call

        return decorate

    return configure


_CHAT_OPERATION_NAME = "chat"
_RESERVED_ATTRIBUTE_KEYS = frozenset(
    {
        "gen_ai.operation.name",
        "cmb.log.record.uid",
        "cmb.audit.schema.version",
        "cmb.task.id",
        "cmb.user.id",
        "cmb.session.id",
        "cmb.agent.id",
        "cmb.agent.version",
        "cmb.source.id",
    },
)


def _normalize_semantic_name(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        logger.warning(
            "Chat trace %s must be a non-empty string or None; using default",
            label,
        )
        return None
    return value.strip()


def _resolve_semantic_name(
    name: str,
    config: dict[str, Any],
    args: Any,
    kwargs: Any,
) -> str | None:
    static_value = config.get(name)
    if static_value is not None:
        return _normalize_semantic_name(static_value, name)
    factory = config.get(f"{name}_factory")
    if factory is None:
        return None
    try:
        value = factory(*args, **kwargs)
    except Exception:
        logger.warning("Chat trace factory failed: %s", name, exc_info=True)
        return None
    return _normalize_semantic_name(value, f"{name}_factory")


def _validate_chat_config(config: dict[str, Any]) -> None:
    for static_name in ("request_model", "provider_name"):
        factory_name = f"{static_name}_factory"
        if (
            config.get(static_name) is not None
            and config.get(factory_name) is not None
        ):
            raise ValueError(
                f"chat_traced: {static_name} and {factory_name} "
                "cannot both be provided",
            )


def _normalize_ignored_fields(value: Any) -> frozenset[str]:
    if not value:
        return frozenset()
    if isinstance(value, (str, bytes)):
        logger.warning(
            "Chat trace ignore_input_argument_fields must be a list; ignoring",
        )
        return frozenset()
    try:
        return frozenset(item for item in value if isinstance(item, str))
    except TypeError:
        logger.warning(
            "Chat trace ignore_input_argument_fields must be iterable; ignoring",
        )
        return frozenset()


def _resolve_attributes(
    config: dict[str, Any],
    args: Any,
    kwargs: Any,
) -> dict[str, Any]:
    attributes: dict[str, Any] = {}
    static_attributes = config.get("attributes")
    if static_attributes is not None:
        if isinstance(static_attributes, MappingABC):
            attributes.update(static_attributes)
        else:
            logger.warning("Chat trace attributes must be a mapping")
    factory = config.get("attributes_factory")
    if factory is not None:
        try:
            dynamic_attributes = factory(*args, **kwargs)
        except Exception:
            logger.warning(
                "Chat trace attributes factory failed",
                exc_info=True,
            )
        else:
            if dynamic_attributes is None:
                pass
            elif isinstance(dynamic_attributes, MappingABC):
                attributes.update(dynamic_attributes)
            else:
                logger.warning(
                    "Chat trace attributes factory must return a mapping",
                )
    return attributes


def _apply_attributes(span: Any, attributes: MappingABC) -> None:
    for key, value in attributes.items():
        if not isinstance(key, str) or not key:
            logger.warning(
                "Chat trace attribute key must be a non-empty string",
            )
            continue
        if key in _RESERVED_ATTRIBUTE_KEYS:
            if key == "gen_ai.operation.name":
                operation_name = getattr(value, "value", value)
                if operation_name != _CHAT_OPERATION_NAME:
                    logger.warning(
                        "Chat trace attribute gen_ai.operation.name conflicts"
                        " with chat; ignoring %r",
                        value,
                    )
            continue
        _set_span_attribute(span, key, value)


def _filter_input_payload(
    payload: Any,
    ignored_fields: frozenset[str],
) -> Any:
    if not ignored_fields or not isinstance(payload, MappingABC):
        return payload
    return {
        key: value
        for key, value in payload.items()
        if key not in ignored_fields
    }


def _record_chat_input(
    span: Any,
    config: dict[str, Any],
    args: Any,
    kwargs: Any,
    ignored_fields: frozenset[str],
    current_payload: Callable[[], Any],
    write_payload: Callable[[Any, str, Any], None],
) -> None:
    try:
        payload = current_payload()
        if payload is None:
            input_factory = config.get("input_arguments_factory")
            if input_factory is None:
                return
            try:
                payload = input_factory(*args, **kwargs)
            except Exception:
                logger.warning(
                    "Chat input arguments factory failed",
                    exc_info=True,
                )
                return
        if payload is None:
            return
        write_payload(
            span,
            "cmb.input.arguments",
            _filter_input_payload(payload, ignored_fields),
        )
    except Exception:
        logger.warning("Chat input arguments capture failed", exc_info=True)


def _set_span_attribute(span: Any, key: str, value: Any) -> None:
    try:
        span.set_attribute(key, value)
    except Exception:
        logger.warning("Chat trace attribute failed: %s", key, exc_info=True)


def chat_traced(**config: Any) -> Callable[[_F], _F]:
    """Wrap chat reasoning with a manually managed SDK chat Span.

    The SDK semantic decorator owns ``cmb.input.arguments`` based on the
    decorated method arguments. Chat input is only known at the model boundary
    inside the method, so this wrapper manages the Span directly and records
    the projected model input/output without the decorator overwriting it.
    """
    _validate_chat_config(config)

    def decorate(function: _F) -> _F:
        ignored_fields = _normalize_ignored_fields(
            config.get("ignore_input_argument_fields"),
        )

        @wraps(function)
        async def call(*args: Any, **kwargs: Any):
            if _capture_disabled.get() or not _TRACE_SDK_AVAILABLE:
                return await function(*args, **kwargs)

            model = _resolve_semantic_name(
                "request_model",
                config,
                args,
                kwargs,
            )
            span_name = f"chat {model}" if model else "chat"
            async with global_tracer.start_as_current_span(
                span_name,
                kind=SpanKind.CLIENT,
                operation_name=OperationName.CHAT,
            ) as span:
                if not getattr(span, "is_recording", False):
                    return await function(*args, **kwargs)
                from .agent_trace_capture import (
                    chat_input_capture_holder,
                    current_chat_input_payload,
                    write_payload,
                )

                attributes = _resolve_attributes(config, args, kwargs)
                _apply_attributes(span, attributes)
                provider = _resolve_semantic_name(
                    "provider_name",
                    config,
                    args,
                    kwargs,
                )
                if provider:
                    _set_span_attribute(
                        span,
                        "gen_ai.provider.name",
                        provider,
                    )
                if model:
                    _set_span_attribute(
                        span,
                        "gen_ai.request.model",
                        model,
                    )
                with chat_input_capture_holder():
                    try:
                        result = await function(*args, **kwargs)
                    finally:
                        _record_chat_input(
                            span,
                            config,
                            args,
                            kwargs,
                            ignored_fields,
                            current_chat_input_payload,
                            write_payload,
                        )
                    output_factory = config.get("output_arguments_factory")
                    if output_factory is not None:
                        try:
                            output_payload = output_factory(result)
                        except Exception:
                            logger.warning(
                                "Chat output arguments factory failed",
                                exc_info=True,
                            )
                        else:
                            write_payload(
                                span,
                                "cmb.output.arguments",
                                output_payload,
                            )
                    return result

        call._trace_sdk_config = config  # type: ignore[attr-defined]
        return call  # type: ignore[return-value]

    return decorate


execute_tool_traced = _scoped_decorator(execute_tool_traced)


class _SkippedSpan:
    is_recording = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    def set_attribute(self, *_args):
        return None


def start_child_span(name: str, operation_name: str):
    if _capture_disabled.get():
        return _SkippedSpan()
    return global_tracer.start_as_current_span(
        name,
        operation_name=operation_name,
    )
