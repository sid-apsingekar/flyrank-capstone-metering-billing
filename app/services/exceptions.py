"""Domain exceptions mapped cleanly to HTTP 4xx/5xx responses."""

from typing import Any


class AppError(Exception):
    """Base structured domain exception."""

    def __init__(
        self,
        *,
        status_code: int,
        error_code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message
        self.details = details or {}
        self.headers = headers or {}


class BadRequestError(AppError):
    """400 Bad Request."""

    def __init__(self, message: str, error_code: str = "bad_request") -> None:
        super().__init__(status_code=400, error_code=error_code, message=message)


class PaymentRequiredError(AppError):
    """402 Payment Required when subscription payment is past due or unpaid."""

    def __init__(self, message: str, *, plan: str, subscription_status: str) -> None:
        super().__init__(
            status_code=402,
            error_code="payment_required",
            message=message,
            details={"plan": plan, "subscription_status": subscription_status},
        )


class NotFoundError(AppError):
    """404 Not Found."""

    def __init__(self, message: str) -> None:
        super().__init__(status_code=404, error_code="not_found", message=message)


class ConflictError(AppError):
    """409 Conflict."""

    def __init__(self, message: str, error_code: str = "conflict") -> None:
        super().__init__(status_code=409, error_code=error_code, message=message)


class QuotaExceededError(AppError):
    """429 Too Many Requests when monthly API call or AI token quota is exceeded."""

    def __init__(
        self,
        *,
        metric: str,
        plan: str,
        used: int,
        requested: int,
        limit: int,
        retry_after_seconds: int = 3600,
    ) -> None:
        super().__init__(
            status_code=429,
            error_code="quota_exceeded",
            message=(
                f"Monthly {metric} quota exceeded for plan '{plan}': "
                f"current usage {used} + requested {requested} exceeds limit {limit}. "
                "Upgrade to 'pro' via POST /billing/checkout."
            ),
            details={
                "metric": metric,
                "plan": plan,
                "used": used,
                "requested": requested,
                "limit": limit,
            },
            headers={"Retry-After": str(retry_after_seconds)},
        )


class ServiceUnavailableError(AppError):
    """503 Service Unavailable (e.g., Stripe test keys missing in environment)."""

    def __init__(self, message: str) -> None:
        super().__init__(status_code=503, error_code="service_unavailable", message=message)
