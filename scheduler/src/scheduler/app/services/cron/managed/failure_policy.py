# -*- coding: utf-8 -*-
"""Model-failure policy shared by managed batch retries and worker feedback."""

import json

from .dispatch_events import (
    ACCEPTED_DISPATCH_RETRY_EXHAUSTED,
    MISSING_WORKFLOW_AUTH_ERRORS,
    TERMINAL_AUTH_ERRORS,
    TOKEN_FETCH_RATE_LIMIT,
    WORKER_CLEARED,
    was_worker_cleared,
)

MODEL_ERROR_TYPE = "Prompt"
NON_AUTH_MAIN_ERROR_EXCLUSIONS = (
    "技能任务结果不可用",
    ACCEPTED_DISPATCH_RETRY_EXHAUSTED,
)
MAIN_ERROR_EXCLUSIONS = (
    *TERMINAL_AUTH_ERRORS,
    *NON_AUTH_MAIN_ERROR_EXCLUSIONS,
)


def is_terminal_auth_error(messages, category=None):
    texts = [str(message or "").casefold() for message in messages]
    return (
        any(text in MISSING_WORKFLOW_AUTH_ERRORS for text in texts)
        or any(
            error in text for text in texts for error in TERMINAL_AUTH_ERRORS
        )
        or (
            category == "auth_expired"
            and not any(TOKEN_FETCH_RATE_LIMIT in text for text in texts)
        )
    )


def _result_metadata(run):
    try:
        value = json.loads(run.get("result_json") or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _history_matches(run, history):
    if not isinstance(history, dict):
        return False
    try:
        metadata = json.loads(history.get("meta") or "{}")
    except (TypeError, ValueError):
        return False
    return (
        isinstance(metadata, dict)
        and history.get("job_id") == run.get("job_id")
        and history.get("tenant_id") == run.get("tenant_id")
        and metadata.get("management_owner") == "scheduler"
        and metadata.get("managed_execution_id") == run.get("execution_id")
        and metadata.get("source_id") == run.get("source_id")
        and metadata.get("agent_id") == run.get("agent_id")
    )


def is_model_failure(run, history=None):
    """A correlated Prompt subtask failure or an existing retryable main error."""
    if was_worker_cleared(run):
        return False
    child_failed_with_model = (
        _history_matches(run, history)
        and history.get("status") == "success"
        and history.get("async_status") == "error"
        and MODEL_ERROR_TYPE in (history.get("error_type") or "")
    )
    if child_failed_with_model:
        return True

    if run.get("status") != "error":
        return False
    metadata = _result_metadata(run)
    details = [
        (
            history.get("error_message", "")
            if _history_matches(run, history)
            else ""
        ),
        metadata.get("error_detail", ""),
        run.get("error_code", ""),
        run.get("settled_error_code", ""),
    ]
    combined = " ".join(str(value or "") for value in details).casefold()
    return not is_terminal_auth_error(
        details,
        metadata.get("failure_type"),
    ) and (
        not any(error in combined for error in NON_AUTH_MAIN_ERROR_EXCLUSIONS)
    )


def _main_error_fields(run_alias, history_alias):
    result_json = (
        f"(CASE WHEN JSON_VALID({run_alias}.result_json) "
        f"THEN {run_alias}.result_json ELSE '{{}}' END)"
    )
    return (
        f"{history_alias}.error_message",
        f"JSON_UNQUOTE(JSON_EXTRACT({result_json},'$.error_detail'))",
        f"{run_alias}.error_code",
        f"{run_alias}.settled_error_code",
    )


def worker_missing_workflow_auth_sql(run_alias="r", history_alias="h"):
    """Missing credentials prevent the workflow from calling the remote service."""
    missing_credentials = ",".join(
        f"'{error}'" for error in MISSING_WORKFLOW_AUTH_ERRORS
    )
    return " OR ".join(
        f"LOWER(COALESCE({field},'')) COLLATE utf8mb4_bin "
        f"IN ({missing_credentials})"
        for field in _main_error_fields(run_alias, history_alias)
    )


def _sql_capacity_exclusions(run_alias, history_alias):
    # 获取 Token 限流仍可重试，只从调容失败样本中排除。
    exclusions = (*MAIN_ERROR_EXCLUSIONS, TOKEN_FETCH_RATE_LIMIT)
    return " OR ".join(
        f"INSTR(LOWER(COALESCE({field},'')), '{error}') > 0"
        for field in _main_error_fields(run_alias, history_alias)
        for error in exclusions
    )


def worker_model_failure_sql(run_alias="r", history_alias="h"):
    """Identify settled execution errors that count against worker capacity."""
    result_json = (
        f"(CASE WHEN JSON_VALID({run_alias}.result_json) "
        f"THEN {run_alias}.result_json ELSE '{{}}' END)"
    )
    error_type = f"COALESCE(JSON_UNQUOTE(JSON_EXTRACT({result_json},'$.failure_type')),'')"
    main_error = (
        f"({run_alias}.status='error' "
        f"AND {error_type} COLLATE utf8mb4_bin <> 'auth_expired' "
        f"AND NOT ({_sql_capacity_exclusions(run_alias, history_alias)}))"
    )
    child_error = (
        f"({history_alias}.status='success' "
        f"AND {history_alias}.async_status='error' "
        f"AND INSTR(COALESCE({history_alias}.error_type,'') COLLATE utf8mb4_bin,'Prompt')>0)"
    )
    cleared = " OR ".join(
        f"COALESCE({run_alias}.{name},'')='{WORKER_CLEARED}'"
        for name in ("error_code", "settled_error_code")
    )
    return f"COALESCE((NOT ({cleared}) AND ({main_error} OR {child_error})),0)"


def worker_history_join_sql(run_alias="r", history_alias="h"):
    """Join only the SWE history row belonging to the same managed execution."""
    metadata = (
        f"(CASE WHEN JSON_VALID({history_alias}.meta) "
        f"THEN {history_alias}.meta ELSE '{{}}' END)"
    )
    return (
        f"{history_alias}.id={run_alias}.history_execution_id "
        f"AND {history_alias}.job_id={run_alias}.job_id "
        f"AND {history_alias}.tenant_id={run_alias}.tenant_id "
        f"AND JSON_UNQUOTE(JSON_EXTRACT({metadata},'$.management_owner'))='scheduler' "
        f"AND JSON_UNQUOTE(JSON_EXTRACT({metadata},'$.managed_execution_id'))={run_alias}.execution_id "
        f"AND JSON_UNQUOTE(JSON_EXTRACT({metadata},'$.source_id'))={run_alias}.source_id "
        f"AND JSON_UNQUOTE(JSON_EXTRACT({metadata},'$.agent_id'))={run_alias}.agent_id"
    )
