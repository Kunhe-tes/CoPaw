# -*- coding: utf-8 -*-
"""Shared access checks for internal Cron operations."""

from pathlib import Path

from fastapi import Request


def working_root() -> Path:
    from ...config import utils

    return Path(utils.WORKING_DIR)


def verify_internal_access(request: Request) -> None:
    """Reuse internal-token checks; retain the global login middleware."""
    from ..routers.internal import _verify_internal_token

    # When login and internal authentication coexist, JWT and internal token
    # are separate credentials. Never let Authorization mask X-Internal-Token.
    _verify_internal_token(
        request.headers.get("X-Internal-Token")
        or request.headers.get("Authorization"),
    )
