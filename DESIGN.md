# Design Document — Usage Metering & Billing Engine

## 1. Problem Statement
Multi-tenant SaaS products must accurately answer three questions in real time without double-charging or leaking access:
1. **How much has this tenant used?** (Idempotent usage metering under network retries)
2. **Have they hit their plan limits?** (Exact boundary quota enforcement before executing billable work)
3. **What does it cost and is their subscription active?** (Integer-only money math including AI token category rules, synced from Stripe test-mode webhooks)

## 2. Plans & Quotas
| Plan | API Calls / Month | AI Tokens / Month | Monthly Base Price (Stripe) |
| :--- | ---: | ---: | ---: |
| `free` | 1,000 | 100,000 | \$0.00 |
| `pro` | 50,000 | 5,000,000 | \$29.00 (`2900` cents) |

## 3. Data Model (Multi-Tenant, Integer Money)
All tables enforce tenant isolation (`tenant_id` foreign key + indexed queries) and store money exclusively in integer `nano_usd` (`1 USD = 1,000,000,000 nano_usd`):
- **`plans`**: `slug` (`free` / `pro`), `name`, `api_calls_limit`, `ai_tokens_limit`, `monthly_price_cents`.
- **`tenants`**: `id` (PK), `name`, `email`, `plan_slug` (FK -> `plans.slug`), `subscription_status` (`active`, `trialing`, `past_due`, `unpaid`, `canceled`), `stripe_customer_id`, `stripe_subscription_id`, `created_at`, `updated_at`.
- **`usage_events`**: `id` (PK), `tenant_id` (FK, indexed), `idempotency_key`, `request_hash`, `event_type`, `api_calls`, `input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`, `total_tokens`, `cost_nano_usd`, `billing_period` (`YYYY-MM`), `created_at`. Unique constraint: `uq_usage_events_tenant_idem (tenant_id, idempotency_key)`.
- **`idempotency_records`**: `id` (PK), `tenant_id`, `idempotency_key`, `request_hash`, `status_code`, `response_body`, `usage_event_id`, `created_at`. Unique constraint: `uq_idempotency_tenant_key (tenant_id, idempotency_key)`.
- **`processed_webhook_events`**: `id` (PK), `stripe_event_id` (UNIQUE), `event_type`, `processed_at`.
- **`monthly_rollups`**: Materialized monthly summary updated by background job (`tenant_id`, `billing_period`, `api_calls_used`, `total_tokens`, `cost_nano_usd`, `updated_at`).
- **`job_runs` & `alerts`**: Execution history, retry tracking, and failure alerts for the background rollup job.

## 4. API Surface & Metering Contract
- `GET /health` — Health + DB readiness check.
- `GET /plans` — Returns Free/Pro quotas and pinned pricing constants.
- `POST /tenants` & `GET /tenants/{tenant_id}` — Tenant lifecycle and plan inspection.
- `POST /generate` — Dummy billable endpoint requiring `X-Tenant-ID` (or `tenant_id`) and `Idempotency-Key`.
  - Records **1 API call** + simulated token counts (`input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`).
  - **Quota & Status Rules**:
    - `past_due` / `unpaid` / `incomplete` / `incomplete_expired` -> `402 Payment Required`.
    - `current + requested > limit` -> `429 Too Many Requests` with `Retry-After` header and clear explanation.
    - `current + requested <= limit` -> `200 OK` (exact boundary, e.g., call `1,000` of `1,000`, succeeds; call `1,001` returns `429`).
- `GET /usage` — Real-time monthly rollup (`used`, `limit`, `remaining`, `tokens_breakdown`, `cost`).
- `POST /billing/checkout` — Creates a Stripe test-mode Checkout Session (`mode="subscription"`) for upgrading to `pro`.
- `POST /webhooks/stripe` — Raw-body signature verification (`400` on invalid/missing signature), event deduplication via `stripe_event_id`, syncs `checkout.session.completed`, `customer.subscription.updated`, `customer.subscription.deleted`.
- `POST /jobs/rollup` — Triggers the background rollup & alert job on demand (also runs on an async schedule).

## 5. Idempotency Strategy
1. Client sends `Idempotency-Key` header. Missing key -> `400 Bad Request`.
2. Compute `request_hash` (SHA-256 of canonical request payload + tenant).
3. Lookup `(tenant_id, idempotency_key)` in `idempotency_records`.
   - If found with different `request_hash` -> `409 Conflict`.
   - If found with matching `request_hash` -> return stored `status_code` + JSON body immediately (zero new `usage_events`).
4. On new key: lock tenant row (`SELECT ... FOR UPDATE` on Postgres; serialized transaction on SQLite), verify subscription status and quota, calculate integer cost, insert `usage_events` and `idempotency_records` in one atomic transaction. Unique constraints guarantee at-most-once recording even under concurrent retries.

## 6. Layer Sketch
```
HTTP Layer (app/api/)        -> Request parsing, Pydantic boundary validation, HTTP status mapping
Service Layer (app/services/) -> Metering, idempotency, quota enforcement, cost math, Stripe sync
Repository Layer (app/repositories/) -> Tenant-scoped SQLAlchemy queries & atomic persistence
Core & Jobs (app/core/, app/jobs/)   -> Settings, pinned pricing constants, background rollup + alerts
```

## 7. Explicit Non-Goal
- **No automated proration, tax calculation, or PDF invoice generation** in the core engine. Payment collection, receipts, and subscription invoicing remain delegated to Stripe Checkout and Stripe Billing in test mode.
