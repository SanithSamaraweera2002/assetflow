"""Shared fixtures. Settings are built explicitly (never from the developer's .env)."""

from collections.abc import Callable
from typing import Any

import pytest

from assetflow.platform.config import Settings

TEST_KEY = "k" * 48


@pytest.fixture
def make_settings() -> Callable[..., Settings]:
    def factory(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "env": "test",
            "database_url": "postgresql+asyncpg://u:p@127.0.0.1:1/db",
            "redis_url": "redis://127.0.0.1:1/0",
            "cursor_hmac_key": TEST_KEY,
            "cors_origins": ["http://localhost:5173"],
        }
        values.update(overrides)
        return Settings(_env_file=None, **values)

    return factory
