"""HTTP routes for metering, quotas, usage rollups, Stripe Checkout, webhooks, and jobs."""

import re
import uuid

from fastapi import APIRouter, Body, Depends, Header, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.dependencies import get_usage_tenant_id, require_idempotency_key, resolve_tenant_id
from app.core.config import Settings, get_settings
from app.core.pricing import (
    API_CALL_NANO_USD,
    CACHED_INPUT_TOKEN_NANO_USD,
    INPUT_TOKEN_NANO_USD,
    OUTPUT_TOKEN_NANO_USD,
    REASONING_TOKEN_NANO_USD,
)
from app.db.session import get_db, get_session_factory
from app.jobs.rollup_job import run_rollup_job_with_retries
from app.repositories import tenant_repo
from app.schemas.billing import (
    CheckoutRequest,
    CheckoutResponse,
    GenerateRequest,
    GenerateResponse,
    PlanResponse,
    PlansAndPricingResponse,
    PricingRatesResponse,
    RollupJobTriggerResponse,
    TenantCreateRequest,
    TenantResponse,
    UsageRollupResponse,
    WebhookAckResponse,
)
from app.services import meter_service, stripe_service, usage_service
from app.services.exceptions import BadRequestError, ConflictError, NotFoundError

router = APIRouter()

_BILLING_PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


@router.get("/health")
def health_check(db: Session = Depends(get_db)) -> dict[str, str]:
    """Verify API and database connectivity."""
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "connected"}


@router.get("/plans", response_model=PlansAndPricingResponse)
def list_plans(db: Session = Depends(get_db)) -> PlansAndPricingResponse:
    """Return configured Free/Pro quotas and pinned integer pricing rates."""
    plans = tenant_repo.list_plans(db)
    db.commit()
    return PlansAndPricingResponse(
        plans=[
            PlanResponse(
                slug=p.slug,
                name=p.name,
                api_calls_limit=p.api_calls_limit,
                ai_tokens_limit=p.ai_tokens_limit,
                monthly_price_cents=p.monthly_price_cents,
            )
            for p in plans
        ],
        pricing_rates=PricingRatesResponse(
            api_call_nano_usd=API_CALL_NANO_USD,
            input_token_nano_usd=INPUT_TOKEN_NANO_USD,
            cached_input_token_nano_usd=CACHED_INPUT_TOKEN_NANO_USD,
            output_token_nano_usd=OUTPUT_TOKEN_NANO_USD,
            reasoning_token_nano_usd=REASONING_TOKEN_NANO_USD,
        ),
    )


@router.post("/tenants", response_model=TenantResponse, status_code=201)
def create_tenant(
    payload: TenantCreateRequest,
    db: Session = Depends(get_db),
) -> TenantResponse:
    """Create a new tenant starting on the Free plan."""
    tenant_id = payload.id or f"tenant_{uuid.uuid4().hex[:12]}"
    if tenant_repo.get_tenant(db, tenant_id) is not None:
        raise ConflictError(f"Tenant '{tenant_id}' already exists.", error_code="tenant_exists")

    tenant = tenant_repo.create_tenant(
        db,
        tenant_id=tenant_id,
        name=payload.name.strip(),
        email=payload.email.strip(),
    )
    return TenantResponse(
        id=tenant.id,
        name=tenant.name,
        email=tenant.email,
        plan_slug=tenant.plan_slug,
        subscription_status=tenant.subscription_status,
        stripe_customer_id=tenant.stripe_customer_id,
        stripe_subscription_id=tenant.stripe_subscription_id,
        created_at=tenant.created_at,
        updated_at=tenant.updated_at,
    )


@router.get("/tenants/{tenant_id}", response_model=TenantResponse)
def get_tenant(tenant_id: str, db: Session = Depends(get_db)) -> TenantResponse:
    """Inspect a tenant's plan and subscription status."""
    tenant = tenant_repo.get_tenant(db, tenant_id)
    if tenant is None:
        raise NotFoundError(f"Tenant '{tenant_id}' not found.")
    return TenantResponse(
        id=tenant.id,
        name=tenant.name,
        email=tenant.email,
        plan_slug=tenant.plan_slug,
        subscription_status=tenant.subscription_status,
        stripe_customer_id=tenant.stripe_customer_id,
        stripe_subscription_id=tenant.stripe_subscription_id,
        created_at=tenant.created_at,
        updated_at=tenant.updated_at,
    )


