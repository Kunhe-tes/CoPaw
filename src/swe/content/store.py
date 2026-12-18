# -*- coding: utf-8 -*-
"""Best-effort content writes and exact, scoped Elasticsearch 6.6 reads."""

import asyncio
import hashlib
from collections import deque
from collections.abc import Iterator
from concurrent.futures import Future
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from io import StringIO
import json
import logging
import os
from queue import SimpleQueue
import re
from threading import Event, Thread
from time import monotonic
from typing import Any, Callable, ClassVar

import httpx

from swe.performance_metrics import METRICS

DEFAULT_INDEX_TEMPLATE = "swe-content-v1"
_MIB = 1024 * 1024
_BASE_RESERVATION = 1024
_WRITER_COUNT = 2
_DROP_SHUTDOWN = "shutdown"
# Account for the retained snapshot, JSON string and HTTP request bytes.
_BUFFER_FACTOR = 3
logger = logging.getLogger(__name__)


def _record_write_metric(record: Callable[..., None], *args: Any) -> None:
    try:
        record(*args)
    except Exception:
        logger.warning("Failed to record content write metric", exc_info=True)


@dataclass(frozen=True)
class ContentScope:
    service_unit_id: str
    source_id: str
    tenant_id: str
    agent_id: str


@dataclass(frozen=True)
class _Document:
    scope: ContentScope
    chat_id: str
    kind: ClassVar[str]

    @property
    def document_id(self) -> str:
        digest = sha256()
        for value in self.key:
            encoded = value.encode("utf-8")
            digest.update(len(encoded).to_bytes(4, "big"))
            digest.update(encoded)
        return digest.hexdigest()

    @property
    def partition_at(self) -> datetime:
        return self.occurred_at

    @property
    def partition_at_text(self) -> str:
        return (
            self.partition_at.astimezone(timezone.utc)
            .replace(tzinfo=None)
            .isoformat(timespec="seconds")
        )

    @property
    def write_params(self) -> dict[str, str]:
        return {"op_type": "create"}

    @property
    def identity(self) -> dict:
        return {
            "doc_kind": self.kind,
            **asdict(self.scope),
            "chat_id": self.chat_id,
        }

    @property
    def key(self) -> tuple[str, ...]:
        return (self.kind, *asdict(self.scope).values(), self.chat_id)


@dataclass(frozen=True)
class ModelDocument(_Document):
    run_id: str
    attempt_id: str
    span_id: str
    direction: str
    occurred_at: datetime
    kind: ClassVar[str] = "model_io"

    @property
    def key(self) -> tuple[str, ...]:
        return (self.kind, self.run_id, self.span_id, self.direction)

    @property
    def identity(self) -> dict:
        return {
            **super().identity,
            "run_id": self.run_id,
            "attempt_id": self.attempt_id,
            "span_id": self.span_id,
            "direction": self.direction,
        }

    @property
    def body_limit(self) -> int:
        return 16 * _MIB if self.direction == "input" else 4 * _MIB


@dataclass(frozen=True)
class ToolDocument(ModelDocument):
    tool_key: str
    kind: ClassVar[str] = "tool_io"

    @property
    def identity(self) -> dict:
        return {**super().identity, "tool_key": self.tool_key}


@dataclass(frozen=True)
class ApprovalDocument(_Document):
    approval_request_id: str
    fact_type: str
    occurred_at: datetime
    kind: ClassVar[str] = "approval_context"

    @property
    def key(self) -> tuple[str, ...]:
        return (self.kind, self.approval_request_id, self.fact_type)

    @property
    def identity(self) -> dict:
        return {
            **super().identity,
            "approval_request_id": self.approval_request_id,
            "fact_type": self.fact_type,
        }

    @property
    def body_limit(self) -> int:
        return 16 * _MIB if self.fact_type == "requested" else 4 * _MIB


