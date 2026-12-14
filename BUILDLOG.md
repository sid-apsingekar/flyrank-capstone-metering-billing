# Build Log (`BUILDLOG.md`)

An honest log of how AI assistance was used during the build, what issues surfaced, and what I verified or changed.

## Phase 1 — Design & Schema (`DESIGN.md`, `app/core/pricing.py`, `alembic/`)
- **Where AI helped**: Drafted the initial schema (`plans`, `tenants`, `usage_events`, `idempotency_records`, `processed_webhook_events`, `monthly_rollups`, `job_runs`, `alerts`), integer `nano_usd` pricing helpers, and Alembic migration script.
- **What I changed / verified**:
  - Chose **nano-USD (`1 USD = 1,000,000,000`)** instead of cents or micro-dollars because per-token rates (e.g., `\$0.10 / 1M` cached input tokens = `100 nano_usd/token`) remain exact integers per single token without rounding or floats.
  - Made `POST /generate` record **one atomic `usage_events` row** containing both `api_calls=1` and all 4 AI token categories (`input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`), matching Probe 1's requirement that one billable request produces exactly one usage event.
  - Replaced `version_path_separator` with `path_separator = os` in `alembic.ini` after running `pytest` surfaced an Alembic deprecation warning.

## Phase 2 — Core Metering, Quotas & Rollups
- **Where AI helped**: Implemented `meter_service.py`, `usage_service.py`, and repositories with `Idempotency-Key` request hashing and `429`/`402` boundary checks.
- **What I changed / verified**:
  - Separated `402 Payment Required` (delinquent/unpaid subscription statuses like `past_due`/`unpaid`) from `429 Too Many Requests` (monthly API call or AI token quota exceeded, including `Retry-After` header).
  - Decided not to permanently cache `429`/`402` rejections in `idempotency_records`, so a tenant who hits `429`, upgrades to Pro, and retries is not permanently stuck on a cached `429`.

## Phase 3 — Stripe Integration & Background Rollup Job
- **Where AI helped**: Implemented `stripe_service.py` (Checkout Session + raw-body `stripe.Webhook.construct_event`) and `rollup_job.py` (background aggregation, 80%/100% quota alerts, retries, and `job_failure` alerts).
- **Bug caught & fixed**:
  - During the first `pytest` run, `test_background_job.py` failed (`['running', 'failed', 'succeeded']` instead of `['failed', 'succeeded']`) because `lifespan()` in `app/main.py` called `get_settings()` directly instead of respecting `app.dependency_overrides[get_settings]`, causing the background worker to launch during tests even when `enable_background_worker=False` was overridden.
  - Fixed `lifespan(app)` in `app/main.py` to resolve `app.dependency_overrides.get(get_settings, get_settings)()`, after which all 19 tests passed deterministically.

## Phase 4 — Verification, Docs & Manifest
- **Where AI helped**: Generated the 19-test pytest suite, `capstone.yaml`, `README.md`, and `EVIDENCE.md`.
- **Verification**: Executed Alembic migrations, `scripts/seed.py`, live Uvicorn HTTP calls via `scripts/run.py`, and the full `pytest -v` suite after the final edit.
