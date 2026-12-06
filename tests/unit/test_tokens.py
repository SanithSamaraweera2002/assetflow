import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from assetflow.modules.identity.domain import (
    InvalidTokenError,
    hash_refresh_token,
    new_refresh_token,
    parse_refresh_token,
)
from assetflow.modules.identity.tokens import TokenService
from assetflow.platform.principal import Role
from tests.conftest import generate_pem


def make_service(
    pem: str,
    kid: str = "k1",
    *,
    retiring: dict[str, str] | None = None,
    audience: str = "aud",
    ttl_s: int = 600,
    now: datetime | None = None,
) -> TokenService:
    clock = (lambda: now) if now else (lambda: datetime.now(UTC))
    return TokenService(
        private_key_pem=pem,
        active_kid=kid,
        retiring_public_keys_pem=retiring or {},
        issuer="iss",
        audience=audience,
        ttl_s=ttl_s,
        clock=clock,
    )


def public_pem(private_pem: str) -> str:
    key = serialization.load_pem_private_key(private_pem.encode(), password=None)
    assert isinstance(key, Ed25519PrivateKey)
    return (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def issue(service: TokenService, role: Role = Role.TECHNICIAN) -> tuple[str, UUID, UUID]:
    user_id, tenant_id = uuid4(), uuid4()
    token = service.issue(user_id=user_id, tenant_id=tenant_id, role=role, token_version=3)
    return token, user_id, tenant_id


def test_round_trip_returns_principal() -> None:
    service = make_service(generate_pem())
    token, user_id, tenant_id = issue(service)
    principal = service.verify(token)
    assert (principal.user_id, principal.tenant_id) == (user_id, tenant_id)
    assert principal.role is Role.TECHNICIAN
    assert principal.token_version == 3


def test_header_carries_kid_and_eddsa() -> None:
    token, _, _ = issue(make_service(generate_pem(), kid="key-7"))
    header = json.loads(base64.urlsafe_b64decode(token.split(".")[0] + "=="))
    assert header["kid"] == "key-7"
    assert header["alg"] == "EdDSA"


def test_alg_none_is_rejected() -> None:
    service = make_service(generate_pem())
    header = b64(json.dumps({"alg": "none", "kid": "k1", "typ": "JWT"}).encode())
    now = int(datetime.now(UTC).timestamp())
    claims = {
        "iss": "iss", "aud": "aud", "sub": str(uuid4()), "tid": str(uuid4()), "role": "admin",
        "tv": 1, "iat": now, "nbf": now, "exp": now + 600, "jti": "x",
    }  # fmt: skip
    forged = f"{header}.{b64(json.dumps(claims).encode())}."
    with pytest.raises(InvalidTokenError):
        service.verify(forged)


def test_hs256_signed_with_public_key_is_rejected() -> None:
    """Classic algorithm-confusion attack: HMAC using the public key bytes as the secret."""
    pem = generate_pem()
    service = make_service(pem)
    header = b64(json.dumps({"alg": "HS256", "kid": "k1", "typ": "JWT"}).encode())
    now = int(datetime.now(UTC).timestamp())
    claims = {
        "iss": "iss", "aud": "aud", "sub": str(uuid4()), "tid": str(uuid4()), "role": "admin",
        "tv": 1, "iat": now, "nbf": now, "exp": now + 600, "jti": "x",
    }  # fmt: skip
    signing_input = f"{header}.{b64(json.dumps(claims).encode())}"
    mac = hmac.new(public_pem(pem).encode(), signing_input.encode(), hashlib.sha256).digest()
    with pytest.raises(InvalidTokenError):
        service.verify(f"{signing_input}.{b64(mac)}")


def test_unknown_kid_is_rejected() -> None:
    pem = generate_pem()
    token, _, _ = issue(make_service(pem, kid="other"))
    with pytest.raises(InvalidTokenError):
        make_service(pem, kid="k1").verify(token)


def test_expired_token_is_rejected() -> None:
    long_ago = datetime.now(UTC) - timedelta(hours=1)
    service = make_service(generate_pem(), ttl_s=60, now=long_ago)
    token, _, _ = issue(service)
    with pytest.raises(InvalidTokenError):
        service.verify(token)


def test_wrong_audience_is_rejected() -> None:
    pem = generate_pem()
    token, _, _ = issue(make_service(pem, audience="aud"))
    with pytest.raises(InvalidTokenError):
        make_service(pem, audience="someone-else").verify(token)


def test_tampered_payload_is_rejected() -> None:
    service = make_service(generate_pem())
    token, _, _ = issue(service, Role.REQUESTER)
    header, payload, signature = token.split(".")
    data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    data["role"] = "admin"
    forged_payload = b64(json.dumps(data).encode())
    with pytest.raises(InvalidTokenError):
        service.verify(f"{header}.{forged_payload}.{signature}")


def test_garbage_is_rejected() -> None:
    service = make_service(generate_pem())
    for junk in ("", "abc", "a.b.c", "....", "Bearer x"):
        with pytest.raises(InvalidTokenError):
            service.verify(junk)


def test_key_rotation_via_retiring_public_key() -> None:
    old_pem, new_pem = generate_pem(), generate_pem()
    old_token, _, _ = issue(make_service(old_pem, kid="old-1"))
    rotated = make_service(new_pem, kid="new-1", retiring={"old-1": public_pem(old_pem)})
    assert rotated.verify(old_token).role is Role.TECHNICIAN  # still valid during overlap
    after_overlap = make_service(new_pem, kid="new-1")
    with pytest.raises(InvalidTokenError):
        after_overlap.verify(old_token)  # old key removed
    new_token, _, _ = issue(rotated)
    assert rotated.verify(new_token)


def test_jwks_exposes_public_keys_only() -> None:
    old_pem, new_pem = generate_pem(), generate_pem()
    jwks = make_service(new_pem, kid="new-1", retiring={"old-1": public_pem(old_pem)}).jwks()
    assert {k["kid"] for k in jwks["keys"]} == {"new-1", "old-1"}
    for key in jwks["keys"]:
        assert key["kty"] == "OKP"
        assert key["crv"] == "Ed25519"
        assert len(base64.urlsafe_b64decode(key["x"] + "==")) == 32
        assert "d" not in key


def test_refresh_token_format_binds_tenant_and_hashes_deterministically() -> None:
    tenant_id = uuid4()
    raw = new_refresh_token(tenant_id)
    assert parse_refresh_token(raw) == tenant_id
    assert hash_refresh_token(raw) == hash_refresh_token(raw)
    assert hash_refresh_token(raw) != hash_refresh_token(new_refresh_token(tenant_id))
    assert len(hash_refresh_token(raw)) == 32


@pytest.mark.parametrize(
    "raw", ["", "nodot", "not-a-uuid.xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx", f"{uuid4()}.short"]
)
def test_malformed_refresh_tokens_are_rejected(raw: str) -> None:
    with pytest.raises(InvalidTokenError):
        parse_refresh_token(raw)
