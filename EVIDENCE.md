# Evidence (`EVIDENCE.md`)

Verification proofs for every contract requirement in Section 6 of the Capstone Brief.

## Metering
- [x] **A billable action creates exactly one usage event, even under retries — deduplicated by idempotency key.**
  - Proof (`tests/test_probe1_idempotency.py::test_probe1_retry_with_same_idempotency_key_creates_one_event`): `PASSED`
  - Proof (`tests/test_probe1_idempotency.py::test_same_idempotency_key_different_payload_returns_409`): `PASSED`
  - Proof (`tests/test_probe1_idempotency.py::test_idempotency_keys_are_isolated_per_tenant`): `PASSED`
- [x] **Proof in `EVIDENCE.md` that double-counting cannot happen: a test output or a transcript of the same request sent twice.**
  - Live HTTP transcript against `python scripts/run.py` after `python scripts/seed.py`:
    ```text
    CALL1: 200 {"event_id":3,"tenant_id":"tenant_free_demo","idempotency_key":"live-demo-001","billing_period":"2026-12","usage":{"api_calls":1,"input_tokens":1000,"cached_input_tokens":500,"output_tokens":250,"reasoning_tokens":150,"total_tokens":1900},"cost":{"nano_usd":11350000,"cents":1,"usd":"0.011350000"},"quota":{"plan":"free","api_calls_used":2,"api_calls_limit":1000,"ai_tokens_used":3800,"ai_tokens_limit":100000},"simulated_response":"Simulated AI response for tenant_free_demo (1900 tokens metered)."}
    CALL2: 200 X-Idempotent-Replay=true {"event_id":3,"tenant_id":"tenant_free_demo","idempotency_key":"live-demo-001","billing_period":"2026-12","usage":{"api_calls":1,"input_tokens":1000,"cached_input_tokens":500,"output_tokens":250,"reasoning_tokens":150,"total_tokens":1900},"cost":{"nano_usd":11350000,"cents":1,"usd":"0.011350000"},"quota":{"plan":"free","api_calls_used":2,"api_calls_limit":1000,"ai_tokens_used":3800,"ai_tokens_limit":100000},"simulated_response":"Simulated AI response for tenant_free_demo (1900 tokens metered)."}
    ```
    Both requests returned `event_id: 3` and `api_calls_used: 2` (1 seeded event + 1 live event, never 3).

