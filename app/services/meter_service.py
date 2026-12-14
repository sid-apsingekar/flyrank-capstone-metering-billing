"""Idempotent usage metering, boundary quota enforcement, and integer cost calculation."""

from datetime import datetime, timezone
import hashlib
import json

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.pricing import calculate_usage_cost
from app.repositories import tenant_repo, usage_repo
from app.schemas.billing import (
    CostSummary,
    GenerateRequest,
    GenerateResponse,
    QuotaSnapshot,
    UsageBreakdown,
)
from app.services.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PaymentRequiredError,
    QuotaExceededError,
)

DELINQUENT_STATUSES = frozenset({"past_due", "unpaid", "incomplete", "incomplete_expired"})


def current_billing_period(now: datetime | None = None) -> str:
    """Return UTC billing period string formatted as YYYY-MM."""
    ts = now or datetime.now(timezone.utc)
    return ts.strftime("%Y-%m")


def seconds_until_period_reset(now: datetime | None = None) -> int:
    """Return whole seconds remaining in the current UTC calendar month."""
    ts = now or datetime.now(timezone.utc)
    if ts.month == 12:
        next_month = ts.replace(year=ts.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        next_month = ts.replace(month=ts.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return max(60, int((next_month - ts).total_seconds()))


def compute_request_hash(tenant_id: str, request: GenerateRequest) -> str:
    """Deterministic SHA-256 fingerprint of a billable request payload."""
    canonical = json.dumps(
        {
            "tenant_id": tenant_id,
            "prompt": request.prompt,
            "input_tokens": request.input_tokens,
            "cached_input_tokens": request.cached_input_tokens,
            "output_tokens": request.output_tokens,
            "reasoning_tokens": request.reasoning_tokens,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_generate_usage(
    db: Session,
    *,
    tenant_id: str,
    idempotency_key: str,
    request: GenerateRequest,
    billing_period: str | None = None,
) -> tuple[int, dict, bool]:
    """Execute quota check, cost math, and idempotent usage recording atomically.

    Returns (status_code, response_dict, is_idempotent_replay).
    """
    cleaned_key = idempotency_key.strip()
    if not cleaned_key:
        raise BadRequestError("Missing or empty Idempotency-Key header.", error_code="missing_idempotency_key")

    request_hash = compute_request_hash(tenant_id, request)

    # Fast path: idempotent replay before touching quota or creating events.
    existing = usage_repo.get_idempotency_record(db, tenant_id, cleaned_key)
    if existing is not None:
        if existing.request_hash != request_hash:
            raise ConflictError(
                "Idempotency-Key was already used with a different request payload.",
                error_code="idempotency_payload_mismatch",
            )
        return existing.status_code, json.loads(existing.response_body), True

    tenant = tenant_repo.get_tenant(db, tenant_id, for_update=True)
    if tenant is None:
        raise NotFoundError(f"Tenant '{tenant_id}' not found.")

    plan = tenant_repo.get_plan(db, tenant.plan_slug)
    if plan is None:
        raise NotFoundError(f"Plan '{tenant.plan_slug}' not configured.")

    # Delinquent / unpaid subscriptions fail fast with 402 Payment Required.
    if tenant.subscription_status in DELINQUENT_STATUSES:
        raise PaymentRequiredError(
            f"Subscription status is '{tenant.subscription_status}'. "
            "Please update payment method or upgrade via POST /billing/checkout.",
            plan=plan.slug,
            subscription_status=tenant.subscription_status,
        )

    period = billing_period or current_billing_period()
    requested_api_calls = 1
    requested_tokens = (
        request.input_tokens
        + request.cached_input_tokens
        + request.output_tokens
        + request.reasoning_tokens
    )

    totals = usage_repo.get_monthly_totals(db, tenant_id, period)

    # Enforce quotas BEFORE allowing the action (exact boundary honesty).
    if totals.api_calls + requested_api_calls > plan.api_calls_limit:
        raise QuotaExceededError(
            metric="api_calls",
            plan=plan.slug,
            used=totals.api_calls,
            requested=requested_api_calls,
            limit=plan.api_calls_limit,
            retry_after_seconds=seconds_until_period_reset(),
        )

    if totals.total_tokens + requested_tokens > plan.ai_tokens_limit:
        raise QuotaExceededError(
            metric="ai_tokens",
            plan=plan.slug,
            used=totals.total_tokens,
            requested=requested_tokens,
            limit=plan.ai_tokens_limit,
            retry_after_seconds=seconds_until_period_reset(),
        )

    cost = calculate_usage_cost(
        api_calls=requested_api_calls,
        input_tokens=request.input_tokens,
        cached_input_tokens=request.cached_input_tokens,
        output_tokens=request.output_tokens,
        reasoning_tokens=request.reasoning_tokens,
    )

    try:
        event = usage_repo.create_usage_event(
            db,
            tenant_id=tenant_id,
            idempotency_key=cleaned_key,
            request_hash=request_hash,
            event_type="generate",
            api_calls=requested_api_calls,
            input_tokens=request.input_tokens,
            cached_input_tokens=request.cached_input_tokens,
            output_tokens=request.output_tokens,
            reasoning_tokens=request.reasoning_tokens,
            total_tokens=requested_tokens,
            cost_nano_usd=cost.total_nano_usd,
            billing_period=period,
        )

        response_model = GenerateResponse(
            event_id=event.id,
            tenant_id=tenant_id,
            idempotency_key=cleaned_key,
            billing_period=period,
            usage=UsageBreakdown(
                api_calls=requested_api_calls,
                input_tokens=request.input_tokens,
                cached_input_tokens=request.cached_input_tokens,
                output_tokens=request.output_tokens,
                reasoning_tokens=request.reasoning_tokens,
                total_tokens=requested_tokens,
            ),
            cost=CostSummary(
                nano_usd=cost.total_nano_usd,
                cents=cost.total_cents,
                usd=cost.total_usd,
            ),
            quota=QuotaSnapshot(
                plan=plan.slug,
                api_calls_used=totals.api_calls + requested_api_calls,
                api_calls_limit=plan.api_calls_limit,
                ai_tokens_used=totals.total_tokens + requested_tokens,
                ai_tokens_limit=plan.ai_tokens_limit,
            ),
            simulated_response=(
                f"Simulated AI response for {tenant_id} ({requested_tokens} tokens metered)."
            ),
        )
        payload = response_model.model_dump(mode="json")

        usage_repo.create_idempotency_record(
            db,
            tenant_id=tenant_id,
            idempotency_key=cleaned_key,
            request_hash=request_hash,
            status_code=200,
            response_body=json.dumps(payload, separators=(",", ":")),
            usage_event_id=event.id,
        )
        db.commit()
        return 200, payload, False
    except IntegrityError:
        # Handle concurrent retry race cleanly by returning the committed record.
        db.rollback()
        committed = usage_repo.get_idempotency_record(db, tenant_id, cleaned_key)
        if committed is None:
            raise
        if committed.request_hash != request_hash:
            raise ConflictError(
                "Idempotency-Key was already used with a different request payload.",
                error_code="idempotency_payload_mismatch",
            )
        return committed.status_code, json.loads(committed.response_body), True
