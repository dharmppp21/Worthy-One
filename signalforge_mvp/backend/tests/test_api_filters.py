"""Query filters the dashboard relies on: GET /incidents?service_name and GET /events?limit."""

from datetime import datetime, timezone

from app.anomaly import AnomalyResult, WindowStats
from app.incident_engine import maybe_create_incident
from app.schemas import EventType, TelemetryEvent
from app.storage import store


def _event(service: str, i: int) -> TelemetryEvent:
    return TelemetryEvent(
        event_id=f"filter-{service}-{i}",
        tenant_id="demo-company",
        service_name=service,
        event_type=EventType.metric,
        timestamp=datetime.now(timezone.utc),
        name="http_request",
        value=1,
        attributes={"status_code": 500, "latency_ms": 900},
    )


def _anomaly() -> AnomalyResult:
    return AnomalyResult(
        is_anomaly=True,
        severity="warning",
        title="Service health anomaly detected",
        evidence=["Error count is 5/20 (25%)."],
        stats=WindowStats(sample_count=20, error_count=5, error_rate=0.25, avg_latency_ms=900, p95_latency_ms=1400),
    )


def test_incidents_filtered_by_service_name(client, reset_store):
    for service in ("checkout-service", "payment-service"):
        event = _event(service, 1)
        assert maybe_create_incident(event, _anomaly(), [event]) is not None

    body = client.get("/incidents", params={"service_name": "checkout-service"}).json()
    assert body["count"] == 1
    assert [i["service_name"] for i in body["incidents"]] == ["checkout-service"]
    # No filter still returns everything for the tenant.
    assert client.get("/incidents").json()["count"] == 2


def test_events_limit_is_honoured_and_bounded(client, reset_store):
    for i in range(3):
        store.add_event(_event("checkout-service", i))

    assert len(client.get("/events", params={"limit": 2}).json()["events"]) == 2
    assert client.get("/events", params={"limit": 0}).status_code == 422
    assert client.get("/events", params={"limit": 501}).status_code == 422
