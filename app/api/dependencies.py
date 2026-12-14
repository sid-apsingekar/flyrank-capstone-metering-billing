"""FastAPI dependencies for resolving tenant identity and idempotency headers."""

from fastapi import Header, Query

from app.services.exceptions import BadRequestError


def resolve_tenant_id(
    body_or_query_tenant_id: str | None,
    header_tenant_id: str | None,
) -> str:
    """Resolve and validate tenant_id from header and/or payload/query."""
    cleaned_header = header_tenant_id.strip() if header_tenant_id else None
    cleaned_param = body_or_query_tenant_id.strip() if body_or_query_tenant_id else None

    if cleaned_header and cleaned_param and cleaned_header != cleaned_param:
        raise BadRequestError(
            "X-Tenant-ID header does not match tenant_id parameter.",
            error_code="tenant_mismatch",
        )
    resolved = cleaned_header or cleaned_param
    if not resolved:
        raise BadRequestError(
            "Missing tenant identifier: provide X-Tenant-ID header or tenant_id.",
            error_code="missing_tenant_id",
        )
    return resolved


def require_idempotency_key(
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> str:
    """Require a non-empty Idempotency-Key header on billable endpoints."""
    if not idempotency_key or not idempotency_key.strip():
        raise BadRequestError(
            "Missing or empty Idempotency-Key header.",
            error_code="missing_idempotency_key",
        )
    return idempotency_key.strip()


def get_usage_tenant_id(
    tenant_id: str | None = Query(default=None),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
) -> str:
    """Resolve tenant_id from query string or X-Tenant-ID header for GET /usage."""
    return resolve_tenant_id(tenant_id, x_tenant_id)
