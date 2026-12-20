"""Application configuration.

All configuration comes from environment variables (or a local ``.env`` file in development).
Settings are validated at startup: the process refuses to start with missing or unsafe values.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL

Environment = Literal["development", "test", "staging", "production"]

_PLACEHOLDER_MARKERS = ("change-me", "changeme", "secret", "password", "example")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Application ---------------------------------------------------------------------------
    environment: Environment = "development"
    app_name: str = "CallMind AI"
    app_version: str = "0.1.0"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = True
    secret_key: SecretStr = Field(min_length=32)
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    docs_enabled: bool | None = None
    api_v1_prefix: str = "/api/v1"
    health_check_timeout_seconds: float = Field(default=2.0, gt=0, le=30)

    # --- Authentication --------------------------------------------------------------------
    app_base_url: str = "http://localhost:5173"  # frontend origin used in emailed links
    jwt_issuer: str = "callmind"
    jwt_audience: str = "callmind-api"
    access_token_ttl_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_ttl_days: int = Field(default=30, ge=1, le=90)
    refresh_cookie_name: str = "callmind_refresh"
    cookie_secure: bool | None = None  # default: True everywhere except development/test
    password_reset_ttl_minutes: int = Field(default=30, ge=5, le=240)
    invite_ttl_hours: int = Field(default=72, ge=1, le=336)
    login_max_failures: int = Field(default=5, ge=3, le=20)
    login_lockout_minutes: int = Field(default=15, ge=1, le=1440)
    # Argon2id parameters (OWASP minimum: m=19 MiB, t=2, p=1). Raise on bigger machines.
    argon2_memory_kib: int = Field(default=19_456, ge=8_192)
    argon2_time_cost: int = Field(default=2, ge=1)
    argon2_parallelism: int = Field(default=1, ge=1)
    rate_limit_enabled: bool = True

    # --- Email -------------------------------------------------------------------------------
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = False
    smtp_use_ssl: bool = False
    email_from: str = "CallMind AI <no-reply@callmind.local>"
    email_enabled: bool = True

    # --- PostgreSQL ----------------------------------------------------------------------------
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "callmind"
    db_app_user: str = "callmind_app"
    db_app_password: SecretStr
    db_owner_user: str = "callmind_owner"
    db_owner_password: SecretStr | None = None
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout_seconds: float = Field(default=10.0, gt=0)
    db_statement_timeout_ms: int = Field(default=15_000, ge=0)

    # --- Redis ---------------------------------------------------------------------------------
    redis_url: str = "redis://localhost:6379/0"

    # --- Object storage ------------------------------------------------------------------------
    s3_endpoint_url: str | None = None
    s3_region: str = "ap-south-1"
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_bucket_recordings: str = "callmind-recordings"
    s3_force_path_style: bool = False
    # The endpoint browsers use for signed upload and playback URLs, when it differs from the one
    # the API uses (e.g. http://localhost:8333 locally, where the API reaches storage:8333).
    s3_public_endpoint_url: str | None = None

    # --- Recordings (Module 5) -------------------------------------------------------------
    upload_url_ttl_seconds: int = Field(default=3600, ge=300, le=6 * 3600)
    playback_url_ttl_seconds: int = Field(default=300, ge=30, le=300)  # REC-06: at most 5 min
    upload_multipart_threshold_mb: int = Field(default=64, ge=5, le=5 * 1024)
    upload_part_size_mb: int = Field(default=16, ge=5, le=512)
    upload_abandon_hours: int = Field(default=24, ge=1, le=24 * 7)
    max_call_duration_minutes: int = Field(default=240, ge=1, le=24 * 60)
    ffprobe_path: str = "ffprobe"
    ffmpeg_path: str = "ffmpeg"
    ffprobe_timeout_seconds: float = Field(default=120, gt=0, le=1800)
    logo_max_bytes: int = Field(default=1024 * 1024, ge=10 * 1024, le=5 * 1024 * 1024)

    # --- Background jobs (Celery) ----------------------------------------------------------
    celery_broker_url: str = "redis://localhost:6379/1"
    # "celery" sends tasks to the broker. "inline" runs them in the API process after the
    # response; only for tests and single-process development without a worker.
    task_dispatch: Literal["celery", "inline"] = "celery"
    job_max_attempts: int = Field(default=5, ge=1, le=20)
    job_stuck_minutes: int = Field(default=30, ge=5, le=24 * 60)
    session_cleanup_days: int = Field(default=30, ge=1, le=365)

    # --- Validators ----------------------------------------------------------------------------
    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [o.strip().rstrip("/") for o in value.split(",") if o.strip()]
        return value

    @field_validator(
        "s3_endpoint_url", "s3_public_endpoint_url", "smtp_username", "smtp_password", mode="before"
    )
    @classmethod
    def _empty_endpoint_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @model_validator(mode="after")
    def _production_safety(self) -> Settings:
        if self.environment in ("staging", "production"):
            key = self.secret_key.get_secret_value().lower()
            if any(marker in key for marker in _PLACEHOLDER_MARKERS):
                raise ValueError("SECRET_KEY looks like a placeholder; generate a random value")
            if "*" in self.cors_origins:
                raise ValueError("CORS_ORIGINS must not contain '*' outside development")
            if any(o.startswith("http://") for o in self.cors_origins):
                raise ValueError("CORS_ORIGINS must use https:// outside development")
            if not self.app_base_url.startswith("https://"):
                raise ValueError("APP_BASE_URL must use https:// outside development")
            if self.cookie_secure is False:
                raise ValueError("COOKIE_SECURE cannot be disabled outside development")
            if self.task_dispatch != "celery":
                raise ValueError("TASK_DISPATCH must be 'celery' outside development")
        return self

    # --- Derived values ------------------------------------------------------------------------
    @property
    def storage_cors_origins(self) -> list[str]:
        """Origins allowed to upload to and play from the bucket directly."""
        origins = {self.app_base_url.rstrip("/"), *self.cors_origins}
        return sorted(o for o in origins if o and o != "*")

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.environment not in ("development", "test")

    @property
    def show_docs(self) -> bool:
        return self.docs_enabled if self.docs_enabled is not None else not self.is_production

    @property
    def database_url(self) -> URL:
        """Runtime connection (least-privilege app role; RLS enforced)."""
        return URL.create(
            "postgresql+asyncpg",
            username=self.db_app_user,
            password=self.db_app_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )

    @property
    def migration_database_url(self) -> URL:
        """Owner connection, used only for migrations and administrative tasks."""
        if self.db_owner_password is None:
            raise RuntimeError("DB_OWNER_PASSWORD is required for migrations")
        return URL.create(
            "postgresql+asyncpg",
            username=self.db_owner_user,
            password=self.db_owner_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
