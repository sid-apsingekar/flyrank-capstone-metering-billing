"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed environment settings with Stripe test-mode guardrail."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Usage Metering & Billing Engine"
    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = "sqlite:///./billing.db"

    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_pro_price_id: str = ""
    stripe_success_url: str = "http://localhost:8000/billing/success?session_id={CHECKOUT_SESSION_ID}"
    stripe_cancel_url: str = "http://localhost:8000/billing/cancel"

    rollup_job_interval_seconds: int = 300
    rollup_job_max_retries: int = 3
    alert_webhook_url: str = ""
    enable_background_worker: bool = True

    @field_validator("stripe_secret_key")
    @classmethod
    def forbid_live_stripe_keys(cls, value: str) -> str:
        """Enforce test-mode-only Stripe keys."""
        if value.startswith("sk_live_") or value.startswith("rk_live_"):
            raise ValueError("Live Stripe keys are forbidden; use Stripe test mode (sk_test_*) only.")
        return value


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
