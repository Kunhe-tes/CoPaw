# -*- coding: utf-8 -*-
"""Represent model media without retaining binary data or remote URLs."""

from urllib.parse import unquote, urlsplit

_MEDIA_TYPES = {
    "image": "image",
    "image_url": "image",
    "input_image": "image",
    "audio": "audio",
    "audio_url": "audio",
    "input_audio": "audio",
    "output_audio": "audio",
}


def media_descriptor(value):
    """Project recognized image/audio blocks to a small, stable descriptor."""
    if not isinstance(value, dict):
        return None
    kind = value.get("type")
    if not isinstance(kind, str):
        return None
    media_type = _MEDIA_TYPES.get(kind)
    if media_type is None:
        return None

    source = value.get("source")
    source_kind = source.get("type") if isinstance(source, dict) else None
    media_keys = ("image_url", "url")
    if media_type == "audio":
        media_keys = (
            "audio_url",
            "url",
            "input_audio",
            "output_audio",
            "data",
        )
    if source_kind not in ("url", "base64") and not any(
        key in value for key in media_keys
    ):
        return None

    candidate = None
    if source_kind == "url":
        candidate = source.get("url")
    if candidate is None:
        candidate = next(
            (value[key] for key in media_keys if value.get(key)),
            None,
        )
    if isinstance(candidate, dict):
        candidate = candidate.get("url")
    reference = _local_reference(candidate)
    result = {"type": media_type, "media_reference": reference}
    return result


def _local_reference(value):
    if not isinstance(value, str) or not value or len(value) > 4096:
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme == "file" and not parsed.netloc:
        path = unquote(parsed.path)
    elif not parsed.scheme and not parsed.netloc:
        path = unquote(parsed.path)
        for prefix in ("/api/files/preview/", "/files/preview/"):
            if path.startswith(prefix):
                path = "/" + path[len(prefix) :].lstrip("/")
                break
    else:
        return None
    if not path.startswith("/") or "\x00" in path:
        return None
    return path


def iter_media_references(value, *, check=None):
    if check is not None:
        check()
    if isinstance(value, dict):
        reference = value.get("media_reference")
        if value.get("type") in ("image", "audio") and isinstance(
            reference,
            str,
        ):
            yield reference
        for item in value.values():
            yield from iter_media_references(item, check=check)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from iter_media_references(item, check=check)


def contains_media_reference(value, reference):
    return any(
        candidate == reference for candidate in iter_media_references(value)
    )
