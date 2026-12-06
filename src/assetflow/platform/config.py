"""Typed settings, validated at boot. Failure messages name fields, never values."""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDERS = {"changeme", "change-me", "secret", "password", "example"}
_MIN_KEY_LENGTH = 32


class ConfigError(RuntimeError):
    """Raised at boot when configuration is missing or invalid."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AF_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    env: Literal["dev", "test", "prod"] = "dev"
    database_url: SecretStr
    redis_url: SecretStr
    cursor_hmac_key: SecretStr
    cors_origins: list[str] = Field(default_factory=list)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    max_body_bytes: int = Field(default=1_048_576, ge=1_024, le=10_485_760)
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout_s: float = Field(default=5.0, gt=0, le=60)
    # Owner-role URL: used only by migrations, bootstrap and provisioning, never by the API.
    migration_database_url: SecretStr | None = None

    jwt_private_key_pem: SecretStr
    jwt_active_kid: str = Field(pattern=r"^[A-Za-z0-9._-]{1,64}$")
    jwt_retiring_public_keys: dict[str, str] = Field(default_factory=dict)
    jwt_issuer: str = "assetflow"
    jwt_audience: str = "assetflow-api"
    access_token_ttl_s: int = Field(default=600, ge=30, le=3600)
    refresh_token_ttl_s: int = Field(default=604_800, ge=300, le=2_592_000)
    refresh_reuse_grace_s: int = Field(default=10, ge=0, le=60)
    cookie_secure: bool = True
    login_ip_limit_per_min: int = Field(default=10, ge=1)
    login_identity_limit_per_min: int = Field(default=5, ge=1)
    refresh_ip_limit_per_min: int = Field(default=30, ge=1)
    user_limit_per_min: int = Field(default=300, ge=1)

    argon2_time_cost: int = Field(default=3, ge=1, le=10)
    argon2_memory_kib: int = Field(default=65_536, ge=1_024, le=1_048_576)
    argon2_parallelism: int = Field(default=4, ge=1, le=16)
    hash_concurrency: int = Field(default=4, ge=1, le=64)

    # Redis cache for report bodies; 0 turns it off. Staleness is bounded by this TTL at worst.
    report_cache_ttl_s: int = Field(default=60, ge=0, le=600)

    # Prometheus scrape token: /metrics answers 404 unless one is set. Worker port 0 = no endpoint.
    metrics_token: SecretStr | None = None
    worker_metrics_port: int = Field(default=9100, ge=0, le=65535)

    # Ticket triage. Without a key the keyword rules are used; the key is never logged.
    triage_provider: Literal["rules", "gemini"] = "rules"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = Field(default="gemini-3.1-flash-lite", pattern=r"^[A-Za-z0-9._-]{1,64}$")
    triage_confidence_threshold: float = Field(default=0.75, ge=0, le=1)
    triage_timeout_s: float = Field(default=15.0, gt=0, le=60)
    triage_min_interval_s: float = Field(default=4.0, ge=0, le=60)  # 15 requests a minute

    @field_validator("metrics_token", mode="before")
    @classmethod
    def _check_metrics_token(cls, value: object) -> object:
        if value is None or value == "":
            return None  # unset (compose passes an empty string): the endpoint stays off
        if isinstance(value, str) and len(value) < 16:
            raise ValueError("must be at least 16 characters")
        return value

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _check_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("must use the postgresql+asyncpg:// scheme")
        return value

    @field_validator("jwt_private_key_pem")
    @classmethod
    def _check_signing_key(cls, value: SecretStr) -> SecretStr:
        try:
            key = serialization.load_pem_private_key(
                value.get_secret_value().replace("\\n", "\n").encode(), password=None
            )
        except (ValueError, TypeError):
            raise ValueError("must be a PEM-encoded Ed25519 private key") from None
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("must be an Ed25519 private key")
        return value

    @field_validator("redis_url")
    @classmethod
    def _check_redis_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(("redis://", "rediss://")):
            raise ValueError("must use the redis:// or rediss:// scheme")
        return value

    @field_validator("cursor_hmac_key")
    @classmethod
    def _check_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if len(raw) < _MIN_KEY_LENGTH:
            raise ValueError(f"must be at least {_MIN_KEY_LENGTH} characters")
        if raw.lower() in _PLACEHOLDERS:
            raise ValueError("must not be a placeholder value")
        return value

    @field_validator("cors_origins")
    @classmethod
    def _check_origins(cls, value: list[str]) -> list[str]:
        for origin in value:
            parts = urlsplit(origin)
            if (
                parts.scheme not in {"http", "https"}
                or not parts.netloc
                or parts.path not in {"", "/"}
            ):
                raise ValueError(
                    "each origin must look like https://host[:port] (no wildcard, no path)"
                )
        return [origin.rstrip("/") for origin in value]

    @field_validator("gemini_api_key")
    @classmethod
    def _blank_key_is_none(cls, value: SecretStr | None) -> SecretStr | None:
        return value if value is not None and value.get_secret_value().strip() else None

    @model_validator(mode="after")
    def _check_triage(self) -> "Settings":
        if self.triage_provider == "gemini" and self.gemini_api_key is None:
            raise ValueError("gemini_api_key is required when triage_provider is gemini")
        return self

    @model_validator(mode="after")
    def _check_prod(self) -> "Settings":
        if self.env == "prod":
            if any(not o.startswith("https://") for o in self.cors_origins):
                raise ValueError("cors_origins must be https in prod")
            if not self.redis_url.get_secret_value().startswith("rediss://"):
                raise ValueError("redis_url must use rediss:// (TLS) in prod")
        return self

    @property
    def docs_enabled(self) -> bool:
        return self.env != "prod"

    @property
    def hsts_enabled(self) -> bool:
        return self.env == "prod"


def load_settings() -> Settings:
    """Load settings or raise ConfigError listing offending fields (values are never included)."""
    try:
        return Settings()
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'settings'}: {err['msg']}"
            for err in exc.errors(include_input=False, include_url=False, include_context=False)
        )
        raise ConfigError(f"invalid configuration: {problems}") from None


@lru_cache
def get_settings() -> Settings:
    return load_settings()
