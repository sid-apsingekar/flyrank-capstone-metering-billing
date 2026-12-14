"""Stripe test-mode Checkout and signature-verified, idempotent webhook handler."""

import logging
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
import stripe

from app.core.config import Settings
from app.models.billing import Tenant
from app.repositories import tenant_repo, webhook_repo
from app.schemas.billing import CheckoutResponse, WebhookAckResponse
from app.services.exceptions import BadRequestError, NotFoundError, ServiceUnavailableError

logger = logging.getLogger(__name__)


def _require_stripe_api_key(settings: Settings) -> str:
    """Validate that a Stripe test-mode secret key and price ID are configured."""
    key = settings.stripe_secret_key.strip()
    if not key or "your_test_secret_key" in key:
        raise ServiceUnavailableError(
            "Stripe test-mode credentials are not configured. "
            "Set STRIPE_SECRET_KEY (sk_test_...) and STRIPE_PRO_PRICE_ID in .env."
        )
    if key.startswith("sk_live_") or key.startswith("rk_live_"):
        raise BadRequestError("Live Stripe keys are forbidden; use Stripe test mode only.")
    if not settings.stripe_pro_price_id.strip() or "your_pro_plan_test_price_id" in settings.stripe_pro_price_id:
        raise ServiceUnavailableError(
            "STRIPE_PRO_PRICE_ID is not configured in .env."
        )
    return key


def create_pro_checkout_session(
    db: Session,
    *,
    tenant_id: str,
    settings: Settings,
) -> CheckoutResponse:
    """Create a Stripe Checkout Session in test mode to upgrade a tenant to Pro."""
    api_key = _require_stripe_api_key(settings)

    tenant = tenant_repo.get_tenant(db, tenant_id)
    if tenant is None:
        raise NotFoundError(f"Tenant '{tenant_id}' not found.")

    stripe_customer_id = tenant.stripe_customer_id
    if not stripe_customer_id:
        customer = stripe.Customer.create(
            email=tenant.email,
            name=tenant.name,
            metadata={"tenant_id": tenant.id},
            api_key=api_key,
        )
        stripe_customer_id = customer["id"]
        tenant_repo.update_tenant_subscription(
            db,
            tenant,
            stripe_customer_id=stripe_customer_id,
        )
        db.commit()

    session = stripe.checkout.Session.create(
        mode="subscription",
        customer=stripe_customer_id,
        line_items=[{"price": settings.stripe_pro_price_id, "quantity": 1}],
        client_reference_id=tenant.id,
        metadata={"tenant_id": tenant.id, "plan_slug": "pro"},
        subscription_data={"metadata": {"tenant_id": tenant.id}},
        success_url=settings.stripe_success_url,
        cancel_url=settings.stripe_cancel_url,
        api_key=api_key,
    )

    return CheckoutResponse(
        tenant_id=tenant.id,
        plan_slug="pro",
        session_id=session["id"],
        checkout_url=session["url"],
    )


def _resolve_tenant_from_event(db: Session, obj: dict[str, Any]) -> Tenant | None:
    """Resolve tenant by explicit reference/metadata first, then Stripe IDs."""
    metadata = obj.get("metadata") or {}
    candidate_ids = [
        obj.get("client_reference_id"),
        metadata.get("tenant_id"),
    ]
    for tid in candidate_ids:
        if isinstance(tid, str) and tid:
            tenant = tenant_repo.get_tenant(db, tid)
            if tenant is not None:
                return tenant

    subscription_id = obj.get("subscription") or (
        obj.get("id") if str(obj.get("object", "")).startswith("subscription") else None
    )
    if isinstance(subscription_id, str) and subscription_id:
        tenant = tenant_repo.get_tenant_by_stripe_subscription(db, subscription_id)
        if tenant is not None:
            return tenant

    customer_id = obj.get("customer")
    if isinstance(customer_id, str) and customer_id:
        return tenant_repo.get_tenant_by_stripe_customer(db, customer_id)

    return None


def handle_stripe_webhook(
    db: Session,
    *,
    raw_payload: bytes,
    sig_header: str | None,
    settings: Settings,
) -> WebhookAckResponse:
    """Verify Stripe signature, deduplicate event ID, and sync tenant plan/status."""
    webhook_secret = settings.stripe_webhook_secret.strip()
    if not webhook_secret or "your_webhook_signing_secret" in webhook_secret:
        raise ServiceUnavailableError(
            "STRIPE_WEBHOOK_SECRET is not configured in .env."
        )

    if not sig_header:
        raise BadRequestError("Missing Stripe-Signature header.", error_code="missing_signature")

    try:
        event = stripe.Webhook.construct_event(
            payload=raw_payload,
            sig_header=sig_header,
            secret=webhook_secret,
        )
    except (ValueError, stripe.SignatureVerificationError) as exc:
        logger.warning("Rejected invalid Stripe webhook signature: %s", type(exc).__name__)
        raise BadRequestError(
            "Invalid Stripe webhook signature or payload.",
            error_code="invalid_webhook_signature",
        ) from exc

    event_id: str = event["id"]
    event_type: str = event["type"]

    # Idempotency check: replay of an already-processed Stripe event is a safe no-op.
    if webhook_repo.get_processed_event(db, event_id) is not None:
        logger.info("Duplicate Stripe webhook %s (%s) ignored.", event_id, event_type)
        return WebhookAckResponse(
            received=True,
            event_id=event_id,
            event_type=event_type,
            duplicate=True,
        )

    data_object: dict[str, Any] = event["data"]["object"]
    tenant = _resolve_tenant_from_event(db, data_object)

    if tenant is not None:
        if event_type == "checkout.session.completed":
            tenant_repo.update_tenant_subscription(
                db,
                tenant,
                plan_slug="pro",
                subscription_status="active",
                stripe_customer_id=data_object.get("customer") or tenant.stripe_customer_id,
                stripe_subscription_id=data_object.get("subscription") or tenant.stripe_subscription_id,
            )
            logger.info("Upgraded tenant %s to pro via checkout.session.completed.", tenant.id)

        elif event_type == "customer.subscription.updated":
            sub_status = str(data_object.get("status", "active"))
            new_plan = "free" if sub_status == "canceled" else "pro"
            tenant_repo.update_tenant_subscription(
                db,
                tenant,
                plan_slug=new_plan,
                subscription_status=sub_status,
                stripe_customer_id=data_object.get("customer") or tenant.stripe_customer_id,
                stripe_subscription_id=data_object.get("id") or tenant.stripe_subscription_id,
            )
            logger.info(
                "Updated tenant %s subscription: plan=%s status=%s",
                tenant.id,
                new_plan,
                sub_status,
            )

        elif event_type == "customer.subscription.deleted":
            tenant_repo.update_tenant_subscription(
                db,
                tenant,
                plan_slug="free",
                subscription_status="canceled",
            )
            tenant.stripe_subscription_id = None
            logger.info("Downgraded tenant %s to free via customer.subscription.deleted.", tenant.id)
    else:
        logger.warning(
            "No matching tenant for Stripe event %s (%s); recording for deduplication.",
            event_id,
            event_type,
        )

    try:
        webhook_repo.record_processed_event(
            db,
            stripe_event_id=event_id,
            event_type=event_type,
            tenant_id=tenant.id if tenant else None,
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        return WebhookAckResponse(
            received=True,
            event_id=event_id,
            event_type=event_type,
            duplicate=True,
        )

    return WebhookAckResponse(
        received=True,
        event_id=event_id,
        event_type=event_type,
        duplicate=False,
    )
