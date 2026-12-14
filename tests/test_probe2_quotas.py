"""Acceptance Probe 2: Exact quota boundaries (429 Too Many Requests & 402 Payment Required)."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.billing import UsageEvent
from app.services.meter_service import current_billing_period
from tests.conftest import sign_stripe_webhook


def _create_tenant(client: TestClient, tenant_id: str) -> None:
    resp = client.post(
        "/tenants",
        json={"id": tenant_id, "name": f"Org {tenant_id}", "email": f"{tenant_id}@example.com"},
    )
    assert resp.status_code == 201


def test_probe2_api_call_exact_boundary_999_1000_1001(
    client: TestClient,
    db_session: Session,
) -> None:
    """At 999/1000 calls, call #1000 succeeds; call #1001 returns 429 with Retry-After."""
    _create_tenant(client, "tenant_quota_calls")

    # Seed 999 prior API calls cleanly in current period
    db_session.add(
        UsageEvent(
            tenant_id="tenant_quota_calls",
            idempotency_key="bulk-seed-999",
            request_hash="seedhash",
            event_type="generate",
            api_calls=999,
            input_tokens=999,
            cached_input_tokens=0,
            output_tokens=0,
            reasoning_tokens=0,
            total_tokens=999,
            cost_nano_usd=999 * 10_000_000 + 999 * 500,
            billing_period=current_billing_period(),
        )
    )
    db_session.commit()

    # Call #1000: 999 + 1 == 1000 <= 1000 -> MUST succeed
    call_1000 = client.post(
        "/generate",
        json={"input_tokens": 1, "output_tokens": 0},
        headers={"X-Tenant-ID": "tenant_quota_calls", "Idempotency-Key": "call-1000"},
    )
    assert call_1000.status_code == 200
    assert call_1000.json()["quota"]["api_calls_used"] == 1_000

    # Call #1001: 1000 + 1 == 1001 > 1000 -> MUST fail with 429
    call_1001 = client.post(
        "/generate",
        json={"input_tokens": 1, "output_tokens": 0},
        headers={"X-Tenant-ID": "tenant_quota_calls", "Idempotency-Key": "call-1001"},
    )
    assert call_1001.status_code == 429
    assert "Retry-After" in call_1001.headers
    body = call_1001.json()
    assert body["error"] == "quota_exceeded"
    assert body["metric"] == "api_calls"
    assert body["used"] == 1_000
    assert body["limit"] == 1_000

    # Verify rejected request did not increment usage
    usage = client.get("/usage", params={"tenant_id": "tenant_quota_calls"})
    assert usage.json()["used"]["api_calls"] == 1_000


def test_probe2_ai_token_exact_boundary_returns_429(client: TestClient) -> None:
    """Free plan allows 100,000 tokens; hitting 100,000 succeeds and 100,001 returns 429."""
    _create_tenant(client, "tenant_quota_tokens")

    ok_resp = client.post(
        "/generate",
        json={"input_tokens": 60_000, "cached_input_tokens": 20_000, "output_tokens": 15_000, "reasoning_tokens": 5_000},
        headers={"X-Tenant-ID": "tenant_quota_tokens", "Idempotency-Key": "tokens-100k"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["quota"]["ai_tokens_used"] == 100_000

    over_resp = client.post(
        "/generate",
        json={"input_tokens": 1, "output_tokens": 0},
        headers={"X-Tenant-ID": "tenant_quota_tokens", "Idempotency-Key": "tokens-over"},
    )
    assert over_resp.status_code == 429
    assert over_resp.json()["metric"] == "ai_tokens"
    assert over_resp.json()["used"] == 100_000
    assert over_resp.json()["limit"] == 100_000


def test_probe2_delinquent_subscription_returns_402_payment_required(client: TestClient) -> None:
    """Lapsed/past_due subscriptions return 402 Payment Required distinct from 429."""
    _create_tenant(client, "tenant_past_due")

    raw, sig = sign_stripe_webhook(
        {
            "id": "evt_past_due_001",
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_past_due_1",
                    "object": "subscription",
                    "customer": "cus_past_due_1",
                    "status": "past_due",
                    "metadata": {"tenant_id": "tenant_past_due"},
                }
            },
        }
    )
    wh_resp = client.post("/webhooks/stripe", content=raw, headers={"Stripe-Signature": sig})
    assert wh_resp.status_code == 200

    gen_resp = client.post(
        "/generate",
        json={"input_tokens": 10, "output_tokens": 10},
        headers={"X-Tenant-ID": "tenant_past_due", "Idempotency-Key": "call-while-past-due"},
    )
    assert gen_resp.status_code == 402
    assert gen_resp.json()["error"] == "payment_required"
    assert gen_resp.json()["subscription_status"] == "past_due"
