"""Acceptance Probe 5: Pinned AI-token pricing rules and integer-only cost rollups."""

from fastapi.testclient import TestClient

from app.core.pricing import (
    API_CALL_NANO_USD,
    CACHED_INPUT_TOKEN_NANO_USD,
    INPUT_TOKEN_NANO_USD,
    OUTPUT_TOKEN_NANO_USD,
    REASONING_TOKEN_NANO_USD,
    calculate_usage_cost,
)


def test_probe5_pricing_rules_and_integer_math() -> None:
    """Cached input is cheaper; reasoning counts as output; zero floats are used."""
    assert CACHED_INPUT_TOKEN_NANO_USD < INPUT_TOKEN_NANO_USD
    assert REASONING_TOKEN_NANO_USD == OUTPUT_TOKEN_NANO_USD

    cost = calculate_usage_cost(
        api_calls=1,
        input_tokens=1_000,
        cached_input_tokens=500,
        output_tokens=250,
        reasoning_tokens=150,
    )

    assert isinstance(cost.total_nano_usd, int)
    assert cost.api_calls_nano_usd == 1 * API_CALL_NANO_USD          # 10,000,000
    assert cost.input_tokens_nano_usd == 1_000 * 500                 #    500,000
    assert cost.cached_input_tokens_nano_usd == 500 * 100            #     50,000
    assert cost.output_tokens_nano_usd == 250 * 2_000                #    500,000
    assert cost.reasoning_tokens_nano_usd == 150 * 2_000             #    300,000
    assert cost.total_nano_usd == 11_350_000
    assert cost.total_cents == 1
    assert cost.total_usd == "0.011350000"


def test_probe5_get_usage_rollup_matches_pinned_pricing(client: TestClient) -> None:
    """GET /usage accurately aggregates multi-call token categories and exact cost."""
    client.post(
        "/tenants",
        json={"id": "tenant_cost", "name": "Cost Corp", "email": "cost@example.com"},
    )

    # Call 1: 1,000 input + 500 cached + 250 output + 150 reasoning = 11,350,000 nano_usd
    r1 = client.post(
        "/generate",
        json={
            "input_tokens": 1_000,
            "cached_input_tokens": 500,
            "output_tokens": 250,
            "reasoning_tokens": 150,
        },
        headers={"X-Tenant-ID": "tenant_cost", "Idempotency-Key": "cost-call-1"},
    )
    assert r1.status_code == 200
    assert r1.json()["cost"]["nano_usd"] == 11_350_000

    # Call 2: 2,000 cached + 1,000 reasoning = 10,000,000 + 200,000 + 2,000,000 = 12,200,000 nano_usd
    r2 = client.post(
        "/generate",
        json={
            "input_tokens": 0,
            "cached_input_tokens": 2_000,
            "output_tokens": 0,
            "reasoning_tokens": 1_000,
        },
        headers={"X-Tenant-ID": "tenant_cost", "Idempotency-Key": "cost-call-2"},
    )
    assert r2.status_code == 200
    assert r2.json()["cost"]["nano_usd"] == 12_200_000

    usage = client.get("/usage", params={"tenant_id": "tenant_cost"}).json()
    assert usage["used"] == {"api_calls": 2, "ai_tokens": 4_900}
    assert usage["tokens_breakdown"] == {
        "input_tokens": 1_000,
        "cached_input_tokens": 2_500,
        "output_tokens": 250,
        "reasoning_tokens": 1_150,
    }
    assert usage["cost"] == {
        "total_nano_usd": 23_550_000,
        "total_cents": 2,
        "total_usd": "0.023550000",
        "breakdown_nano_usd": {
            "api_calls": 20_000_000,
            "input_tokens": 500_000,
            "cached_input_tokens": 250_000,
            "output_tokens": 500_000,
            "reasoning_tokens": 2_300_000,
        },
    }
