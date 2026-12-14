"""Strict Pydantic v2 schemas for API boundary validation."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    """Base schema rejecting unexpected fields at the API boundary."""

    model_config = ConfigDict(extra="forbid")


class TenantCreateRequest(StrictModel):
    """Create a new isolated tenant starting on the Free plan."""

    id: str | None = Field(default=None, min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(..., min_length=1, max_length=128)
    email: str = Field(..., min_length=3, max_length=255)

    @field_validator("email")
    @classmethod
    def validate_email_shape(cls, value: str) -> str:
        cleaned = value.strip()
        if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
            raise ValueError("Invalid email address format.")
        return cleaned


class TenantResponse(BaseModel):
    """Public tenant representation."""

    id: str
    name: str
    email: str
    plan_slug: str
    subscription_status: str
    stripe_customer_id: str | None = None
    stripe_subscription_id: str | None = None
    created_at: datetime
    updated_at: datetime


class PlanResponse(BaseModel):
    """Subscription plan and quota definition."""

    slug: str
    name: str
    api_calls_limit: int
    ai_tokens_limit: int
    monthly_price_cents: int


class PricingRatesResponse(BaseModel):
    """Pinned integer pricing rates in nano-USD."""

    unit: str = "nano_usd (1 USD = 1,000,000,000 nano_usd)"
    api_call_nano_usd: int
    input_token_nano_usd: int
    cached_input_token_nano_usd: int
    output_token_nano_usd: int
    reasoning_token_nano_usd: int


class PlansAndPricingResponse(BaseModel):
    """Combined plans and pinned pricing constants endpoint response."""

    plans: list[PlanResponse]
    pricing_rates: PricingRatesResponse


class GenerateRequest(StrictModel):
    """Dummy billable endpoint payload simulating API call + AI token usage."""

    tenant_id: str | None = Field(default=None, min_length=1, max_length=64)
    prompt: str = Field(default="Simulated prompt", min_length=1, max_length=10_000)
    input_tokens: int = Field(default=100, ge=0, le=10_000_000)
    cached_input_tokens: int = Field(default=0, ge=0, le=10_000_000)
    output_tokens: int = Field(default=50, ge=0, le=10_000_000)
    reasoning_tokens: int = Field(default=0, ge=0, le=10_000_000)


class UsageBreakdown(BaseModel):
    """Token and call quantities metered for a single event."""

    api_calls: int
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    total_tokens: int


class CostSummary(BaseModel):
    """Integer-derived cost representation."""

    nano_usd: int
    cents: int
    usd: str


class QuotaSnapshot(BaseModel):
    """Tenant's quota usage after a metered call."""

    plan: str
    api_calls_used: int
    api_calls_limit: int
    ai_tokens_used: int
    ai_tokens_limit: int


class GenerateResponse(BaseModel):
    """Response returned by POST /generate and mirrored on idempotent retries."""

    event_id: int
    tenant_id: str
    idempotency_key: str
    billing_period: str
    usage: UsageBreakdown
    cost: CostSummary
    quota: QuotaSnapshot
    simulated_response: str


class UsageUsedLimit(BaseModel):
    """API call and AI token counts."""

    api_calls: int
    ai_tokens: int


class TokensBreakdown(BaseModel):
    """Per-category token counts for the billing period."""

    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int


class CostBreakdownNano(BaseModel):
    """Per-category integer costs in nano-USD."""

    api_calls: int
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int


class UsageCostDetail(BaseModel):
    """Monthly aggregated cost with exact component breakdown."""

    total_nano_usd: int
    total_cents: int
    total_usd: str
    breakdown_nano_usd: CostBreakdownNano


class UsageRollupResponse(BaseModel):
    """GET /usage monthly rollup per tenant."""

    tenant_id: str
    plan: str
    subscription_status: str
    billing_period: str
    used: UsageUsedLimit
    limit: UsageUsedLimit
    remaining: UsageUsedLimit
    tokens_breakdown: TokensBreakdown
    cost: UsageCostDetail


class CheckoutRequest(StrictModel):
    """Request to start a Stripe test-mode Checkout session for Pro upgrade."""

    tenant_id: str | None = Field(default=None, min_length=1, max_length=64)
    plan_slug: Literal["pro"] = "pro"


class CheckoutResponse(BaseModel):
    """Stripe Checkout session link returned to caller."""

    tenant_id: str
    plan_slug: str
    session_id: str
    checkout_url: str


class WebhookAckResponse(BaseModel):
    """Stripe webhook ingestion response."""

    received: bool
    event_id: str
    event_type: str
    duplicate: bool = False


class RollupJobTriggerResponse(BaseModel):
    """Result of executing the background rollup job."""

    status: str
    attempt: int
    records_processed: int
    alerts_emitted: int
