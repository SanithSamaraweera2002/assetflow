"""Pure state-machine properties: no database needed."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from assetflow.modules.assets.domain import (
    TRANSITIONS,
    AssetState,
    IllegalTransitionError,
    UseAssignmentCommandError,
    check_transition,
)

STATES = list(AssetState)


def test_every_state_has_an_entry_and_disposed_is_final() -> None:
    assert set(TRANSITIONS) == set(AssetState)
    assert TRANSITIONS[AssetState.DISPOSED] == frozenset()


def test_every_state_is_reachable_from_procured() -> None:
    reachable = {AssetState.PROCURED}
    frontier = [AssetState.PROCURED]
    while frontier:
        for nxt in TRANSITIONS[frontier.pop()]:
            if nxt not in reachable:
                reachable.add(nxt)
                frontier.append(nxt)
    assert reachable == set(AssetState)


@given(st.sampled_from(STATES), st.sampled_from(STATES))
def test_check_transition_agrees_with_the_table(a: AssetState, b: AssetState) -> None:
    if b not in TRANSITIONS[a]:
        with pytest.raises(IllegalTransitionError) as caught:
            check_transition(a, b)
        assert set(caught.value.allowed) == set(TRANSITIONS[a])
    elif b is AssetState.ASSIGNED or (a is AssetState.ASSIGNED and b is AssetState.IN_STOCK):
        with pytest.raises(UseAssignmentCommandError):
            check_transition(a, b)
    else:
        check_transition(a, b)


@given(st.lists(st.sampled_from(STATES), max_size=30))
def test_any_walk_that_check_transition_accepts_is_a_path_in_the_table(
    walk: list[AssetState],
) -> None:
    state = AssetState.PROCURED
    for target in walk:
        try:
            check_transition(state, target)
        except (IllegalTransitionError, UseAssignmentCommandError):
            continue
        assert target in TRANSITIONS[state]
        state = target
