# -*- coding: utf-8 -*-
"""HTTP client for the configured Jev endpoint."""

from __future__ import annotations

import logging
import os
from typing import Any, Callable

import httpx

from .models import JevAssessment, JevStage, allow_assessment
from .policy import build_request_payload, evaluate_answers

logger = logging.getLogger(__name__)

DEFAULT_JEV_TIMEOUT_SECONDS = 5.0
_ENV_JEV_URL = "SWE_JEV_URL"
_ENV_JEV_API_KEY = "SWE_JEV_API_KEY"
_ENV_JEV_TIMEOUT_SECONDS = "SWE_JEV_TIMEOUT_SECONDS"


def get_jev_endpoint_url() -> str:
    """Return the deployer-configured Jev endpoint URL, if any."""
    return os.environ.get(_ENV_JEV_URL, "").strip()


def get_jev_api_key() -> str:
    """Return the optional Jev bearer token configured for the deployment."""
    return os.environ.get(_ENV_JEV_API_KEY, "").strip()


def get_jev_timeout_seconds() -> float:
    """Return the configured Jev request timeout in seconds."""
    raw = os.environ.get(_ENV_JEV_TIMEOUT_SECONDS, "").strip()
    if not raw:
        return DEFAULT_JEV_TIMEOUT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_JEV_TIMEOUT_SECONDS
    if value <= 0:
        return DEFAULT_JEV_TIMEOUT_SECONDS
    return value


def is_jev_configured() -> bool:
    """Return whether a Jev endpoint has been configured."""
    return bool(get_jev_endpoint_url())


class JevClient:
    """Evaluate one Jev stage against the configured endpoint."""

    def __init__(
        self,
        *,
        endpoint_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.endpoint_url = (
            get_jev_endpoint_url()
            if endpoint_url is None
            else endpoint_url.strip()
        )
        self.api_key = (
            get_jev_api_key() if api_key is None else api_key.strip()
        )
        self.timeout_seconds = (
            get_jev_timeout_seconds()
            if timeout_seconds is None
            else float(timeout_seconds)
        )
        self._transport = transport
        self._client_factory = client_factory

    @classmethod
    def from_env(cls) -> "JevClient":
        return cls()

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def evaluate(
        self,
        stage: JevStage,
        state: dict[str, Any],
    ) -> JevAssessment:
        """Call Jev and convert any failure into a pass-through decision."""
        if not self.endpoint_url:
            return allow_assessment(stage, skipped=True)
        payload = build_request_payload(stage, state)
        try:
            if self._client_factory is not None:
                client = self._client_factory(
                    timeout=self.timeout_seconds,
                    transport=self._transport,
                )
            else:
                client = httpx.AsyncClient(
                    timeout=self.timeout_seconds,
                    transport=self._transport,
                )
            async with client:
                response = await client.post(
                    self.endpoint_url,
                    json=payload,
                    headers=self._headers(),
                )
            if response.status_code < 200 or response.status_code >= 300:
                logger.warning(
                    "Jev check skipped after HTTP %s (stage=%s)",
                    response.status_code,
                    stage.value,
                )
                return allow_assessment(stage, failed=True)
            data = response.json()
        except Exception:
            logger.warning(
                "Jev check skipped after request failure (stage=%s)",
                stage.value,
            )
            return allow_assessment(stage, failed=True)

        if not isinstance(data, dict):
            return allow_assessment(stage, failed=True)
        answers = data.get("answers")
        if not isinstance(answers, dict):
            return allow_assessment(stage, failed=True)
        assessment = evaluate_answers(stage, answers)
        logger.info(
            "Jev decision: stage=%s action=%s reasons=%s",
            stage.value,
            assessment.action.value,
            ",".join(assessment.reason_codes) or "-",
        )
        return assessment


async def evaluate_stage(
    stage: JevStage,
    state: dict[str, Any],
    *,
    client: JevClient | None = None,
) -> JevAssessment:
    """Convenience wrapper using the environment-configured client."""
    return await (client or JevClient.from_env()).evaluate(stage, state)
