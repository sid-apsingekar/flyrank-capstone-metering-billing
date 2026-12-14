"""Repository for deduplicating verified Stripe webhook events."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.billing import ProcessedWebhookEvent


def get_processed_event(db: Session, stripe_event_id: str) -> ProcessedWebhookEvent | None:
    """Return existing processed webhook event if already handled."""
    return db.scalar(
        select(ProcessedWebhookEvent).where(
            ProcessedWebhookEvent.stripe_event_id == stripe_event_id
        )
    )


def record_processed_event(
    db: Session,
    *,
    stripe_event_id: str,
    event_type: str,
    tenant_id: str | None,
) -> ProcessedWebhookEvent:
    """Persist processed Stripe event ID inside the webhook transaction."""
    record = ProcessedWebhookEvent(
        stripe_event_id=stripe_event_id,
        event_type=event_type,
        tenant_id=tenant_id,
    )
    db.add(record)
    return record