@router.post("/generate", response_model=GenerateResponse)
def generate(
    payload: GenerateRequest = Body(default_factory=GenerateRequest),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
    idempotency_key: str = Depends(require_idempotency_key),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Dummy billable endpoint: checks quota, meters 1 API call + AI tokens idempotently."""
    tenant_id = resolve_tenant_id(payload.tenant_id, x_tenant_id)
    status_code, body, is_replay = meter_service.record_generate_usage(
        db,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        request=payload,
    )
    headers = {"X-Idempotent-Replay": "true"} if is_replay else {}
    return JSONResponse(status_code=status_code, content=body, headers=headers)


@router.get("/usage", response_model=UsageRollupResponse)
def get_usage(
    tenant_id: str = Depends(get_usage_tenant_id),
    billing_period: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> UsageRollupResponse:
    """Return monthly usage, quota limits, and integer cost rollup for one tenant."""
    if billing_period is not None and not _BILLING_PERIOD_RE.match(billing_period):
        raise BadRequestError(
            "Invalid billing_period format; expected YYYY-MM.",
            error_code="invalid_billing_period",
        )
    return usage_service.get_tenant_usage_rollup(
        db,
        tenant_id=tenant_id,
        billing_period=billing_period,
    )


@router.post("/billing/checkout", response_model=CheckoutResponse)
def create_checkout(
    payload: CheckoutRequest = Body(default_factory=CheckoutRequest),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CheckoutResponse:
    """Create a Stripe test-mode Checkout Session to upgrade a tenant to Pro."""
    tenant_id = resolve_tenant_id(payload.tenant_id, x_tenant_id)
    return stripe_service.create_pro_checkout_session(
        db,
        tenant_id=tenant_id,
        settings=settings,
    )


@router.get("/billing/success")
def billing_success(session_id: str | None = Query(default=None)) -> dict[str, str | None]:
    """Local landing endpoint after Stripe Checkout completion."""
    return {
        "status": "checkout_completed",
        "session_id": session_id,
        "message": "Stripe Checkout succeeded. Plan activation is synced via verified webhook.",
    }


@router.get("/billing/cancel")
def billing_cancel() -> dict[str, str]:
    """Local landing endpoint if Stripe Checkout is canceled."""
    return {
        "status": "checkout_canceled",
        "message": "Stripe Checkout was canceled; tenant remains on current plan.",
    }


@router.post("/webhooks/stripe", response_model=WebhookAckResponse)
async def stripe_webhook(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WebhookAckResponse:
    """Ingest Stripe webhooks with raw-body signature verification and deduplication."""
    raw_payload = await request.body()
    sig_header = request.headers.get("stripe-signature")
    return stripe_service.handle_stripe_webhook(
        db,
        raw_payload=raw_payload,
        sig_header=sig_header,
        settings=settings,
    )


@router.post("/jobs/rollup", response_model=RollupJobTriggerResponse)
def trigger_rollup_job(
    billing_period: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
) -> RollupJobTriggerResponse:
    """Trigger the background monthly rollup & alert job synchronously for inspection."""
    if billing_period is not None and not _BILLING_PERIOD_RE.match(billing_period):
        raise BadRequestError(
            "Invalid billing_period format; expected YYYY-MM.",
            error_code="invalid_billing_period",
        )
    status, attempt, processed, alerts_emitted = run_rollup_job_with_retries(
        get_session_factory(),
        max_retries=settings.rollup_job_max_retries,
        backoff_seconds=0.1,
        billing_period=billing_period,
        alert_webhook_url=settings.alert_webhook_url,
    )
    return RollupJobTriggerResponse(
        status=status,
        attempt=attempt,
        records_processed=processed,
        alerts_emitted=alerts_emitted,
    )
