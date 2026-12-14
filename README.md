# Usage Metering & Billing Engine

Multi-tenant SaaS backend service for **idempotent usage metering**, **boundary-honest quota enforcement**, **integer-only AI-token cost math**, and **Stripe test-mode subscription management** with signature-verified, deduplicated webhooks.

## Plans & Quotas

| Plan | API Calls / Month | AI Tokens / Month | Base Price (Stripe Test Mode) |
| :--- | ---: | ---: | ---: |
| `free` | 1,000 | 100,000 | \$0.00 / month |
| `pro` | 50,000 | 5,000,000 | \$29.00 / month (`2900` cents) |

### Pinned Pricing Constants (Integer `nano_usd`, Zero Floats)
All money is stored and summed as 64-bit integer **nano-USD** (`1 USD = 1,000,000,000 nano_usd`, `1 cent = 10,000,000 nano_usd`):

| Usage Category | Unit Rate (`nano_usd`) | Equivalent Rate | Rule |
| :--- | ---: | :--- | :--- |
| API Call | `10,000,000` | \$0.01 / call | 1 call per `POST /generate` |
| Fresh Input Token | `500` | \$0.50 / 1M tokens | Standard input rate |
| Cached Input Token | `100` | \$0.10 / 1M tokens | 5x cheaper than fresh input |
| Output Token | `2,000` | \$2.00 / 1M tokens | Standard output rate |
| Reasoning Token | `2,000` | \$2.00 / 1M tokens | Billed at output token rate |

## Architecture Diagram

```text
+-----------------------------------------------------------------------------+
|                           HTTP API Layer (FastAPI)                          |
|  POST /generate   GET /usage   POST /billing/checkout   POST /webhooks/stripe|
+---------+-------------+-------------------+---------------------+-----------+
          |             |                   |                     |
          v             v                   v                     v
+-----------------------+       +-------------------------------+
|  Meter & Usage Layer  |       |     Stripe Sync Service       |
|  - Idempotency check  |       |  - Checkout Session (test)    |
|  - 402 delinquent chk |       |  - Raw-body sig verify -> 400 |
|  - 429 quota boundary |       |  - Event ID deduplication     |
|  - Integer nano-USD   |       |  - Sync tenant plan & status  |
+-----------+-----------+       +---------------+---------------+
            |                                   |
            +-----------------+-----------------+
                              |
                              v
+-----------------------------------------------------------------------------+
|               Repository & Persistence Layer (PostgreSQL / SQLite)          |
|  plans | tenants | usage_events | idempotency_records | processed_webhooks  |
|  monthly_rollups | job_runs | alerts                                        |
+-----------------------------------------------------------------------------+
                              ^
                              | (async schedule + POST /jobs/rollup)
                    +---------+---------+
                    | Background Job    |
                    | - Rollup sync     |
                    | - 80%/100% alerts |
                    | - Retries + alert |
                    +-------------------+
```

## Quickstart (Clean Machine)

### Option A: Local Run (SQLite, Zero External Dependencies)

1. **Create a virtual environment & install dependencies**
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\Activate.ps1
   # macOS/Linux:
   # source .venv/bin/activate

   pip install -r requirements.txt
   ```

2. **Configure environment variables**
   ```bash
   cp .env.example .env
   ```
   *(Optional for Stripe test mode: fill in your own `sk_test_...`, `whsec_...`, and `price_...` values in `.env`. Never commit `.env`.)*

3. **Seed demo data (`tenant_free_demo` & `tenant_pro_demo`)**
   ```bash
   python scripts/seed.py
   ```

4. **Run migrations & start the API server (single command)**
   ```bash
   python scripts/run.py
   ```
   The API listens at `http://localhost:8000` (interactive docs at `http://localhost:8000/docs`).

### Option B: PostgreSQL via Docker Compose

```bash
cp .env.example .env
docker compose up --build
```
In another terminal, seed demo tenants inside the running container:
```bash
docker compose exec api python scripts/seed.py
```

## Stripe Test-Mode Local Webhook Testing

1. Install the [Stripe CLI](https://docs.stripe.com/stripe-cli) and log in to your test sandbox (`stripe login`).
2. Forward webhooks locally:
   ```bash
   stripe listen --forward-to localhost:8000/webhooks/stripe
   ```
3. Copy the printed `whsec_...` secret into `STRIPE_WEBHOOK_SECRET` in `.env` and restart the server.
4. Create a Checkout Session or replay events:
   ```bash
   stripe trigger checkout.session.completed --override checkout_session:client_reference_id=tenant_free_demo
   ```

## Running Tests

```bash
pytest -v
```
The test suite runs 19 deterministic tests against an isolated temporary SQLite database covering all 5 acceptance probes, boundary `4xx` validation, multi-tenant isolation, Alembic migrations, and background job retries/failure alerts.

## API Endpoints

- `GET /health` — Readiness check (`{"status": "ok", "database": "connected"}`).
- `GET /plans` — Free/Pro quotas and pinned integer pricing rates.
- `POST /tenants` / `GET /tenants/{tenant_id}` — Create and inspect tenants.
- `POST /generate` — Dummy billable endpoint (`X-Tenant-ID`, `Idempotency-Key` headers).
- `GET /usage?tenant_id=...` — Monthly usage, quota remaining, token breakdown, and integer cost rollup.
- `POST /billing/checkout` — Creates a Stripe test-mode subscription Checkout Session for Pro.
- `POST /webhooks/stripe` — Raw-body signature verification and idempotent event sync.
- `POST /jobs/rollup` — Manually trigger the background monthly rollup & threshold alert job.

## Limitations

- **Stripe credentials required for live test-mode Checkout**: `/billing/checkout` and `/webhooks/stripe` return `503 Service Unavailable` until real Stripe test-mode credentials (`sk_test_*`, `whsec_*`, `price_*`) are configured in `.env`. Automated tests verify Checkout payloads via SDK mocks and verify webhooks using real HMAC-SHA256 Stripe signatures.
- **No proration, tax calculation, or PDF invoices in core**: Mid-cycle upgrades flip the tenant to Pro limits via `checkout.session.completed`, while Stripe Billing owns payment receipts and proration.
- **UTC calendar-month billing periods**: Usage and quotas roll up by UTC `YYYY-MM` rather than per-tenant Stripe billing anchor dates.
- **SQLite fallback concurrency**: PostgreSQL uses row-level `SELECT ... FOR UPDATE` during quota checks; the SQLite fallback relies on `busy_timeout` + unique constraint rollback recovery for local convenience.
