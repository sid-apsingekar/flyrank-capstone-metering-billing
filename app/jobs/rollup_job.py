"""Background monthly rollup & quota alert job with retries and failure alerting."""

import asyncio
from collections.abc import Callable
import logging
import time

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.billing import Alert, JobRun, MonthlyRollup, Tenant, utc_now
from app.repositories import tenant_repo, usage_repo
from app.services.meter_service import current_billing_period

logger = logging.getLogger(__name__)

JOB_NAME = "monthly_rollup_sync"


def _emit_alert(
    db: Session,
    *,
    tenant_id: str | None,
    alert_type: str,
    severity: str,
    message: str,
    alert_webhook_url: str = "",
) -> Alert:
    """Persist an operational alert and optionally forward to configured webhook."""
    alert = Alert(
        tenant_id=tenant_id,
        alert_type=alert_type,
        severity=severity,
        message=message,
    )
    db.add(alert)
    log_fn = logger.critical if severity == "critical" else logger.warning
    log_fn("ALERT [%s/%s] tenant=%s: %s", alert_type, severity, tenant_id, message)

    if alert_webhook_url.strip():
        try:
            httpx.post(
                alert_webhook_url.strip(),
                json={
                    "alert_type": alert_type,
                    "severity": severity,
                    "tenant_id": tenant_id,
                    "message": message,
                },
                timeout=3.0,
            )
        except Exception as exc:  # pragma: no cover - best-effort external alert hook
            logger.error("Failed delivering external alert webhook: %s", exc)

    return alert


def sync_monthly_rollups_once(
    db: Session,
    *,
    billing_period: str | None = None,
    alert_webhook_url: str = "",
) -> tuple[int, int]:
    """Recompute materialized monthly rollups and emit 80%/100% quota alerts."""
    period = billing_period or current_billing_period()
    tenants = list(db.scalars(select(Tenant)).all())
    processed = 0
    alerts_emitted = 0

    for tenant in tenants:
        totals = usage_repo.get_monthly_totals(db, tenant.id, period)
        rollup = db.scalar(
            select(MonthlyRollup).where(
                MonthlyRollup.tenant_id == tenant.id,
                MonthlyRollup.billing_period == period,
            )
        )
        if rollup is None:
            rollup = MonthlyRollup(
                tenant_id=tenant.id,
                billing_period=period,
            )
            db.add(rollup)

        rollup.api_calls_used = totals.api_calls
        rollup.input_tokens = totals.input_tokens
        rollup.cached_input_tokens = totals.cached_input_tokens
        rollup.output_tokens = totals.output_tokens
        rollup.reasoning_tokens = totals.reasoning_tokens
        rollup.total_tokens = totals.total_tokens
        rollup.cost_nano_usd = totals.cost_nano_usd
        rollup.updated_at = utc_now()
        processed += 1

        plan = tenant_repo.get_plan(db, tenant.plan_slug)
        if plan is not None:
            for metric_name, used, limit in (
                ("api_calls", totals.api_calls, plan.api_calls_limit),
                ("ai_tokens", totals.total_tokens, plan.ai_tokens_limit),
            ):
                if limit > 0 and used >= limit:
                    _emit_alert(
                        db,
                        tenant_id=tenant.id,
                        alert_type=f"quota_100_percent_{metric_name}",
                        severity="warning",
                        message=f"Tenant {tenant.id} reached 100% of {metric_name} quota ({used}/{limit}).",
                        alert_webhook_url=alert_webhook_url,
                    )
                    alerts_emitted += 1
                elif limit > 0 and used * 100 >= limit * 80:
                    _emit_alert(
                        db,
                        tenant_id=tenant.id,
                        alert_type=f"quota_80_percent_{metric_name}",
                        severity="warning",
                        message=f"Tenant {tenant.id} reached >=80% of {metric_name} quota ({used}/{limit}).",
                        alert_webhook_url=alert_webhook_url,
                    )
                    alerts_emitted += 1

    db.commit()
    return processed, alerts_emitted


def run_rollup_job_with_retries(
    session_factory: sessionmaker[Session],
    *,
    max_retries: int = 3,
    backoff_seconds: float = 0.25,
    billing_period: str | None = None,
    alert_webhook_url: str = "",
    work_fn: Callable[..., tuple[int, int]] = sync_monthly_rollups_once,
) -> tuple[str, int, int, int]:
    """Execute the rollup job with bounded retries and failure alerting.

    Returns (status, final_attempt, records_processed, alerts_emitted).
    """
    last_error = ""
    for attempt in range(1, max_retries + 1):
        with session_factory() as db:
            run = JobRun(
                job_name=JOB_NAME,
                status="running",
                attempt=attempt,
                records_processed=0,
            )
            db.add(run)
            db.commit()
            db.refresh(run)

            try:
                processed, alerts_emitted = work_fn(
                    db,
                    billing_period=billing_period,
                    alert_webhook_url=alert_webhook_url,
                )
                run.status = "succeeded"
                run.records_processed = processed
                run.finished_at = utc_now()
                db.add(run)
                db.commit()
                return "succeeded", attempt, processed, alerts_emitted
            except Exception as exc:
                db.rollback()
                last_error = f"{type(exc).__name__}: {exc}"
                run_row = db.get(JobRun, run.id)
                if run_row is not None:
                    run_row.status = "failed"
                    run_row.error_message = last_error
                    run_row.finished_at = utc_now()
                    db.add(run_row)
                    db.commit()
                logger.warning(
                    "Background job %s failed on attempt %d/%d: %s",
                    JOB_NAME,
                    attempt,
                    max_retries,
                    last_error,
                )

        if attempt < max_retries and backoff_seconds > 0:
            time.sleep(backoff_seconds * (2 ** (attempt - 1)))

    # Retries exhausted -> record critical failure alert so failures are never silent.
    with session_factory() as db:
        _emit_alert(
            db,
            tenant_id=None,
            alert_type="job_failure",
            severity="critical",
            message=(
                f"Background job '{JOB_NAME}' exhausted {max_retries} attempts. "
                f"Last error: {last_error}"
            ),
            alert_webhook_url=alert_webhook_url,
        )
        db.commit()

    return "failed", max_retries, 0, 1


async def background_rollup_loop(
    session_factory: sessionmaker[Session],
    settings: Settings,
    stop_event: asyncio.Event,
) -> None:
    """Periodic asyncio background task running monthly rollup sync off the request path."""
    interval = max(5, settings.rollup_job_interval_seconds)
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(
                run_rollup_job_with_retries,
                session_factory,
                max_retries=settings.rollup_job_max_retries,
                backoff_seconds=0.5,
                alert_webhook_url=settings.alert_webhook_url,
            )
        except Exception as exc:  # pragma: no cover - defensive guard for background loop
            logger.exception("Unhandled error in background_rollup_loop: %s", exc)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue
