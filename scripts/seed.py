"""Idempotent demo data seeder: creates Free & Pro tenants with sample metered events."""

from pathlib import Path
import sys

from alembic import command
from alembic.config import Config

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db.session import get_session_factory  # noqa: E402
from app.repositories import tenant_repo  # noqa: E402
from app.schemas.billing import GenerateRequest  # noqa: E402
from app.services import meter_service  # noqa: E402


def seed() -> None:
    """Run migrations and seed demo tenants and sample usage idempotently."""
    alembic_cfg = Config(str(ROOT_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "alembic"))
    command.upgrade(alembic_cfg, "head")

    with get_session_factory()() as db:
        tenant_repo.ensure_plans_exist(db)
        db.commit()

        free_tenant = tenant_repo.get_tenant(db, "tenant_free_demo")
        if free_tenant is None:
            free_tenant = tenant_repo.create_tenant(
                db,
                tenant_id="tenant_free_demo",
                name="Acme Free Demo",
                email="free@acme.example.com",
            )

        pro_tenant = tenant_repo.get_tenant(db, "tenant_pro_demo")
        if pro_tenant is None:
            pro_tenant = tenant_repo.create_tenant(
                db,
                tenant_id="tenant_pro_demo",
                name="Beta Pro Demo",
                email="pro@beta.example.com",
            )
            tenant_repo.update_tenant_subscription(
                db,
                pro_tenant,
                plan_slug="pro",
                subscription_status="active",
                stripe_customer_id="cus_seed_pro_demo",
                stripe_subscription_id="sub_seed_pro_demo",
            )
            db.commit()

        meter_service.record_generate_usage(
            db,
            tenant_id="tenant_free_demo",
            idempotency_key="seed-free-001",
            request=GenerateRequest(
                prompt="Seeded Free tier call with cached + reasoning tokens",
                input_tokens=1_000,
                cached_input_tokens=500,
                output_tokens=250,
                reasoning_tokens=150,
            ),
        )
        meter_service.record_generate_usage(
            db,
            tenant_id="tenant_pro_demo",
            idempotency_key="seed-pro-001",
            request=GenerateRequest(
                prompt="Seeded Pro tier call",
                input_tokens=5_000,
                cached_input_tokens=2_000,
                output_tokens=1_000,
                reasoning_tokens=500,
            ),
        )

    print("Seed complete: tenants 'tenant_free_demo' (free) and 'tenant_pro_demo' (pro) ready.")


if __name__ == "__main__":
    seed()
