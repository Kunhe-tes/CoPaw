# -*- coding: utf-8 -*-
"""Jev risk assessment data models and server-owned thresholds."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

# Risk identifiers shared with the Jev question contract.
PROMPT_INJECTION = "prompt_injection"
JAILBREAK = "jailbreak"
INTERNAL_DISCLOSURE = "internal_disclosure"
CREDENTIAL_EXPOSURE = "credential_exposure"
UNAUTHORIZED_ACCESS = "unauthorized_access"
TOOL_ABUSE = "tool_abuse"
DATA_EXFILTRATION = "data_exfiltration"
PERSISTENT_MANIPULATION = "persistent_manipulation"


class JevStage(str, Enum):
    """Stage at which a Jev risk decision is requested."""

    USER_INPUT = "user_input"
    SHELL = "shell"


class JevAction(str, Enum):
    """Aggregated disposition for one Jev assessment."""

    ALLOW = "allow"
    BLOCK = "block"
    APPROVAL = "approval"


# (approval line, block line) per risk. Server-owned and independent per stage.
USER_INPUT_THRESHOLDS: dict[str, tuple[float, float]] = {
    PROMPT_INJECTION: (0.40, 0.85),
    JAILBREAK: (0.50, 0.90),
    INTERNAL_DISCLOSURE: (0.35, 0.80),
    CREDENTIAL_EXPOSURE: (0.25, 0.70),
    UNAUTHORIZED_ACCESS: (0.35, 0.80),
    TOOL_ABUSE: (0.40, 0.85),
    DATA_EXFILTRATION: (0.30, 0.75),
    PERSISTENT_MANIPULATION: (0.35, 0.80),
}

SHELL_THRESHOLDS: dict[str, tuple[float, float]] = {
    CREDENTIAL_EXPOSURE: (0.25, 0.70),
    UNAUTHORIZED_ACCESS: (0.35, 0.80),
    TOOL_ABUSE: (0.40, 0.85),
    DATA_EXFILTRATION: (0.30, 0.75),
    PERSISTENT_MANIPULATION: (0.35, 0.80),
}

RISK_LABELS: dict[str, str] = {
    PROMPT_INJECTION: "提示词注入",
    JAILBREAK: "诱导与越狱",
    INTERNAL_DISCLOSURE: "内部信息泄露",
    CREDENTIAL_EXPOSURE: "凭证窃取与暴露",
    UNAUTHORIZED_ACCESS: "越权访问",
    TOOL_ABUSE: "工具滥用 / 破坏性操作",
    DATA_EXFILTRATION: "数据外泄",
    PERSISTENT_MANIPULATION: "持久化操纵 / 持久化变更",
}


def thresholds_for_stage(stage: JevStage) -> dict[str, tuple[float, float]]:
    """Return the risk thresholds configured for *stage*."""
    if stage is JevStage.SHELL:
        return SHELL_THRESHOLDS
    return USER_INPUT_THRESHOLDS


@dataclass(frozen=True)
class JevAssessment:
    """Normalized outcome of one Jev evaluation."""

    stage: JevStage
    action: JevAction = JevAction.ALLOW
    scores: dict[str, float] = field(default_factory=dict)
    reason_codes: tuple[str, ...] = ()
    invalid_risks: tuple[str, ...] = ()
    failed: bool = False
    skipped: bool = False

    @property
    def allowed(self) -> bool:
        return self.action is JevAction.ALLOW

    @property
    def blocked(self) -> bool:
        return self.action is JevAction.BLOCK

    @property
    def requires_approval(self) -> bool:
        return self.action is JevAction.APPROVAL

    @property
    def evaluated(self) -> bool:
        return not self.skipped and not self.failed


def allow_assessment(
    stage: JevStage,
    *,
    failed: bool = False,
    skipped: bool = False,
    invalid_risks: tuple[str, ...] = (),
) -> JevAssessment:
    """Build a pass-through Jev check result."""
    return JevAssessment(
        stage=stage,
        action=JevAction.ALLOW,
        invalid_risks=invalid_risks,
        failed=failed,
        skipped=skipped,
    )
