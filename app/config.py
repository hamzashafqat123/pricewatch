"""Application settings, loaded from environment variables (prefix PRICEWATCH_) or a .env file."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PRICEWATCH_", env_file=".env", extra="ignore")

    # Data
    database_url: str = "sqlite+aiosqlite:///./pricewatch.db"

    # Scheduler
    scheduler_enabled: bool = True
    check_interval_minutes: float = Field(15, gt=0)
    scheduler_initial_delay_seconds: float = Field(10, ge=0)
    check_concurrency: int = Field(4, ge=1)

    # Alert rules
    drop_alert_percent: float = Field(10.0, gt=0, le=100)

    # Polite fetching
    user_agent: str = "PriceWatch/1.0 (+portfolio demo)"
    rate_limit_seconds: float = Field(1.0, ge=0)
    request_timeout_seconds: float = Field(10.0, gt=0)
    robots_cache_seconds: float = Field(3600, ge=0)
    max_page_bytes: int = Field(2_000_000, gt=0)

    # Demo store (served by this app)
    public_base_url: str = "http://127.0.0.1:8102"
    demo_price_step_minutes: int = Field(10, ge=1)

    # Optional notifiers (log notifier is always on)
    webhook_url: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_to: str | None = None  # comma-separated
    smtp_starttls: bool = True

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
