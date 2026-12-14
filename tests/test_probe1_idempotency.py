"""Acceptance Probe 1: Idempotent metering prevents double-counting under retries."""

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.billing import UsageEvent


def _create_tenant(client: TestClient, tenant_id: str) -> None:
    resp = client.post(
        "/tenants",
        json={"id": tenant_id, "name": f"Org {tenant_id}", "email": f"{tenant_id}@example.com"},
    )
    assert resp.status_code == 201


def test_probe1_retry_with_same_idempotency_key_creates_one_event(
    client: TestClient,
    db_session: Session,
) -> None:
    """Sending the same billable request twice returns identical response and 1 event."""
    _create_tenant(client, "tenant_idem_1")

    payload = {
        "prompt": "Generate billing summary",
        "input_tokens": 1_000,
        "cached_input_tokens": 500,
        "output_tokens": 250,
        "reasoning_tokens": 150,
    }
    headers = {"X-Tenant-ID": "tenant_idem_1", "Idempotency-Key": "idem-key-001"}

    first = client.post("/generate", json=payload, headers=headers)
    second = client.post("/generate", json=payload, headers=headers)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()
    assert "X-Idempotent-Replay" not in first.headers
    assert second.headers.get("X-Idempotent-Replay") == "true"

    event_count = db_session.scalar(
        select(func.count(UsageEvent.id)).where(UsageEvent.tenant_id == "tenant_idem_1")
    )
    assert event_count == 1

    usage = client.get("/usage", params={"tenant_id": "tenant_idem_1"})
    assert usage.status_code == 200
    assert usage.json()["used"]["api_calls"] == 1
    assert usage.json()["used"]["ai_tokens"] == 1_900


def test_same_idempotency_key_different_payload_returns_409(
    client: TestClient,
    db_session: Session,
) -> None:
    """Reusing an Idempotency-Key with modified parameters must reject with 409 Conflict."""
    _create_tenant(client, "tenant_idem_2")
    headers = {"X-Tenant-ID": "tenant_idem_2", "Idempotency-Key": "idem-key-conflict"}

    first = client.post("/generate", json={"input_tokens": 100, "output_tokens": 50}, headers=headers)
    assert first.status_code == 200

    second = client.post("/generate", json={"input_tokens": 999, "output_tokens": 50}, headers=headers)
    assert second.status_code == 409
    assert second.json()["error"] == "idempotency_payload_mismatch"

    event_count = db_session.scalar(
        select(func.count(UsageEvent.id)).where(UsageEvent.tenant_id == "tenant_idem_2")
    )
    assert event_count == 1


def test_idempotency_keys_are_isolated_per_tenant(client: TestClient) -> None:
    """Two tenants can safely reuse the same Idempotency-Key independently."""
    _create_tenant(client, "tenant_alpha")
    _create_tenant(client, "tenant_beta")

    resp_a = client.post(
        "/generate",
        json={"input_tokens": 100, "output_tokens": 20},
        headers={"X-Tenant-ID": "tenant_alpha", "Idempotency-Key": "shared-key-1"},
    )
    resp_b = client.post(
        "/generate",
        json={"input_tokens": 200, "output_tokens": 40},
        headers={"X-Tenant-ID": "tenant_beta", "Idempotency-Key": "shared-key-1"},
    )

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200
    assert resp_a.json()["tenant_id"] == "tenant_alpha"
    assert resp_b.json()["tenant_id"] == "tenant_beta"
    assert resp_a.json()["event_id"] != resp_b.json()["event_id"]