@dataclass(frozen=True)
class ChatDocument(_Document):
    user_id: str
    message_key: str
    role: str
    occurred_at: datetime
    initial_occurred_at: datetime | None = None
    revision: int = 1
    kind: ClassVar[str] = "chat_message"
    body_limit: ClassVar[int] = 1 * _MIB

    @property
    def partition_at(self) -> datetime:
        return self.initial_occurred_at or self.occurred_at

    @property
    def write_params(self) -> dict[str, str]:
        if self.revision > 1:
            return {"version_type": "external", "version": str(self.revision)}
        return super().write_params

    @property
    def key(self) -> tuple[str, ...]:
        return (*super().key, self.user_id, self.message_key)

    @property
    def identity(self) -> dict:
        return {
            **super().identity,
            "user_id": self.user_id,
            "message_key": self.message_key,
            "role": self.role,
        }


Document = ModelDocument | ToolDocument | ApprovalDocument | ChatDocument


class ContentUnavailable(RuntimeError):
    """Storage could not answer the requested read."""


class ContentIdentityMismatch(RuntimeError):
    """Stored content did not match its expected immutable identity."""


class Reservation:
    """Own capacity from capture until the writer finishes or drops the item."""

    def __init__(self, store: "ContentStore", document: Document):
        self._store = store
        self.document = document
        self._size = 0
        self._extra_bytes = 0
        self._charge = 0
        self._state = "capture"
        self.oversize = False

    def grow(self, size: int) -> bool:
        return self.replace_size(
            self._size + size,
            extra_bytes=self._extra_bytes,
        )

    def replace_size(self, size: int, *, extra_bytes: int = 0) -> bool:
        """Reserve size with encoding headroom and optional extra memory."""
        if self._state != "capture":
            return False
        if not self._store._accepting:
            self.discard(_DROP_SHUTDOWN)
            return False
        charge = _BASE_RESERVATION + _BUFFER_FACTOR * size + extra_bytes
        delta = charge - self._charge
        if size < 0 or extra_bytes < 0 or not self._store._charge(delta):
            self.discard("budget")
            return False
        self._size = size
        self._extra_bytes = extra_bytes
        self._charge = charge
        return True

    def submit(
        self,
        payload: dict[str, Any],
        *,
        json_size: int | None = None,
    ) -> bool:
        """Submit using the optional compact JSON UTF-8 size of the body value.

        The value is the payload object, or its text string for chat documents.
        An optional media manifest is added by the writer if it fits.
        """
        if self._state != "capture":
            return False
        if not self._store._accepting:
            self.discard(_DROP_SHUTDOWN)
            return False
        document = self.document
        key = "text" if isinstance(document, ChatDocument) else "payload"
        if json_size is None:
            value = payload[key] if key == "text" else payload
            # Preserve the existing headroom for unmeasured submissions.
            body_size = (
                _json_size(_document_body(document, {key: value})) + 2048
            )
        else:
            # Count the envelope with a two-byte empty string as a placeholder.
            envelope_size = _json_size(_document_body(document, {key: ""})) - 2
            body_size = envelope_size + json_size
        if body_size > document.body_limit:
            self.oversize = True
            self.discard("oversize")
            return False
        self._state = "queued"
        self._store._enqueue(self, payload)
        return True

    def discard(self, reason: str = "capture") -> None:
        if self._state == "capture":
            self._finish(reason)

    def _finish(self, reason: str | None = None) -> None:
        if self._state == "finished":
            return
        self._store._charge(-self._charge)
        self._state = "finished"
        if reason is not None:
            _record_write_metric(
                METRICS.record_content_drop,
                self.document.kind,
                reason,
            )


class _BodyTooLarge(ValueError):
    pass


_JSON = json.JSONEncoder(
    ensure_ascii=False,
    allow_nan=False,
    separators=(",", ":"),
)
_MANIFEST_JSON = json.JSONEncoder(ensure_ascii=False, allow_nan=False)
_MODEL_INPUT_BYTES = "model_input_bytes"


def _json_parts(
    value: Any,
    encoder: json.JSONEncoder = _JSON,
) -> Iterator[str]:
    if isinstance(value, str):
        yield '"'
        for offset in range(0, len(value), 4096):
            yield encoder.encode(value[offset : offset + 4096])[1:-1]
        yield '"'
    elif isinstance(value, dict):
        yield "{"
        for index, (key, item) in enumerate(value.items()):
            if not isinstance(key, str):
                raise TypeError("JSON object keys must be strings")
            if index:
                yield encoder.item_separator
            yield from _json_parts(key, encoder)
            yield encoder.key_separator
            yield from _json_parts(item, encoder)
        yield "}"
    elif isinstance(value, (tuple, list)):
        yield "["
        for index, item in enumerate(value):
            if index:
                yield encoder.item_separator
            yield from _json_parts(item, encoder)
        yield "]"
    else:
        yield encoder.encode(value)


def _json_size(value: Any) -> int:
    return sum(len(part.encode("utf-8")) for part in _json_parts(value))


def _document_body(
    document: Document,
    fields: dict[str, Any],
) -> dict[str, Any]:
    return {
        **document.identity,
        "partition_at": document.partition_at_text,
        "occurred_at": document.occurred_at.astimezone(
            timezone.utc,
        ).isoformat(),
        **fields,
    }


@dataclass(frozen=True)
class _Write:
    reservation: Reservation
    payload: dict[str, Any]
    queued_at: float

    def encode(self, deadline: float, stop: Event) -> bytes:
        def check() -> None:
            if stop.is_set() or monotonic() >= deadline:
                raise TimeoutError

        check()
        document = self.reservation.document
        if isinstance(document, ChatDocument):
            return self._encode_fields(
                {"text": self.payload["text"]},
                check,
            )
        if isinstance(document, ApprovalDocument):
            return self._encode_fields({"payload": self.payload}, check)
        from ..observability.model_media import iter_media_references
        from ..observability.token_distribution import count_bytes

        fields = {"payload": self.payload}
        if (
            document.kind == ModelDocument.kind
            and document.direction == "input"
        ):
            fields[_MODEL_INPUT_BYTES] = _JSON.encode(
                {
                    "identity": _model_identity_digest(document),
                    "categories": count_bytes([self.payload]),
                },
            )
            check()
        references = set(iter_media_references(self.payload, check=check))
        check()
        manifest_fields = {
            "identity": _model_identity_digest(document),
            "references": sorted(references),
        }
        manifest_buffer = StringIO()
        for part in _json_parts(manifest_fields, _MANIFEST_JSON):
            check()
            manifest_buffer.write(part)
        manifest = manifest_buffer.getvalue()
        manifest_buffer.close()
        try:
            return self._encode_fields(
                {**fields, "model_media_manifest": manifest},
                check,
            )
        except _BodyTooLarge:
            try:
                return self._encode_fields(fields, check)
            except _BodyTooLarge:
                if _MODEL_INPUT_BYTES not in fields:
                    raise
                # Preserve snapshots that fit only without derived fields.
                return self._encode_fields({"payload": self.payload}, check)

    def _encode_fields(self, fields, check: Callable[[], None]) -> bytes:
        document = self.reservation.document
        body = bytearray()
        limit = min(document.body_limit, self.reservation._size + 1024)
        for part in _json_parts(_document_body(document, fields)):
            check()
            data = part.encode("utf-8")
            if len(body) + len(data) > limit:
                raise _BodyTooLarge
            body.extend(data)
        return bytes(body)


class _Encoders:
    """Run at most one encode per writer, without blocking process exit."""

    def __init__(self) -> None:
        self._jobs: SimpleQueue[
            tuple[Future[bytes], Callable[[], bytes]] | None
        ] = SimpleQueue()
        for index in range(_WRITER_COUNT):
            Thread(
                target=self._run,
                name=f"content-encoder-{index}",
                daemon=True,
            ).start()

    def submit(self, encode: Callable[[], bytes]) -> asyncio.Future[bytes]:
        result: Future[bytes] = Future()
        self._jobs.put((result, encode))
        return asyncio.wrap_future(result)

    def close(self) -> None:
        for _ in range(_WRITER_COUNT):
            self._jobs.put(None)

    def _run(self) -> None:
        while (job := self._jobs.get()) is not None:
            result, encode = job
            del job
            if not result.set_running_or_notify_cancel():
                del result, encode
                continue
            try:
                body = encode()
            except BaseException as exc:  # noqa: B036
                # Propagate worker failures to the event loop through the future.
                del encode
                result.set_exception(exc)
            else:
                del encode
                result.set_result(body)
                del body
            del result


