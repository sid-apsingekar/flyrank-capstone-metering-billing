"""Pytest fixtures, isolated database setup, and real Stripe webhook signing helper."""

from collections.abc import Generator
import hashlib
import hmac
import json
from pathlib import Path
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.session import get_session_factory, reset_engine
from app.main import create_app
from app.repositories import tenant_repo

TEST_STRIPE_SECRET_KEY = "sk_test_51MockKeyForDeterministicTests000"
TEST_WEBHOOK_SECRET = "whsec_test_deterministic_signing_secret_000"
TEST_PRO_PRICE_ID = "price_test_pro_monthly_2900"


def sign_stripe_webhook(payload: dict, secret: str = TEST_WEBHOOK_SECRET, timestamp: int | None = None) -> tuple[bytes, str]:
    """Generate raw JSON bytes and a valid Stripe-Signature header."""
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ts = timestamp if timestamp is not None else int(time.time())
    signed_payload = f"{ts}.".encode("utf-8") + raw
    sig = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return raw, f"t={ts},v1={sig}"


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    """Isolated settings per test using a temporary SQLite database."""
    db_file = tmp_path / "test_billing.db"
    return Settings(
        app_env="test",
        database_url=f"sqlite:///{db_file.as_posix()}",
        stripe_secret_key=TEST_STRIPE_SECRET_KEY,
        stripe_webhook_secret=TEST_WEBHOOK_SECRET,
        stripe_pro_price_id=TEST_PRO_PRICE_ID,
        enable_background_worker=False,
        rollup_job_max_retries=3,
    )


@pytest.fixture()
def client(test_settings: Settings) -> Generator[TestClient, None, None]:
    """FastAPI TestClient backed by an isolated database with seeded plans."""
    engine = reset_engine(test_settings.database_url)
    Base.metadata.create_all(bind=engine)

    with get_session_factory()() as db:
        tenant_repo.ensure_plans_exist(db)
        db.commit()

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: test_settings

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture()
def db_session(client: TestClient) -> Generator[Session, None, None]:
    """Direct SQLAlchemy session aligned with the active test database."""
    with get_session_factory()() as db:
        yield db
