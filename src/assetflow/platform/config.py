"""Typed settings, validated at boot. Failure messages name fields, never values."""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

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

    @field_validator("database_url")
    @classmethod
    def _check_database_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("must use the postgresql+asyncpg:// scheme")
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
