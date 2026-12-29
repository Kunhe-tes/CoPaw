# -*- coding: utf-8 -*-
from __future__ import annotations

from swe.agents.hook_runtime.redaction import redact_hook_payload
from swe.agents.hook_runtime.executor import _log_context_payload
from swe.agents.hook_runtime.models import (
    CommandHookHandlerConfig,
    HookContext,
)


def test_redacts_hook_secrets_headers_and_sensitive_fields() -> None:
    payload = {
        "headers": {"Authorization": "Bearer token"},
        "tool_input": {
            "api_key": "secret-key",
            "safe": "value",
        },
        "nested": [{"password": "pw"}],
    }
    assert redact_hook_payload(payload) == {
        "headers": "[REDACTED]",
        "tool_input": {
            "api_key": "[REDACTED]",
            "safe": "value",
        },
        "nested": [{"password": "[REDACTED]"}],
    }


def test_rewrite_debug_payload_omits_original_result() -> None:
    handler = CommandHookHandlerConfig(
        id="rewrite",
        argv=["rewrite"],
        outputTransform=True,
    )
    context = HookContext(
        session_id="session",
        transcript_path="",
        cwd=".",
        hook_event_name="PostToolUse",
        tenant_id="tenant",
        effective_tenant_id="tenant",
        user_id="user",
        agent_id="agent",
        channel="console",
        tool_response={"order": "private source value"},
    )
    assert "tool_response" not in _log_context_payload(handler, context)
    assert context.to_handler_payload()["tool_response"] == {
        "order": "private source value",
    }
