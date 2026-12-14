"""Background rollup job tests: execution, quota alerts, retries, and failure alerting."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_session_factory
from app.jobs.rollup_job import run_rollup_job_with_retries
from app.models.billing import Alert, JobRun, MonthlyRollup


def test_background_rollup_job_updates_rollups_and_emits_quota_alerts(
    client: TestClient,
    db_session: Session,
) -> None:
    """Triggering the rollup job materializes usage and flags >=80% quota usage."""
    client.post("/tenants", json={"id": "tenant_job", "name": "Job Corp", "email": "job@example.com"})
    # 85,000 tokens is 85% of Free 100,000 limit
    resp = client.post(
        "/generate",
        json={"input_tokens": 85_000, "output_tokens": 0},
        headers={"X-Tenant-ID": "tenant_job", "Idempotency-Key": "job-85k"},
    )
    assert resp.status_code == 200

    job_resp = client.post("/jobs/rollup")
    assert job_resp.status_code == 200
    data = job_resp.json()
    assert data["status"] == "succeeded"
    assert data["records_processed"] >= 1
    assert data["alerts_emitted"] >= 1

    rollup = db_session.scalar(select(MonthlyRollup).where(MonthlyRollup.tenant_id == "tenant_job"))
    assert rollup is not None
    assert rollup.total_tokens == 85_000

    alert = db_session.scalar(select(Alert).where(Alert.tenant_id == "tenant_job"))
    assert alert is not None
    assert alert.alert_type == "quota_80_percent_ai_tokens"


def test_background_job_retries_transient_error_then_succeeds(
    client: TestClient,
    db_session: Session,
) -> None:
    """Transient failure on attempt 1 retries and succeeds on attempt 2."""
    attempts = {"count": 0}

    def flaky_work(_db: Session, **_kwargs: object) -> tuple[int, int]:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("Transient DB timeout")
        return 2, 0

    status, final_attempt, processed, _alerts = run_rollup_job_with_retries(
        get_session_factory(),
        max_retries=3,
        backoff_seconds=0.0,
        work_fn=flaky_work,
    )

    assert status == "succeeded"
    assert final_attempt == 2
    assert processed == 2

    runs = list(db_session.scalars(select(JobRun).order_by(JobRun.id.asc())).all())
    assert [r.status for r in runs] == ["failed", "succeeded"]


def test_background_job_exhausted_retries_emit_critical_failure_alert(
    client: TestClient,
    db_session: Session,
) -> None:
    """Exhausting retries records a critical 'job_failure' alert so errors are never silent."""
    def always_fail(_db: Session, **_kwargs: object) -> tuple[int, int]:
        raise ConnectionError("Downstream store unavailable")

    status, final_attempt, processed, alerts_emitted = run_rollup_job_with_retries(
        get_session_factory(),
        max_retries=3,
        backoff_seconds=0.0,
        work_fn=always_fail,
    )

    assert status == "failed"
    assert final_attempt == 3
    assert processed == 0
    assert alerts_emitted == 1

    runs = list(db_session.scalars(select(JobRun).order_by(JobRun.id.asc())).all())
    assert len(runs) == 3
    assert all(r.status == "failed" for r in runs)

    failure_alert = db_session.scalar(select(Alert).where(Alert.alert_type == "job_failure"))
    assert failure_alert is not None
    assert failure_alert.severity == "critical"
    assert "ConnectionError" in failure_alert.message