class ContentStore:
    """Two background writers sharing a byte budget and FIFO queue."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        index_template: str = DEFAULT_INDEX_TEMPLATE,
        budget_bytes: int = 150 * _MIB,
        timeout: float = 2.0,
    ):
        self._client = client
        self._document_endpoint = f"/{index_template}/_doc"
        self._budget = budget_bytes
        self._timeout = timeout
        self._used = 0
        self._queue: deque[_Write] = deque()
        self._in_flight = 0
        self._ready = asyncio.Event()
        self._idle = asyncio.Event()
        self._idle.set()
        self._accepting = False
        self._visibility_probe = None
        self._next_visibility_probe = 0.0

    def _document_path(self, document: Document) -> str:
        return f"{self._document_endpoint}/{document.document_id}"

    async def __aenter__(self) -> "ContentStore":
        self._accepting = True
        self._encoders = _Encoders()
        self._workers = [
            asyncio.create_task(self._run(), name=f"content-writer-{index}")
            for index in range(_WRITER_COUNT)
        ]
        return self

    async def __aexit__(self, *_exc) -> None:
        self._accepting = False
        self._ready.set()
        try:
            await asyncio.wait(self._workers, timeout=self._timeout)
        finally:
            for worker in self._workers:
                if not worker.done():
                    worker.cancel()
            while self._queue:
                self._queue.popleft().reservation._finish(_DROP_SHUTDOWN)
            if not self._in_flight:
                self._idle.set()
            tasks = self._workers.copy()
            if self._visibility_probe is not None:
                self._visibility_probe.cancel()
                tasks.append(self._visibility_probe)
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            finally:
                self._encoders.close()

    @property
    def reserved_bytes(self) -> int:
        return self._used

    def _charge(self, delta: int) -> bool:
        if self._used + delta > self._budget:
            return False
        self._used += delta
        return True

    def reserve(self, document: Document) -> Reservation | None:
        if not self._accepting:
            _record_write_metric(
                METRICS.record_content_drop,
                document.kind,
                _DROP_SHUTDOWN,
            )
            return None
        reservation = Reservation(self, document)
        return reservation if reservation.grow(0) else None

    def _enqueue(
        self,
        reservation: Reservation,
        payload: dict[str, Any],
    ) -> None:
        self._queue.append(_Write(reservation, payload, monotonic()))
        self._idle.clear()
        self._ready.set()

    async def join(self) -> None:
        await self._idle.wait()

    async def _run(self) -> None:
        while True:
            while self._queue:
                self._in_flight += 1
                await self._write(self._queue.popleft())
            if not self._accepting:
                return
            self._ready.clear()
            await self._ready.wait()

    async def _write(self, item: _Write) -> None:
        document = item.reservation.document
        reason = _DROP_SHUTDOWN
        encoding = None
        stop = Event()
        try:
            deadline = monotonic() + self._timeout
            encoding = self._encoders.submit(
                partial(item.encode, deadline, stop),
            )
            body = await asyncio.shield(encoding)
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError
            response = await asyncio.wait_for(
                self._client.put(
                    self._document_path(document),
                    params=document.write_params,
                    content=body,
                    headers={"Content-Type": "application/json"},
                ),
                remaining,
            )
            reason = (
                None
                if response.is_success or response.status_code == 409
                else "http"
            )
            if reason is None:
                _record_write_metric(
                    METRICS.increment,
                    f"content_{document.kind}_written",
                )
            if response.is_success and isinstance(document, ChatDocument):
                self._sample_visibility(document)
        except _BodyTooLarge:
            reason = "budget"
        except (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException):
            reason = "timeout"
        except httpx.HTTPError:
            reason = "connection"
        except (TypeError, ValueError, RecursionError, KeyError):
            reason = "encoding"
        except Exception:
            reason = "unexpected"
            logger.warning("Unexpected content writer failure")
        finally:
            if encoding is not None and not encoding.done():
                # Shutdown can continue while the encoder still owns the item.
                stop.set()
                encoding.add_done_callback(
                    partial(self._finish_cancelled_encode, item),
                )
            else:
                if encoding is not None and not encoding.cancelled():
                    encoding.exception()
                self._finish_write(item, reason)

    def _finish_cancelled_encode(
        self,
        item: _Write,
        encoding: asyncio.Future[bytes],
    ) -> None:
        if not encoding.cancelled():
            encoding.exception()
        self._finish_write(item, _DROP_SHUTDOWN)

    def _finish_write(self, item: _Write, reason: str | None) -> None:
        try:
            item.reservation._finish(reason)
            _record_write_metric(
                METRICS.record_content_timing,
                item.reservation.document.kind,
                "write",
                monotonic() - item.queued_at,
            )
        finally:
            self._in_flight -= 1
            if not self._queue and not self._in_flight:
                self._idle.set()

    def _sample_visibility(self, document: ChatDocument) -> None:
        now = monotonic()
        if not self._accepting or now < self._next_visibility_probe:
            return
        self._next_visibility_probe = now + 30
        self._visibility_probe = asyncio.create_task(
            self._measure_visibility(document),
            name="content-visibility-probe",
        )

    async def _measure_visibility(self, document: ChatDocument) -> None:
        # Search checks refreshed shards without waiting in the writer.
        deadline = monotonic() + 5
        try:
            while deadline - monotonic() > 0.25:
                await asyncio.sleep(0.25)
                if await self._search_document(document, source=False) is None:
                    continue
                _record_write_metric(
                    METRICS.record_content_timing,
                    document.kind,
                    "search_visible",
                    (
                        datetime.now(timezone.utc) - document.occurred_at
                    ).total_seconds(),
                )
                return
        except ContentUnavailable:
            pass

    async def search_messages(self, scope, user_id, query, offset, size):
        from .search import search_messages

        return await search_messages(
            self._client,
            self._timeout,
            f"{self._document_endpoint}/_search",
            scope,
            user_id,
            query,
            offset,
            size,
        )

    async def model_contains_media(
        self,
        document: ModelDocument,
        reference: str,
    ) -> bool | None:
        try:
            hit = await self._search_document(
                document,
                source=False,
                stored_fields=["model_media_manifest"],
            )
            if hit is None:
                return None
            values = hit.get("fields", {}).get("model_media_manifest")
            if values is not None:
                manifest = json.loads(values[0])
                if manifest["identity"] != _model_identity_digest(document):
                    raise ContentIdentityMismatch
                references = manifest["references"]
                if not isinstance(references, list):
                    raise ContentUnavailable
                return reference in references
        except (
            asyncio.TimeoutError,
            httpx.HTTPError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
        ) as exc:
            raise ContentUnavailable from exc

        from ..observability.model_media import contains_media_reference

        return contains_media_reference(
            await self.read_model(document),
            reference,
        )

    async def read_model(self, document: ModelDocument) -> dict | None:
        return await self._read_payload(document)

    async def read_model_input_bytes(
        self,
        document: ModelDocument,
    ) -> dict[str, int] | None:
        try:
            hit = await self._search_document(
                document,
                source=False,
                stored_fields=[_MODEL_INPUT_BYTES],
            )
            if hit is None:
                return None
            values = hit.get("fields", {}).get(_MODEL_INPUT_BYTES)
            if values is None:
                return None
            summary = json.loads(values[0])
            if summary["identity"] != _model_identity_digest(document):
                raise ContentIdentityMismatch
            counts = summary["categories"]
            if not isinstance(counts, dict) or any(
                type(value) is not int or value < 0
                for value in counts.values()
            ):
                raise ContentUnavailable
            return counts
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
        ) as exc:
            raise ContentUnavailable from exc

    async def read_tool(self, document: ToolDocument) -> dict | None:
        return await self._read_payload(document)

    async def read_approval(self, document: ApprovalDocument) -> dict | None:
        return await self._read_payload(document)

    async def _read_payload(self, document: Document) -> dict | None:
        try:
            hit = await self._search_document(document)
            if hit is None:
                return None
            source = hit["_source"]
            if not isinstance(source, dict) or any(
                source.get(key) != value
                for key, value in document.identity.items()
            ):
                raise ContentIdentityMismatch
            payload = source["payload"]
            if not isinstance(payload, dict):
                raise ContentUnavailable
            return payload
        except (
            asyncio.TimeoutError,
            httpx.HTTPError,
            ValueError,
            TypeError,
            KeyError,
        ) as exc:
            raise ContentUnavailable from exc

    async def _search_document(
        self,
        document: Document,
        *,
        source: bool = True,
        stored_fields=None,
    ) -> dict | None:
        body = {
            "size": 2,
            "query": {"ids": {"values": [document.document_id]}},
            "_source": source,
        }
        if stored_fields is not None:
            body["stored_fields"] = stored_fields
        try:
            response = await asyncio.wait_for(
                self._client.post(
                    f"{self._document_endpoint}/_search",
                    json=body,
                ),
                self._timeout,
            )
            if not response.is_success:
                logger.warning(
                    "Content search HTTP error: kind=%s status=%s",
                    document.kind,
                    response.status_code,
                )
            response.raise_for_status()
            result = response.json()
            hits = result["hits"]["hits"]
            if (
                result["timed_out"]
                or result["_shards"]["failed"]
                or not isinstance(hits, list)
                or len(hits) > 1
            ):
                logger.warning(
                    "Content search incomplete or duplicate: kind=%s",
                    document.kind,
                )
                raise ContentUnavailable
            if not hits:
                return None
            if (
                not isinstance(hits[0], dict)
                or hits[0].get("_id") != document.document_id
            ):
                raise ContentUnavailable
            return hits[0]
        except (
            asyncio.TimeoutError,
            httpx.HTTPError,
            ValueError,
            TypeError,
            KeyError,
        ) as exc:
            logger.warning(
                "Content search failed: kind=%s error=%s",
                document.kind,
                type(exc).__name__,
            )
            raise ContentUnavailable from exc


def _model_identity_digest(document: ModelDocument) -> str:
    encoded = json.dumps(document.identity, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


_content_store: ContentStore | None = None


def get_content_store() -> ContentStore | None:
    return _content_store


async def start_content_store() -> ContentStore | None:
    """Set up the process client even when both content capture flags are off."""
    global _content_store
    url = os.getenv("SWE_CONTENT_ELASTICSEARCH_URL", "").strip()
    if not url:
        return None
    try:
        parsed_url = httpx.URL(url)
    except httpx.InvalidURL:
        logger.warning("Invalid SWE_CONTENT_ELASTICSEARCH_URL")
        return None
    if parsed_url.scheme not in ("http", "https") or not parsed_url.host:
        logger.warning("Invalid SWE_CONTENT_ELASTICSEARCH_URL")
        return None
    index_template = os.getenv(
        "SWE_CONTENT_ELASTICSEARCH_INDEX_TEMPLATE",
        DEFAULT_INDEX_TEMPLATE,
    )
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", index_template) or (
        index_template in {".", "..", "_all"}
    ):
        logger.warning("Invalid SWE_CONTENT_ELASTICSEARCH_INDEX_TEMPLATE")
        return None
    username = os.getenv("SWE_CONTENT_ELASTICSEARCH_USERNAME")
    auth = (
        None
        if username is None
        else (
            username,
            os.getenv("SWE_CONTENT_ELASTICSEARCH_PASSWORD", ""),
        )
    )
    client = httpx.AsyncClient(
        base_url=parsed_url,
        auth=auth,
        transport=httpx.AsyncHTTPTransport(retries=0),
        follow_redirects=False,
        trust_env=False,
    )
    _content_store = await ContentStore(
        client,
        index_template=index_template,
    ).__aenter__()
    return _content_store


async def stop_content_store(store: ContentStore | None) -> None:
    global _content_store
    if store is None:
        return
    if _content_store is store:
        _content_store = None
    try:
        await store.__aexit__(None, None, None)
    finally:
        await store._client.aclose()
