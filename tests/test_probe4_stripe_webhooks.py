"""Acceptance Probe 4: Webhook signature verification (forged -> 400) & replay deduplication."""

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.billing import ProcessedWebhookEvent
from tests.conftest import sign_stripe_webhook


def _create_tenant(client: TestClient, tenant_id: str) -> None:
    resp = client.post(
        "/tenants",
        json={"id": tenant_id, "name": f"Org {tenant_id}", "email": f"{tenant_id}@example.com"},
    )
    assert resp.status_code == 201


def test_probe4_forged_and_missing_signatures_return_400_without_mutation(
    client: TestClient,
    db_session: Session,
) -> None:
    """Forged signature -> 400 Bad Request, zero DB changes."""
    _create_tenant(client, "tenant_webhook_sec")

    raw, _bad_sig = sign_stripe_webhook(
        {
            "id": "evt_forged_001",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "client_reference_id": "tenant_webhook_sec",
                    "customer": "cus_forged",
                    "subscription": "sub_forged",
                }
            },
        },
        secret="whsec_wrong_secret",
    )

    forged = client.post("/webhooks/stripe", content=raw, headers={"Stripe-Signature": _bad_sig})
    assert forged.status_code == 400
    assert forged.json()["error"] == "invalid_webhook_signature"

    missing = client.post("/webhooks/stripe", content=raw)
    assert missing.status_code == 400
    assert missing.json()["error"] == "missing_signature"

    tenant = client.get("/tenants/tenant_webhook_sec").json()
    assert tenant["plan_slug"] == "free"
    assert db_session.scalar(select(func.count(ProcessedWebhookEvent.id))) == 0


def test_probe4_replay_same_signed_event_twice_processes_once(
    client: TestClient,
    db_session: Session,
) -> None:
    """Replaying a real signed webhook twice processes it once and ignores the replay."""
    _create_tenant(client, "tenant_webhook_replay")

    raw, sig = sign_stripe_webhook(
        {
            "id": "evt_replay_001",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "client_reference_id": "tenant_webhook_replay",
                    "customer": "cus_replay_1",
                    "subscription": "sub_replay_1",
                }
            },
        }
    )

    first = client.post("/webhooks/stripe", content=raw, headers={"Stripe-Signature": sig})
    second = client.post("/webhooks/stripe", content=raw, headers={"Stripe-Signature": sig})

    assert first.status_code == 200
    assert first.json()["duplicate"] is False
    assert second.status_code == 200
    assert second.json()["duplicate"] is True

    count = db_session.scalar(
        select(func.count(ProcessedWebhookEvent.id)).where(
            ProcessedWebhookEvent.stripe_event_id == "evt_replay_001"
        )
    )
    assert count == 1


def test_subscription_deleted_downgrades_pro_to_free(client: TestClient) -> None:
    """customer.subscription.deleted downgrades tenant back to free plan."""
    _create_tenant(client, "tenant_cancel_flow")

    raw_up, sig_up = sign_stripe_webhook(
        {
            "id": "evt_up_1",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "client_reference_id": "tenant_cancel_flow",
                    "customer": "cus_cancel_1",
                    "subscription": "sub_cancel_1",
                }
            },
        }
    )
    assert client.post("/webhooks/stripe", content=raw_up, headers={"Stripe-Signature": sig_up}).status_code == 200
    assert client.get("/tenants/tenant_cancel_flow").json()["plan_slug"] == "pro"

    raw_del, sig_del = sign_stripe_webhook(
        {
            "id": "evt_del_1",
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "id": "sub_cancel_1",
                    "object": "subscription",
                    "customer": "cus_cancel_1",
                    "status": "canceled",
                }
            },
        }
    )
    assert client.post("/webhooks/stripe", content=raw_del, headers={"Stripe-Signature": sig_del}).status_code == 200
    tenant = client.get("/tenants/tenant_cancel_flow").json()
    assert tenant["plan_slug"] == "free"
    assert tenant["subscription_status"] == "canceled"
