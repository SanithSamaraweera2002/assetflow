"""Keyset pagination: HMAC-signed opaque cursors bound to the sort and filters they came from."""

import base64
import hashlib
import hmac
import json
from typing import Any

from pydantic import BaseModel


class InvalidCursorError(ValueError):
    """The cursor is malformed, forged, or was issued for a different query."""


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


def fingerprint(**parts: Any) -> str:
    canonical = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class CursorCodec:
    def __init__(self, key: bytes) -> None:
        self._key = key

    def _sign(self, payload: bytes) -> bytes:
        return hmac.new(self._key, payload, hashlib.sha256).digest()

    def encode(self, *, query: str, values: list[str]) -> str:
        payload = json.dumps({"q": query, "v": values}, separators=(",", ":")).encode()
        return f"{_b64(payload)}.{_b64(self._sign(payload))}"

    def decode(self, token: str, *, query: str) -> list[str]:
        try:
            payload_part, signature_part = token.split(".")
            payload = _unb64(payload_part)
            signature = _unb64(signature_part)
            if not hmac.compare_digest(signature, self._sign(payload)):
                raise InvalidCursorError("bad signature")
            data = json.loads(payload)
            values = data["v"]
            issued_for = data["q"]
        except (ValueError, KeyError, TypeError) as exc:
            raise InvalidCursorError("malformed cursor") from exc
        if issued_for != query or not isinstance(values, list):
            raise InvalidCursorError("cursor does not match this query")
        return [str(v) for v in values]
