"""Monthly usage and integer cost rollup service."""

from sqlalchemy.orm import Session

from app.core.pricing import calculate_usage_cost
from app.repositories import tenant_repo, usage_repo
from app.schemas.billing import (
    CostBreakdownNano,
    TokensBreakdown,
    UsageCostDetail,
    UsageRollupResponse,
    UsageUsedLimit,
)
from app.services.exceptions import NotFoundError
from app.services.meter_service import current_billing_period


def get_tenant_usage_rollup(
    db: Session,
    *,
    tenant_id: str,
    billing_period: str | None = None,
) -> UsageRollupResponse:
    """Aggregate monthly usage, remaining quota, and exact integer costs for a tenant."""
    tenant = tenant_repo.get_tenant(db, tenant_id)
    if tenant is None:
        raise NotFoundError(f"Tenant '{tenant_id}' not found.")

    plan = tenant_repo.get_plan(db, tenant.plan_slug)
    if plan is None:
        raise NotFoundError(f"Plan '{tenant.plan_slug}' not configured.")

    period = billing_period or current_billing_period()
    totals = usage_repo.get_monthly_totals(db, tenant_id, period)

    cost = calculate_usage_cost(
        api_calls=totals.api_calls,
        input_tokens=totals.input_tokens,
        cached_input_tokens=totals.cached_input_tokens,
        output_tokens=totals.output_tokens,
        reasoning_tokens=totals.reasoning_tokens,
    )

    return UsageRollupResponse(
        tenant_id=tenant.id,
        plan=plan.slug,
        subscription_status=tenant.subscription_status,
        billing_period=period,
        used=UsageUsedLimit(
            api_calls=totals.api_calls,
            ai_tokens=totals.total_tokens,
        ),
        limit=UsageUsedLimit(
            api_calls=plan.api_calls_limit,
            ai_tokens=plan.ai_tokens_limit,
        ),
        remaining=UsageUsedLimit(
            api_calls=max(0, plan.api_calls_limit - totals.api_calls),
            ai_tokens=max(0, plan.ai_tokens_limit - totals.total_tokens),
        ),
        tokens_breakdown=TokensBreakdown(
            input_tokens=totals.input_tokens,
            cached_input_tokens=totals.cached_input_tokens,
            output_tokens=totals.output_tokens,
            reasoning_tokens=totals.reasoning_tokens,
        ),
        cost=UsageCostDetail(
            total_nano_usd=cost.total_nano_usd,
            total_cents=cost.total_cents,
            total_usd=cost.total_usd,
            breakdown_nano_usd=CostBreakdownNano(
                api_calls=cost.api_calls_nano_usd,
                input_tokens=cost.input_tokens_nano_usd,
                cached_input_tokens=cost.cached_input_tokens_nano_usd,
                output_tokens=cost.output_tokens_nano_usd,
                reasoning_tokens=cost.reasoning_tokens_nano_usd,
            ),
        ),
    )
