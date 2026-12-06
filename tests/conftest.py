"""Shared fixtures. Settings are built explicitly (never from the developer's .env)."""

from collections.abc import Callable
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from assetflow.platform.config import Settings

TEST_KEY = "k" * 48


def generate_pem() -> str:
    return (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


TEST_PEM = generate_pem()


@pytest.fixture
def make_settings() -> Callable[..., Settings]:
    def factory(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "env": "test",
            "database_url": "postgresql+asyncpg://u:p@127.0.0.1:1/db",
            "redis_url": "redis://127.0.0.1:1/0",
            "cursor_hmac_key": TEST_KEY,
            "cors_origins": ["http://localhost:5173"],
            "jwt_private_key_pem": TEST_PEM,
            "jwt_active_kid": "test-1",
            "cookie_secure": False,
            # Cheap hashing and generous limits for tests; limit tests override these.
            "argon2_time_cost": 1,
            "argon2_memory_kib": 1024,
            "argon2_parallelism": 1,
            "login_ip_limit_per_min": 100_000,
            "login_identity_limit_per_min": 100_000,
            "refresh_ip_limit_per_min": 100_000,
            "user_limit_per_min": 100_000,
        }
        values.update(overrides)
        return Settings(_env_file=None, **values)

    return factory
