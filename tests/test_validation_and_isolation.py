"""Boundary validation (4xx, never 500), multi-tenant isolation, and migration tests."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect


def test_boundary_validation_returns_clean_4xx_never_500(client: TestClient) -> None:
    """Malformed inputs, missing headers, and negative numbers always yield 4xx."""
    client.post(
        "/tenants",
        json={"id": "tenant_val", "name": "Val Org", "email": "val@example.com"},
    )

    # Missing Idempotency-Key
    r1 = client.post("/generate", json={}, headers={"X-Tenant-ID": "tenant_val"})
    assert r1.status_code == 400

    # Missing Tenant ID
    r2 = client.post("/generate", json={}, headers={"Idempotency-Key": "k-1"})
    assert r2.status_code == 400

    # Mismatched header and body tenant_id
    r3 = client.post(
        "/generate",
        json={"tenant_id": "other"},
        headers={"X-Tenant-ID": "tenant_val", "Idempotency-Key": "k-2"},
    )
    assert r3.status_code == 400

    # Negative token counts -> 422
    r4 = client.post(
        "/generate",
        json={"input_tokens": -5},
        headers={"X-Tenant-ID": "tenant_val", "Idempotency-Key": "k-3"},
    )
    assert r4.status_code == 422

    # Unexpected extra field -> 422
    r5 = client.post(
        "/generate",
        json={"unknown_field": 123},
        headers={"X-Tenant-ID": "tenant_val", "Idempotency-Key": "k-4"},
    )
    assert r5.status_code == 422

    # Invalid billing_period format -> 400
    r6 = client.get("/usage", params={"tenant_id": "tenant_val", "billing_period": "2026-13"})
    assert r6.status_code == 400

    # Invalid tenant email -> 422
    r7 = client.post("/tenants", json={"name": "Bad", "email": "not-an-email"})
    assert r7.status_code == 422

    # Unknown tenant -> 404
    r8 = client.get("/usage", params={"tenant_id": "does_not_exist"})
    assert r8.status_code == 404


def test_multi_tenant_isolation(client: TestClient) -> None:
    """Usage and costs for Tenant A never leak into Tenant B."""
    client.post("/tenants", json={"id": "tenant_iso_a", "name": "A", "email": "a@example.com"})
    client.post("/tenants", json={"id": "tenant_iso_b", "name": "B", "email": "b@example.com"})

    client.post(
        "/generate",
        json={"input_tokens": 5_000, "output_tokens": 1_000},
        headers={"X-Tenant-ID": "tenant_iso_a", "Idempotency-Key": "iso-1"},
    )

    usage_a = client.get("/usage", params={"tenant_id": "tenant_iso_a"}).json()
    usage_b = client.get("/usage", params={"tenant_id": "tenant_iso_b"}).json()

    assert usage_a["used"]["api_calls"] == 1
    assert usage_a["used"]["ai_tokens"] == 6_000
    assert usage_b["used"]["api_calls"] == 0
    assert usage_b["used"]["ai_tokens"] == 0
    assert usage_b["cost"]["total_nano_usd"] == 0


def test_alembic_upgrade_and_downgrade_clean(tmp_path: Path) -> None:
    """Schema migrations run cleanly up and down on a blank database."""
    db_path = tmp_path / "mig_check.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    cfg = Config("alembic.ini")
    cfg.set_main_option("script_location", "alembic")
    cfg.cmd_opts = type("Opts", (), {"x": [f"db_url={db_url}"]})()

    command.upgrade(cfg, "head")
    engine = create_engine(db_url)
    tables = set(inspect(engine).get_table_names())
    assert {"plans", "tenants", "usage_events", "idempotency_records", "processed_webhook_events", "monthly_rollups", "job_runs", "alerts"}.issubset(tables)
    engine.dispose()

    command.downgrade(cfg, "base")
    engine2 = create_engine(db_url)
    tables_after = set(inspect(engine2).get_table_names())
    assert "usage_events" not in tables_after
    engine2.dispose()
