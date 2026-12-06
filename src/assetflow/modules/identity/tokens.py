"""EdDSA access tokens with `kid` rotation; the algorithm is pinned, never read from the token."""

import base64
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from assetflow.modules.identity.domain import InvalidTokenError
from assetflow.platform.principal import Principal, Role

_ALGORITHM = "EdDSA"
_LEEWAY_S = 5


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _raw_public(key: Ed25519PublicKey) -> bytes:
    return key.public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )


class TokenService:
    def __init__(
        self,
        *,
        private_key_pem: str,
        active_kid: str,
        retiring_public_keys_pem: dict[str, str],
        issuer: str,
        audience: str,
        ttl_s: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        loaded = serialization.load_pem_private_key(
            private_key_pem.replace("\\n", "\n").encode(), password=None
        )
        if not isinstance(loaded, Ed25519PrivateKey):
            raise TypeError("signing key must be Ed25519")
        self._signing_key = loaded
        self._active_kid = active_kid
        self._public_keys: dict[str, Ed25519PublicKey] = {active_kid: loaded.public_key()}
        for kid, pem in retiring_public_keys_pem.items():
            public = serialization.load_pem_public_key(pem.replace("\\n", "\n").encode())
            if not isinstance(public, Ed25519PublicKey):
                raise TypeError(f"retiring key '{kid}' must be Ed25519")
            self._public_keys[kid] = public
        self._issuer = issuer
        self._audience = audience
        self._ttl = ttl_s
        self._clock = clock

    @property
    def ttl_s(self) -> int:
        return self._ttl

    def issue(self, *, user_id: UUID, tenant_id: UUID, role: Role, token_version: int) -> str:
        now = self._clock()
        claims: dict[str, Any] = {
            "iss": self._issuer,
            "aud": self._audience,
            "sub": str(user_id),
            "tid": str(tenant_id),
            "role": role.value,
            "tv": token_version,
            "iat": now,
            "nbf": now,
            "exp": now + timedelta(seconds=self._ttl),
            "jti": str(uuid.uuid4()),
        }
        return jwt.encode(
            claims, self._signing_key, algorithm=_ALGORITHM, headers={"kid": self._active_kid}
        )

    def verify(self, token: str) -> Principal:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            public_key = self._public_keys.get(kid) if isinstance(kid, str) else None
            if public_key is None:
                raise InvalidTokenError
            claims = jwt.decode(
                token,
                public_key,
                algorithms=[_ALGORITHM],  # pinned: defeats alg=none and HS/EdDSA confusion
                audience=self._audience,
                issuer=self._issuer,
                leeway=_LEEWAY_S,
                options={"require": ["exp", "iat", "nbf", "iss", "aud", "sub", "tid", "jti"]},
            )
            return Principal(
                user_id=UUID(claims["sub"]),
                tenant_id=UUID(claims["tid"]),
                role=Role(claims["role"]),
                token_version=int(claims["tv"]),
            )
        except (jwt.PyJWTError, KeyError, ValueError, TypeError) as exc:
            raise InvalidTokenError from exc

    def jwks(self) -> dict[str, list[dict[str, str]]]:
        return {
            "keys": [
                {
                    "kty": "OKP",
                    "crv": "Ed25519",
                    "alg": _ALGORITHM,
                    "use": "sig",
                    "kid": kid,
                    "x": _b64url(_raw_public(key)),
                }
                for kid, key in self._public_keys.items()
            ]
        }
