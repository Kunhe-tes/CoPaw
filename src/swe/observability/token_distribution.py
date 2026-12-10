# -*- coding: utf-8 -*-
"""Estimate the composition of captured model request inputs."""

import json
from collections import defaultdict


def tokens_from_bytes(size):
    return (size * 8 + 15) // 30


def _json(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _without_media(value):
    if isinstance(value, list):
        return [
            item
            for part in value
            if (item := _without_media(part)) is not None
        ]
    if isinstance(value, dict):
        media_type = value.get("media_type") or value.get("mime_type")
        if isinstance(media_type, str) and media_type.startswith(
            ("image/", "audio/", "video/"),
        ):
            return None
        kind = value.get("type")
        if isinstance(kind, str) and kind in {
            "image",
            "image_url",
            "input_image",
            "audio",
            "input_audio",
            "video",
            "file",
        }:
            return None
        return {
            key: cleaned
            for key, part in value.items()
            if key not in {"image", "image_url", "audio", "video", "file"}
            and (cleaned := _without_media(part)) is not None
        }
    return value


def _content(parts, category, content):
    if isinstance(content, str):
        parts[category].append(content)
    elif isinstance(content, dict):
        kind = content.get("type")
        if kind in ("text", "input_text", "output_text"):
            _content(parts, category, content.get("text"))
        elif kind in ("thinking", "reasoning"):
            _content(
                parts,
                "assistant",
                content.get("thinking", content.get("text")),
            )
        elif kind in ("tool_use", "tool_call"):
            parts["tool_call"].append(_json(content))
        elif kind == "tool_result":
            _content(
                parts,
                "tool_result",
                content.get("content", content.get("output")),
            )
        elif kind is None and category == "tool_result":
            cleaned = _without_media(content)
            if cleaned:
                parts[category].append(_json(cleaned))
    elif isinstance(content, list):
        for block in content:
            _content(parts, category, block)


def classify(payload):
    """Return text fragments without including media or protocol metadata."""
    parts = defaultdict(list)
    if not isinstance(payload, dict):
        return parts
    kwargs = payload.get("kwargs")
    kwargs = kwargs if isinstance(kwargs, dict) else {}
    messages = kwargs.get("messages", payload.get("messages", []))
    if isinstance(messages, list):
        roles = {
            "system": "system",
            "developer": "developer",
            "user": "user",
            "assistant": "assistant",
            "tool": "tool_result",
        }
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            category = (
                roles.get(role, "other") if isinstance(role, str) else "other"
            )
            _content(parts, category, message.get("content"))
            if category == "assistant":
                _content(parts, category, message.get("reasoning_content"))
            if message.get("tool_calls"):
                parts["tool_call"].append(_json(message["tool_calls"]))
            if message.get("function_call"):
                parts["tool_call"].append(_json(message["function_call"]))
    for key in ("tools", "functions"):
        if kwargs.get(key):
            parts["tool_description"].append(_json(kwargs[key]))
    return parts


def count_bytes(payloads):
    parts = defaultdict(list)
    for payload in payloads:
        for category, values in classify(payload).items():
            parts[category].extend(values)
    return {
        category: sum(len(value.encode("utf-8")) for value in values if value)
        for category, values in parts.items()
    }
