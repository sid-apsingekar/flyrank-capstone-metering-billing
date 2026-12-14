"""Repository for Plan and Tenant persistence."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.pricing import PLANS
from app.models.billing import Plan, Tenant, utc_now


def ensure_plans_exist(db: Session) -> None:
    """Idempotently ensure Free and Pro plan rows exist."""
    existing = {row.slug for row in db.scalars(select(Plan)).all()}
    added = False
    for spec in PLANS.values():
        if spec.slug not in existing:
            db.add(
                Plan(
                    slug=spec.slug,
                    name=spec.name,
                    api_calls_limit=spec.api_calls_limit,
                    ai_tokens_limit=spec.ai_tokens_limit,
                    monthly_price_cents=spec.monthly_price_cents,
                )
            )
            added = True
    if added:
        db.flush()


def get_plan(db: Session, slug: str) -> Plan | None:
    """Fetch plan definition by slug."""
    return db.get(Plan, slug)


def list_plans(db: Session) -> list[Plan]:
    """List all configured subscription plans."""
    ensure_plans_exist(db)
    return list(db.scalars(select(Plan).order_by(Plan.monthly_price_cents.asc())).all())


def get_tenant(db: Session, tenant_id: str, *, for_update: bool = False) -> Tenant | None:
    """Fetch tenant by ID, optionally locking row on PostgreSQL."""
    stmt = select(Tenant).where(Tenant.id == tenant_id)
    if for_update and db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def get_tenant_by_stripe_customer(db: Session, stripe_customer_id: str) -> Tenant | None:
    """Find tenant associated with a Stripe customer ID."""
    return db.scalar(select(Tenant).where(Tenant.stripe_customer_id == stripe_customer_id))


def get_tenant_by_stripe_subscription(db: Session, stripe_subscription_id: str) -> Tenant | None:
    """Find tenant associated with a Stripe subscription ID."""
    return db.scalar(select(Tenant).where(Tenant.stripe_subscription_id == stripe_subscription_id))


def create_tenant(db: Session, *, tenant_id: str, name: str, email: str) -> Tenant:
    """Create a new tenant on the Free plan."""
    ensure_plans_exist(db)
    tenant = Tenant(
        id=tenant_id,
        name=name,
        email=email,
        plan_slug="free",
        subscription_status="active",
    )
    db.add(tenant)
    db.commit()
    db.refresh(tenant)
    return tenant


def update_tenant_subscription(
    db: Session,
    tenant: Tenant,
    *,
    plan_slug: str | None = None,
    subscription_status: str | None = None,
    stripe_customer_id: str | None = None,
    stripe_subscription_id: str | None = None,
) -> Tenant:
    """Update tenant's plan or Stripe subscription state."""
    ensure_plans_exist(db)
    if plan_slug is not None:
        tenant.plan_slug = plan_slug
    if subscription_status is not None:
        tenant.subscription_status = subscription_status
    if stripe_customer_id is not None:
        tenant.stripe_customer_id = stripe_customer_id
    if stripe_subscription_id is not None:
        tenant.stripe_subscription_id = stripe_subscription_id
    tenant.updated_at = utc_now()
    db.add(tenant)
    return tenant
