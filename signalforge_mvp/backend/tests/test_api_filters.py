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


def test_semantic_search_falls_back_when_every_hit_is_another_tenants(client, reset_store, monkeypatch):
    from app.routers import search as search_router

    created = client.post("/runbooks", json={
        "service_name": "checkout-service", "title": "Checkout outage playbook",
        "description": "Recover checkout", "steps": ["Check payment-service"],
    })
    assert created.status_code == 200, created.text
    assert client.get("/search", params={"q": "checkout"}).json()["results"], "keyword search finds it"
    monkeypatch.setattr(search_router.embedding_service, "is_available", lambda: True)
    monkeypatch.setattr(search_router.embedding_service, "embed", lambda text: [0.1])
    monkeypatch.setattr(search_router.store, "semantic_search", lambda emb, limit=20: [
        {"entity_type": "runbook", "entity_id": "someone-elses-runbook", "similarity": 0.99},
    ])
    resp = client.get("/search", params={"q": "checkout", "semantic": "true"})
    assert [r["title"] for r in resp.json()["results"]] == ["Checkout outage playbook"]


def test_deployments_are_found_under_a_busy_stream(client, reset_store):
    deploy = _event("checkout-service", 0).model_copy(update={
        "event_id": "filter-deploy-0", "event_type": EventType.deployment,
        "name": "deploy", "attributes": {"version": "1.2.3"},
    })
    store.add_event(deploy)
    for i in range(1, 61):  # 60 newer metrics push it past the default limit of 50
        store.add_event(_event("checkout-service", i))

    body = client.get("/deployments").json()
    assert [d["event_id"] for d in body["deployments"]] == ["filter-deploy-0"]


def test_list_params_are_bounded(client, reset_store):
    assert client.get("/events/uncorrelated", params={"limit": 0}).status_code == 422
    assert client.get("/events/uncorrelated", params={"offset": -1}).status_code == 422
    assert client.get("/deployments", params={"limit": 501}).status_code == 422


def test_ai_triage_unknown_incident_is_a_plain_404(client, reset_store):
    resp = client.get("/incidents/does-not-exist/ai-triage")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Incident not found"
