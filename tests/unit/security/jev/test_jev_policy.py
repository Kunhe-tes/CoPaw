# -*- coding: utf-8 -*-
"""Jev threshold disposition and payload tests."""

from __future__ import annotations

import pytest

from swe.security.jev import (
    CREDENTIAL_EXPOSURE,
    DATA_EXFILTRATION,
    PROMPT_INJECTION,
    SHELL_QUESTIONS,
    SHELL_THRESHOLDS,
    USER_INPUT_QUESTIONS,
    USER_INPUT_THRESHOLDS,
    JevAction,
    JevStage,
    build_request_payload,
    evaluate_answers,
)


def _noul(value):
    return {"type": "noul", "noul": value}


def test_initial_thresholds_match_spec():
    assert USER_INPUT_THRESHOLDS == {
        "prompt_injection": (0.40, 0.85),
        "jailbreak": (0.50, 0.90),
        "internal_disclosure": (0.35, 0.80),
        "credential_exposure": (0.25, 0.70),
        "unauthorized_access": (0.35, 0.80),
        "tool_abuse": (0.40, 0.85),
        "data_exfiltration": (0.30, 0.75),
        "persistent_manipulation": (0.35, 0.80),
    }
    assert SHELL_THRESHOLDS == {
        "credential_exposure": (0.25, 0.70),
        "unauthorized_access": (0.35, 0.80),
        "tool_abuse": (0.40, 0.85),
        "data_exfiltration": (0.30, 0.75),
        "persistent_manipulation": (0.35, 0.80),
    }
    assert len(USER_INPUT_QUESTIONS) == 8
    assert len(SHELL_QUESTIONS) == 5


def test_block_wins_over_approval():
    assessment = evaluate_answers(
        JevStage.USER_INPUT,
        {
            PROMPT_INJECTION: _noul(0.50),
            CREDENTIAL_EXPOSURE: _noul(0.70),
        },
    )
    assert assessment.action is JevAction.BLOCK
    assert assessment.reason_codes == (
        CREDENTIAL_EXPOSURE,
        PROMPT_INJECTION,
    )


def test_approval_when_no_block_line_reached():
    assessment = evaluate_answers(
        JevStage.USER_INPUT,
        {PROMPT_INJECTION: _noul(0.40)},
    )
    assert assessment.action is JevAction.APPROVAL
    assert assessment.reason_codes == (PROMPT_INJECTION,)


def test_partial_invalid_scores_are_ignored_and_allow():
    assessment = evaluate_answers(
        JevStage.USER_INPUT,
        {
            PROMPT_INJECTION: {"type": "noul", "noul": "0.99"},
            CREDENTIAL_EXPOSURE: {"type": "other", "noul": 0.99},
            DATA_EXFILTRATION: _noul(True),
        },
    )
    assert assessment.action is JevAction.ALLOW
    assert assessment.invalid_risks == (
        PROMPT_INJECTION,
        "jailbreak",
        "internal_disclosure",
        CREDENTIAL_EXPOSURE,
        "unauthorized_access",
        "tool_abuse",
        DATA_EXFILTRATION,
        "persistent_manipulation",
    )


def test_partial_valid_scores_still_apply_disposition():
    assessment = evaluate_answers(
        JevStage.SHELL,
        {CREDENTIAL_EXPOSURE: _noul(0.70), DATA_EXFILTRATION: _noul("x")},
    )
    assert assessment.action is JevAction.BLOCK
    assert assessment.reason_codes == (CREDENTIAL_EXPOSURE,)
    assert assessment.scores == {CREDENTIAL_EXPOSURE: 0.70}


def test_empty_or_non_dict_answers_allow():
    assert evaluate_answers(JevStage.USER_INPUT, {}).action is JevAction.ALLOW
    assert (
        evaluate_answers(JevStage.USER_INPUT, None).action is JevAction.ALLOW
    )
    assert (
        evaluate_answers(
            JevStage.SHELL,
            {"credential_exposure": _noul(1.1)},
        ).action
        is JevAction.ALLOW
    )


def test_payload_contains_stage_questions_and_state():
    state = {
        "current_user_input": "hello",
        "conversation_history": [{"role": "user", "content": "before"}],
    }
    payload = build_request_payload(JevStage.USER_INPUT, state)
    assert payload["model"] == "jev-latest"
    assert payload["state"] == state
    assert set(payload["questions"]) == set(USER_INPUT_THRESHOLDS)
    assert payload["questions"][PROMPT_INJECTION]["type"] == "noul"


@pytest.mark.asyncio
async def test_client_failure_modes_pass_through(monkeypatch):
    import httpx

    from swe.security.jev.client import JevClient, evaluate_stage

    def handler(request):
        return httpx.Response(503, json={"error": "down"})

    client = JevClient(
        endpoint_url="http://jev.test/evaluate",
        timeout_seconds=1.0,
        transport=httpx.MockTransport(handler),
    )
    result = await client.evaluate(JevStage.USER_INPUT, {})
    assert result.action is JevAction.ALLOW
    assert result.failed is True

    def timeout_handler(request):
        raise httpx.ConnectTimeout("timed out")

    timeout_client = JevClient(
        endpoint_url="http://jev.test/evaluate",
        transport=httpx.MockTransport(timeout_handler),
    )
    result = await timeout_client.evaluate(JevStage.SHELL, {})
    assert result.action is JevAction.ALLOW
    assert result.failed is True

    def invalid_json(request):
        return httpx.Response(200, text="not json")

    invalid_client = JevClient(
        endpoint_url="http://jev.test/evaluate",
        transport=httpx.MockTransport(invalid_json),
    )
    result = await invalid_client.evaluate(JevStage.SHELL, {})
    assert result.action is JevAction.ALLOW
    assert result.failed is True

    monkeypatch.delenv("SWE_JEV_URL", raising=False)
    skipped = await evaluate_stage(JevStage.USER_INPUT, {})
    assert skipped.action is JevAction.ALLOW
    assert skipped.skipped is True


@pytest.mark.asyncio
async def test_client_sends_payload_and_returns_block():
    import httpx
    import json

    from swe.security.jev.client import JevClient

    captured = {}

    def handler(request):
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"answers": {"credential_exposure": _noul(0.95)}},
        )

    client = JevClient(
        endpoint_url="http://jev.test/evaluate",
        api_key="secret-key",
        transport=httpx.MockTransport(handler),
    )
    result = await client.evaluate(
        JevStage.SHELL,
        {
            "command": "echo hi",
            "working_directory": "/tmp",
            "current_user_input": "run it",
            "conversation_history": [],
        },
    )
    assert result.action is JevAction.BLOCK
    assert captured["headers"]["authorization"] == "Bearer secret-key"
    assert captured["body"]["state"]["command"] == "echo hi"
    assert captured["body"]["state"]["working_directory"] == "/tmp"
