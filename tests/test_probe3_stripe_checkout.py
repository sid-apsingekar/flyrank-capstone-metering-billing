"""Acceptance Probe 3: Stripe test-mode Checkout flow upgrades Free -> Pro via webhook."""

from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from app.core.config import Settings
from tests.conftest import sign_stripe_webhook


def test_probe3_checkout_and_webhook_upgrade_free_to_pro(client: TestClient) -> None:
    """Create Checkout Session in test mode, then flip tenant Free -> Pro via signed webhook."""
    create_resp = client.post(
        "/tenants",
        json={"id": "tenant_upgrade", "name": "Upgrade Corp", "email": "billing@upgrade.example.com"},
    )
    assert create_resp.status_code == 201
    assert create_resp.json()["plan_slug"] == "free"

    with (
        patch("stripe.Customer.create", return_value={"id": "cus_test_upgrade_123"}) as mock_cust,
        patch(
            "stripe.checkout.Session.create",
            return_value={
                "id": "cs_test_upgrade_123",
                "url": "https://checkout.stripe.com/c/pay/cs_test_upgrade_123",
            },
        ) as mock_sess,
    ):
        checkout_resp = client.post(
            "/billing/checkout",
            json={"tenant_id": "tenant_upgrade", "plan_slug": "pro"},
        )

    assert checkout_resp.status_code == 200
    data = checkout_resp.json()
    assert data["session_id"] == "cs_test_upgrade_123"
    assert data["checkout_url"].startswith("https://checkout.stripe.com/")
    mock_cust.assert_called_once()
    mock_sess.assert_called_once()
    assert mock_sess.call_args.kwargs["mode"] == "subscription"
    assert mock_sess.call_args.kwargs["client_reference_id"] == "tenant_upgrade"

    # Simulate Stripe delivering checkout.session.completed webhook
    raw, sig = sign_stripe_webhook(
        {
            "id": "evt_checkout_done_001",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_upgrade_123",
                    "object": "checkout.session",
                    "client_reference_id": "tenant_upgrade",
                    "customer": "cus_test_upgrade_123",
                    "subscription": "sub_test_upgrade_123",
                    "metadata": {"tenant_id": "tenant_upgrade", "plan_slug": "pro"},
                }
            },
        }
    )
    wh_resp = client.post("/webhooks/stripe", content=raw, headers={"Stripe-Signature": sig})
    assert wh_resp.status_code == 200
    assert wh_resp.json()["duplicate"] is False

    # GET /usage must immediately show Pro limits
    usage_resp = client.get("/usage", params={"tenant_id": "tenant_upgrade"})
    assert usage_resp.status_code == 200
    usage = usage_resp.json()
    assert usage["plan"] == "pro"
    assert usage["subscription_status"] == "active"
    assert usage["limit"]["api_calls"] == 50_000
    assert usage["limit"]["ai_tokens"] == 5_000_000


def test_live_stripe_keys_are_rejected_by_settings() -> None:
    """Guardrail ensures live Stripe secret keys can never be loaded."""
    with pytest.raises(ValidationError, match="Live Stripe keys are forbidden"):
        Settings(stripe_secret_key="sk_live_not_allowed")
