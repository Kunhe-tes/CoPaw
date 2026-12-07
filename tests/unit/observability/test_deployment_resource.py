# -*- coding: utf-8 -*-
import io
import json

import pytest

from swe.__version__ import __version__
from swe.observability.config import EmitterConfig
from swe.observability.emitter import JsonlEmitter
from swe.observability.models import MetadataEvent, ObservabilityContext, Scope
from swe.observability.projector import _semantic_json, _validate_payload


def _run_event() -> MetadataEvent:
    context = ObservabilityContext.new_run(
        scope=Scope("service-unit", "source", "tenant", "agent"),
        capture_enabled=True,
    )
    return MetadataEvent(
        event_name="run.accepted",
        obs_context=context,
        entity_kind="run",
        entity_id=context.obs_run_id,
        phase_key="accepted",
        local_seq=0,
        attributes={
            "started_at": context.run_started_at,
            "status": "accepted",
            "content_capture_enabled": context.model_io_enabled,
            "quality": "complete",
            "resource": {"service_name": "spoofed"},
        },
    )


@pytest.mark.parametrize("environment", ["prd", "custom-environment", None])
def test_local_jsonl_event_uses_deployment_resource(monkeypatch, environment):
    if environment is None:
        monkeypatch.delenv("SWE_ENV", raising=False)
    else:
        monkeypatch.setenv("SWE_ENV", environment)
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "private-tag=private-value")
    event = _run_event()
    stream = io.StringIO()
    emitter = JsonlEmitter(stream=stream)
    try:
        assert emitter.emit(event)
    finally:
        emitter.close()

    expected = {"service_name": "swe", "service_version": __version__}
    if environment == "prd":
        expected["deployment_environment"] = environment
    validated = _validate_payload(stream.getvalue())
    assert validated["producer_id"] == event.producer_id
    assert validated["resource"] == expected


def test_worker_forwarding_preserves_only_bounded_resource_labels(monkeypatch):
    monkeypatch.setenv("SWE_ENV", "prd")
    worker_event = _run_event().to_dict()
    worker_event["resource"] = {
        "service_name": "swe",
        "service_version": "a" * 65,
        "deployment_environment": "dev",
        "api_key": "private-value",
    }
    old_worker_event = {
        k: v for k, v in worker_event.items() if k != "resource"
    }
    stream = io.StringIO()
    emitter = JsonlEmitter(stream=stream)
    try:
        assert emitter.emit_raw(json.dumps(worker_event).encode())
        assert emitter.emit_raw(json.dumps(old_worker_event).encode())
    finally:
        emitter.close()

    current, historical = map(
        _validate_payload,
        stream.getvalue().splitlines(),
    )
    assert current["resource"] == {
        "service_name": "swe",
        "deployment_environment": "dev",
    }
    assert "resource" not in historical
    assert _semantic_json(current) == _semantic_json(historical)


@pytest.mark.parametrize("budget", ["max_event_bytes", "max_queue_bytes"])
def test_resource_yields_to_event_byte_budget(budget):
    event = _run_event().to_dict()
    event["occurred_at"] = "2026-12-03T01:06:31.231456Z"
    event["run_started_at"] = "2026-12-03T01:06:30.000789Z"
    event["started_at"] = "2026-12-03T01:06:30.000789Z"
    event["attempt_started_at"] = "2026-12-03T09:06:30.100000+08:00"
    event["ended_at"] = None
    event["links"] = [
        {"relation_type": "cause", "obs_span_id": event["event_id"]},
    ]
    historical = {
        key: value for key, value in event.items() if key != "resource"
    }
    expected = {
        **historical,
        "occurred_at": "2026-12-03 09:06:31.231456",
        "run_started_at": "2026-12-03 09:06:30.000789",
        "started_at": "2026-12-03 09:06:30.000789",
        "attempt_started_at": "2026-12-03 09:06:30.100000",
    }
    historical_size = (
        len(json.dumps(expected, separators=(",", ":")).encode()) + 1
    )
    stream = io.StringIO()
    emitter = JsonlEmitter(
        EmitterConfig(**{budget: historical_size}),
        stream=stream,
    )
    try:
        assert emitter.emit(event)
    finally:
        assert emitter.close() == 0
    assert json.loads(stream.getvalue()) == expected
    projected = _validate_payload(stream.getvalue())
    assert projected["occurred_at"] == "2026-12-03T09:06:31.231456+08:00"
    assert projected["run_started_at"] == "2026-12-03T09:06:30.000789+08:00"
    assert _semantic_json(projected) == _semantic_json(
        _validate_payload(json.dumps(historical)),
    )


def test_forwarding_preserves_time_in_legacy_and_current_logs():
    event = _run_event().to_dict()
    event.update(
        occurred_at="2026-12-07 19:04:08.517",
        occurred_at_sub_ms_us=456,
        ended_at="2026-12-07T11:04:08.517000Z",
    )
    stream = io.StringIO()
    emitter = JsonlEmitter(stream=stream)
    try:
        assert emitter.emit_raw(json.dumps(event).encode())
    finally:
        assert emitter.close() == 0
    normalized = json.loads(stream.getvalue())
    assert normalized["occurred_at"] == "2026-12-07 19:04:08.517456"
    assert normalized["ended_at"] == "2026-12-07 19:04:08.517000"
    assert "occurred_at_sub_ms_us" not in normalized
    assert _validate_payload(stream.getvalue()) == _validate_payload(
        json.dumps(event),
    )

    forwarded = io.StringIO()
    emitter = JsonlEmitter(stream=forwarded)
    try:
        assert emitter.emit_raw(stream.getvalue().encode())
    finally:
        assert emitter.close() == 0
    assert forwarded.getvalue() == stream.getvalue()
