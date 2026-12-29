# -*- coding: utf-8 -*-
"""Internal marker and serialization for rewritten tool results."""

import json
from typing import Any

TOOL_RESULT_REWRITTEN_METADATA_FIELD = "_swe_tool_result_rewritten"


def serialize_rewritten_tool_result(value: Any) -> str:
    """Keep text as text and represent other JSON values as JSON."""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)
