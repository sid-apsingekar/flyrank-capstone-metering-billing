"""Repository for tenant-scoped usage events, idempotency records, and monthly totals."""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.billing import IdempotencyRecord, UsageEvent


@dataclass(frozen=True)
class MonthlyUsageTotals:
    """Aggregated monthly usage and cost sums for a single tenant."""

    api_calls: int
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    total_tokens: int
    cost_nano_usd: int


def get_idempotency_record(
    db: Session,
    tenant_id: str,
    idempotency_key: str,
) -> IdempotencyRecord | None:
    """Look up an idempotency record scoped to a single tenant."""
    stmt = select(IdempotencyRecord).where(
        IdempotencyRecord.tenant_id == tenant_id,
        IdempotencyRecord.idempotency_key == idempotency_key,
    )
    return db.scalar(stmt)


def get_monthly_totals(
    db: Session,
    tenant_id: str,
    billing_period: str,
) -> MonthlyUsageTotals:
    """Compute real-time monthly aggregates strictly scoped to one tenant."""
    stmt = select(
        func.coalesce(func.sum(UsageEvent.api_calls), 0),
        func.coalesce(func.sum(UsageEvent.input_tokens), 0),
        func.coalesce(func.sum(UsageEvent.cached_input_tokens), 0),
        func.coalesce(func.sum(UsageEvent.output_tokens), 0),
        func.coalesce(func.sum(UsageEvent.reasoning_tokens), 0),
        func.coalesce(func.sum(UsageEvent.total_tokens), 0),
        func.coalesce(func.sum(UsageEvent.cost_nano_usd), 0),
    ).where(
        UsageEvent.tenant_id == tenant_id,
        UsageEvent.billing_period == billing_period,
    )
    row = db.execute(stmt).one()
    return MonthlyUsageTotals(
        api_calls=int(row[0]),
        input_tokens=int(row[1]),
        cached_input_tokens=int(row[2]),
        output_tokens=int(row[3]),
        reasoning_tokens=int(row[4]),
        total_tokens=int(row[5]),
        cost_nano_usd=int(row[6]),
    )


def create_usage_event(
    db: Session,
    *,
    tenant_id: str,
    idempotency_key: str,
    request_hash: str,
    event_type: str,
    api_calls: int,
    input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
    reasoning_tokens: int,
    total_tokens: int,
    cost_nano_usd: int,
    billing_period: str,
) -> UsageEvent:
    """Stage a new usage event and flush to populate its ID."""
    event = UsageEvent(
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        event_type=event_type,
        api_calls=api_calls,
        input_tokens=input_tokens,
        cached_input_tokens=cached_input_tokens,
        output_tokens=output_tokens,
        reasoning_tokens=reasoning_tokens,
        total_tokens=total_tokens,
        cost_nano_usd=cost_nano_usd,
        billing_period=billing_period,
    )
    db.add(event)
    db.flush()
    return event


def create_idempotency_record(
    db: Session,
    *,
    tenant_id: str,
    idempotency_key: str,
    request_hash: str,
    status_code: int,
    response_body: str,
    usage_event_id: int | None,
) -> IdempotencyRecord:
    """Stage an idempotency record in the current transaction."""
    record = IdempotencyRecord(
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        status_code=status_code,
        response_body=response_body,
        usage_event_id=usage_event_id,
    )
    db.add(record)
    return record