## Quotas
- [x] **Usage is checked against the tenant's plan; requests over the limit are rejected.**
  - Proof (`tests/test_probe2_quotas.py::test_probe2_api_call_exact_boundary_999_1000_1001`): `PASSED` (call #1,000 returns `200`, call #1,001 returns `429` and leaves `used.api_calls == 1000`).
  - Proof (`tests/test_probe2_quotas.py::test_probe2_ai_token_exact_boundary_returns_429`): `PASSED` (100,000 tokens succeeds, +1 token returns `429`).
- [x] **Responses carry the correct status codes (`429` / `402`) and a message explaining why.**
  - `429 Too Many Requests` includes `Retry-After` header and JSON body: `{"error": "quota_exceeded", "message": "Monthly api_calls quota exceeded for plan 'free': current usage 1000 + requested 1 exceeds limit 1000. Upgrade to 'pro' via POST /billing/checkout.", "metric": "api_calls", "plan": "free", "used": 1000, "requested": 1, "limit": 1000}`.
  - Proof (`tests/test_probe2_quotas.py::test_probe2_delinquent_subscription_returns_402_payment_required`): `PASSED` (`past_due` subscription returns `402 Payment Required` with `error: "payment_required"`).

## Cost Calculation
- [x] **Monthly usage rolls up into a cost figure per tenant.**
  - Live `GET /usage?tenant_id=tenant_free_demo` transcript (2 events: seeded + live):
    ```text
    USAGE: 200 {"tenant_id":"tenant_free_demo","plan":"free","subscription_status":"active","billing_period":"2026-12","used":{"api_calls":2,"ai_tokens":3800},"limit":{"api_calls":1000,"ai_tokens":100000},"remaining":{"api_calls":998,"ai_tokens":96200},"tokens_breakdown":{"input_tokens":2000,"cached_input_tokens":1000,"output_tokens":500,"reasoning_tokens":300},"cost":{"total_nano_usd":22700000,"total_cents":2,"total_usd":"0.022700000","breakdown_nano_usd":{"api_calls":20000000,"input_tokens":1000000,"cached_input_tokens":100000,"output_tokens":1000000,"reasoning_tokens":600000}}}
    ```
- [x] **AI token pricing handles cached input tokens, reasoning tokens, and output pricing correctly.**
  - Proof (`tests/test_probe5_pricing_and_rollup.py::test_probe5_pricing_rules_and_integer_math`): `PASSED`
  - Proof (`tests/test_probe5_pricing_and_rollup.py::test_probe5_get_usage_rollup_matches_pinned_pricing`): `PASSED`
- [x] **Pricing constants are pinned in config, with proof of correct totals in `EVIDENCE.md`.**
  - Pinned in `app/core/pricing.py`:
    - `API_CALL_NANO_USD = 10_000_000` (`$0.01 / call`)
    - `INPUT_TOKEN_NANO_USD = 500` (`$0.50 / 1M`)
    - `CACHED_INPUT_TOKEN_NANO_USD = 100` (`$0.10 / 1M`, 5x cheaper than fresh input)
    - `OUTPUT_TOKEN_NANO_USD = 2_000` (`$2.00 / 1M`)
    - `REASONING_TOKEN_NANO_USD = 2_000` (billed as output tokens)
  - Exact arithmetic verification for `1` call + `1,000` input + `500` cached + `250` output + `150` reasoning:
    - `1 * 10,000,000 = 10,000,000`
    - `1,000 * 500 = 500,000`
    - `500 * 100 = 50,000`
    - `250 * 2,000 = 500,000`
    - `150 * 2,000 = 300,000`
    - Sum = `11,350,000 nano_usd` (`"0.011350000"` USD), doubled across 2 calls = `22,700,000 nano_usd` (`"0.022700000"` USD).

## Stripe Integration
- [x] **Subscription checkout works end-to-end in Stripe test mode.**
  - Proof (`tests/test_probe3_stripe_checkout.py::test_probe3_checkout_and_webhook_upgrade_free_to_pro`): `PASSED` (verifies `stripe.Customer.create` and `stripe.checkout.Session.create` with `mode="subscription"` + `client_reference_id`, followed by signed `checkout.session.completed` webhook flipping tenant Free -> Pro with `50,000` API calls / `5,000,000` AI tokens in `GET /usage`).
  - Proof (`tests/test_probe3_stripe_checkout.py::test_live_stripe_keys_are_rejected_by_settings`): `PASSED` (`sk_live_*` rejected at config load).
- [x] **Webhooks verify signatures, ignore duplicate events, and update tenant plan/status.**
  - Proof (`tests/test_probe4_stripe_webhooks.py::test_probe4_forged_and_missing_signatures_return_400_without_mutation`): `PASSED` (forged/missing `Stripe-Signature` -> `400`, zero DB changes).
  - Proof (`tests/test_probe4_stripe_webhooks.py::test_probe4_replay_same_signed_event_twice_processes_once`): `PASSED` (real HMAC-SHA256 signed event replayed twice -> `duplicate: false` then `duplicate: true`, 1 row in `processed_webhook_events`).
  - Proof (`tests/test_probe4_stripe_webhooks.py::test_subscription_deleted_downgrades_pro_to_free`): `PASSED`.

## Data Model, Tests & Documentation
- [x] **Database includes tenants, plans, subscriptions, and usage events; customer data isolated per tenant.**
  - Proof (`tests/test_validation_and_isolation.py::test_alembic_upgrade_and_downgrade_clean`): `PASSED`.
  - Proof (`tests/test_validation_and_isolation.py::test_multi_tenant_isolation`): `PASSED`.
  - Proof (`tests/test_validation_and_isolation.py::test_boundary_validation_returns_clean_4xx_never_500`): `PASSED`.
  - Proof (`tests/test_background_job.py` — 3 tests covering rollup sync, transient retry recovery, and exhausted-retry `critical` failure alerts): `PASSED`.
- [x] **`README` + architecture diagram + setup instructions; the required files from Section 10 present.**
  - Present: `README.md`, `capstone.yaml`, `EVIDENCE.md`, `BUILDLOG.md`, `.env.example`, `DESIGN.md`.

## Full Pytest Run Transcript
```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-8.4.2, pluggy-1.7.0
collected 19 items

tests/test_background_job.py::test_background_rollup_job_updates_rollups_and_emits_quota_alerts PASSED [  5%]
tests/test_background_job.py::test_background_job_retries_transient_error_then_succeeds PASSED [ 10%]
tests/test_background_job.py::test_background_job_exhausted_retries_emit_critical_failure_alert PASSED [ 15%]
tests/test_probe1_idempotency.py::test_probe1_retry_with_same_idempotency_key_creates_one_event PASSED [ 21%]
tests/test_probe1_idempotency.py::test_same_idempotency_key_different_payload_returns_409 PASSED [ 26%]
tests/test_probe1_idempotency.py::test_idempotency_keys_are_isolated_per_tenant PASSED [ 31%]
tests/test_probe2_quotas.py::test_probe2_api_call_exact_boundary_999_1000_1001 PASSED [ 36%]
tests/test_probe2_quotas.py::test_probe2_ai_token_exact_boundary_returns_429 PASSED [ 42%]
tests/test_probe2_quotas.py::test_probe2_delinquent_subscription_returns_402_payment_required PASSED [ 47%]
tests/test_probe3_stripe_checkout.py::test_probe3_checkout_and_webhook_upgrade_free_to_pro PASSED [ 52%]
tests/test_probe3_stripe_checkout.py::test_live_stripe_keys_are_rejected_by_settings PASSED [ 57%]
tests/test_probe4_stripe_webhooks.py::test_probe4_forged_and_missing_signatures_return_400_without_mutation PASSED [ 63%]
tests/test_probe4_stripe_webhooks.py::test_probe4_replay_same_signed_event_twice_processes_once PASSED [ 68%]
tests/test_probe4_stripe_webhooks.py::test_subscription_deleted_downgrades_pro_to_free PASSED [ 73%]
tests/test_probe5_pricing_and_rollup.py::test_probe5_pricing_rules_and_integer_math PASSED [ 78%]
tests/test_probe5_pricing_and_rollup.py::test_probe5_get_usage_rollup_matches_pinned_pricing PASSED [ 84%]
tests/test_validation_and_isolation.py::test_boundary_validation_returns_clean_4xx_never_500 PASSED [ 89%]
tests/test_validation_and_isolation.py::test_multi_tenant_isolation PASSED [ 94%]
tests/test_validation_and_isolation.py::test_alembic_upgrade_and_downgrade_clean PASSED [100%]

======================== 19 passed, 1 warning in 2.56s ========================
```
