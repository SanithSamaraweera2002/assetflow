from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from assetflow.modules.identity.passwords import PasswordService
from assetflow.platform.pagination import CursorCodec, InvalidCursorError, fingerprint
from assetflow.platform.policy import RULES, Action, can
from assetflow.platform.principal import Principal, Role

# ---- passwords ----------------------------------------------------------------------------


@pytest.fixture
def passwords() -> PasswordService:
    return PasswordService(time_cost=1, memory_kib=1024, parallelism=1, concurrency=2)


async def test_hash_is_argon2id_and_verifies(passwords: PasswordService) -> None:
    hashed = await passwords.hash("a long enough password")
    assert hashed.startswith("$argon2id$")
    assert await passwords.verify(hashed, "a long enough password")
    assert not await passwords.verify(hashed, "a different password")


async def test_same_password_gets_different_salts(passwords: PasswordService) -> None:
    assert await passwords.hash("same password!!") != await passwords.hash("same password!!")


async def test_garbage_hash_does_not_raise(passwords: PasswordService) -> None:
    assert not await passwords.verify("not-a-hash", "whatever")


async def test_needs_rehash_when_parameters_change(passwords: PasswordService) -> None:
    hashed = await passwords.hash("a long enough password")
    stronger = PasswordService(time_cost=2, memory_kib=2048, parallelism=1, concurrency=1)
    assert not passwords.needs_rehash(hashed)
    assert stronger.needs_rehash(hashed)


# ---- policy -------------------------------------------------------------------------------


def principal(role: Role) -> Principal:
    return Principal(user_id=uuid4(), tenant_id=uuid4(), role=role, token_version=1)


def test_every_action_has_a_rule() -> None:
    assert set(RULES) == set(Action)


def test_owner_rule_applies_only_to_own_record() -> None:
    requester = principal(Role.REQUESTER)
    assert can(requester, Action.USER_READ, owner_id=requester.user_id)
    assert not can(requester, Action.USER_READ, owner_id=uuid4())
    assert not can(requester, Action.USER_READ)
    assert not can(requester, Action.USER_UPDATE, owner_id=requester.user_id)


def test_privileged_actions_are_never_open_to_readers_or_requesters() -> None:
    for action, rule in RULES.items():
        if rule.privileged:
            assert rule.roles <= frozenset({Role.ADMIN, Role.TECHNICIAN}), action


# ---- pagination cursor --------------------------------------------------------------------

CODEC = CursorCodec(b"k" * 32)


@given(st.lists(st.text(max_size=40), max_size=4), st.text(max_size=20))
def test_cursor_round_trip(values: list[str], query: str) -> None:
    assert CODEC.decode(CODEC.encode(query=query, values=values), query=query) == values


@given(st.integers(min_value=0, max_value=200), st.text(min_size=1, max_size=1))
def test_any_mutation_of_a_cursor_is_rejected(position: int, replacement: str) -> None:
    token = CODEC.encode(query="q", values=["2026-01-01T00:00:00+00:00", "abc"])
    index = position % len(token)
    if token[index] == replacement:
        return
    mutated = token[:index] + replacement + token[index + 1 :]
    with pytest.raises(InvalidCursorError):
        CODEC.decode(mutated, query="q")


def test_cursor_cannot_be_reused_for_another_query() -> None:
    token = CODEC.encode(query=fingerprint(sort="a", role="admin"), values=["x"])
    with pytest.raises(InvalidCursorError):
        CODEC.decode(token, query=fingerprint(sort="a", role="auditor"))


def test_cursor_signed_with_another_key_is_rejected() -> None:
    token = CursorCodec(b"z" * 32).encode(query="q", values=["x"])
    with pytest.raises(InvalidCursorError):
        CODEC.decode(token, query="q")


@pytest.mark.parametrize("junk", ["", ".", "a.b", "a.b.c", "!!!.???"])
def test_junk_cursors_are_rejected(junk: str) -> None:
    with pytest.raises(InvalidCursorError):
        CODEC.decode(junk, query="q")
