"""Pinned plan quotas and integer-only AI-token pricing rules.

All monetary values are stored and computed in integer nano-USD:
  1 USD  = 1,000,000,000 nano_usd
  1 cent =    10,000,000 nano_usd

Zero floating-point arithmetic is used anywhere in cost calculation.
"""

from dataclasses import dataclass

NANO_USD_PER_CENT: int = 10_000_000
NANO_USD_PER_USD: int = 1_000_000_000

# Pinned unit rates (integer nano-USD per unit)
API_CALL_NANO_USD: int = 10_000_000        # $0.01 per API call (1 cent)
INPUT_TOKEN_NANO_USD: int = 500            # $0.50 per 1M fresh input tokens
CACHED_INPUT_TOKEN_NANO_USD: int = 100     # $0.10 per 1M cached input tokens (5x cheaper)
OUTPUT_TOKEN_NANO_USD: int = 2_000         # $2.00 per 1M output tokens
REASONING_TOKEN_NANO_USD: int = OUTPUT_TOKEN_NANO_USD  # Reasoning tokens billed as output tokens


@dataclass(frozen=True)
class PlanSpec:
    """Immutable subscription plan quota and pricing definition."""

    slug: str
    name: str
    api_calls_limit: int
    ai_tokens_limit: int
    monthly_price_cents: int


PLANS: dict[str, PlanSpec] = {
    "free": PlanSpec(
        slug="free",
        name="Free",
        api_calls_limit=1_000,
        ai_tokens_limit=100_000,
        monthly_price_cents=0,
    ),
    "pro": PlanSpec(
        slug="pro",
        name="Pro",
        api_calls_limit=50_000,
        ai_tokens_limit=5_000_000,
        monthly_price_cents=2_900,  # $29.00 / month
    ),
}


@dataclass(frozen=True)
class CostBreakdown:
    """Exact integer cost breakdown for metered usage."""

    api_calls_nano_usd: int
    input_tokens_nano_usd: int
    cached_input_tokens_nano_usd: int
    output_tokens_nano_usd: int
    reasoning_tokens_nano_usd: int
    total_nano_usd: int

    @property
    def total_cents(self) -> int:
        """Whole cents truncated from nano-USD (integer division)."""
        return self.total_nano_usd // NANO_USD_PER_CENT

    @property
    def total_usd(self) -> str:
        """Format nano-USD as exact decimal string without floats."""
        return format_nano_usd(self.total_nano_usd)


def format_nano_usd(nano_usd: int) -> str:
    """Convert integer nano-USD into a 9-decimal USD string using integer division."""
    sign = "-" if nano_usd < 0 else ""
    abs_val = abs(nano_usd)
    dollars, rem = divmod(abs_val, NANO_USD_PER_USD)
    return f"{sign}{dollars}.{rem:09d}"


def calculate_usage_cost(
    *,
    api_calls: int = 0,
    input_tokens: int = 0,
    cached_input_tokens: int = 0,
    output_tokens: int = 0,
    reasoning_tokens: int = 0,
) -> CostBreakdown:
    """Calculate exact integer cost with distinct token category pricing.

    Rules enforced:
    - Cached input tokens are billed cheaper than fresh input tokens.
    - Reasoning tokens are billed at the output token rate.
    - Categories are priced independently and summed in integer nano-USD.
    """
    api_calls_cost = api_calls * API_CALL_NANO_USD
    input_cost = input_tokens * INPUT_TOKEN_NANO_USD
    cached_input_cost = cached_input_tokens * CACHED_INPUT_TOKEN_NANO_USD
    output_cost = output_tokens * OUTPUT_TOKEN_NANO_USD
    reasoning_cost = reasoning_tokens * REASONING_TOKEN_NANO_USD
    total = (
        api_calls_cost
        + input_cost
        + cached_input_cost
        + output_cost
        + reasoning_cost
    )
    return CostBreakdown(
        api_calls_nano_usd=api_calls_cost,
        input_tokens_nano_usd=input_cost,
        cached_input_tokens_nano_usd=cached_input_cost,
        output_tokens_nano_usd=output_cost,
        reasoning_tokens_nano_usd=reasoning_cost,
        total_nano_usd=total,
    )
