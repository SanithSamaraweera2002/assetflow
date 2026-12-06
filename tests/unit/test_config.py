from collections.abc import Callable
from pathlib import Path

import pytest

from assetflow.platform.config import ConfigError, Settings, load_settings


def test_valid_settings_load(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings()
    assert settings.env == "test"
    assert settings.docs_enabled is True
    assert settings.hsts_enabled is False


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("cursor_hmac_key", "too-short"),
        ("cursor_hmac_key", "example"),
        ("database_url", "postgresql://u:p@h/db"),
        ("redis_url", "http://h:6379"),
        ("cors_origins", ["*"]),
        ("cors_origins", ["http://localhost:5173/app"]),
        ("max_body_bytes", 10),
    ],
)
def test_invalid_values_are_rejected(
    make_settings: Callable[..., Settings], field: str, value: object
) -> None:
    with pytest.raises(ValueError, match=field):
        make_settings(**{field: value})


def test_prod_requires_https_origins_and_tls_redis(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(ValueError, match="https"):
        make_settings(env="prod", redis_url="rediss://h:6379/0")
    with pytest.raises(ValueError, match="rediss"):
        make_settings(env="prod", cors_origins=["https://app.example.com"])
    prod = make_settings(
        env="prod", redis_url="rediss://h:6379/0", cors_origins=["https://app.example.com/"]
    )
    assert prod.docs_enabled is False
    assert prod.hsts_enabled is True
    assert prod.cors_origins == ["https://app.example.com"]


def test_boot_fails_fast_without_leaking_values(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here
    for name in ("DATABASE_URL", "REDIS_URL", "CURSOR_HMAC_KEY"):
        monkeypatch.delenv(f"AF_{name}", raising=False)
    monkeypatch.setenv("AF_DATABASE_URL", "postgresql+asyncpg://u:hunter2pw@h/db")
    monkeypatch.setenv("AF_CURSOR_HMAC_KEY", "supersecret-but-short")

    with pytest.raises(ConfigError) as info:
        load_settings()

    message = str(info.value)
    assert "cursor_hmac_key" in message
    assert "redis_url" in message
    assert "hunter2pw" not in message
    assert "supersecret" not in message


def test_secrets_are_masked_in_repr(make_settings: Callable[..., Settings]) -> None:
    rendered = repr(make_settings())
    assert "u:p@" not in rendered
    assert "k" * 48 not in rendered


def test_gemini_needs_a_non_blank_key(make_settings: Callable[..., Settings]) -> None:
    assert make_settings(triage_provider="rules", gemini_api_key="").gemini_api_key is None
    with pytest.raises(ValueError, match="gemini_api_key"):
        make_settings(triage_provider="gemini", gemini_api_key="  ")
    assert make_settings(triage_provider="gemini", gemini_api_key="k").triage_provider == "gemini"


def test_metrics_token_is_off_when_empty_and_must_be_long_when_set(
    make_settings: Callable[..., Settings],
) -> None:
    assert make_settings(metrics_token="").metrics_token is None
    assert make_settings().metrics_token is None
    with pytest.raises(Exception, match="at least 16"):
        make_settings(metrics_token="short")
    assert make_settings(metrics_token="x" * 16).metrics_token is not None
