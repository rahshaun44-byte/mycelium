# benchmarks/v3_2_hidden_tests/test_hidden_t09_state_machine.py
"""Hidden Independent Invariant Tests for T09 StateMachine."""

import pytest

try:
    from state_machine import StateMachine
except ImportError:
    pass


def test_hidden_state_machine_transitions():
    sm = StateMachine(initial_state="LOCKED")
    sm.add_state("UNLOCKED")
    sm.add_transition("LOCKED", "COIN", "UNLOCKED")
    sm.add_transition("UNLOCKED", "PUSH", "LOCKED")

    assert sm.get_current_state() == "LOCKED"
    assert sm.can_trigger("COIN") is True
    assert sm.can_trigger("PUSH") is False

    assert sm.trigger("COIN") is True
    assert sm.get_current_state() == "UNLOCKED"
    assert sm.trigger("PUSH") is True
    assert sm.get_current_state() == "LOCKED"


def test_hidden_state_machine_guard_conditions():
    sm = StateMachine(initial_state="IDLE")
    sm.add_state("ACTIVE")

    # Transition allowed only if authenticated is True
    sm.add_transition("IDLE", "START", "ACTIVE", guard=lambda ctx: ctx.get("auth", False))

    # Trigger with auth=False should fail
    try:
        res = sm.trigger("START", {"auth": False})
        assert res is False
    except Exception:
        pass  # Raising an exception on failed guard is also compliant
    assert sm.get_current_state() == "IDLE"

    # Trigger with auth=True should succeed
    res = sm.trigger("START", {"auth": True})
    assert res is True
    assert sm.get_current_state() == "ACTIVE"


def test_hidden_state_machine_illegal_transition():
    sm = StateMachine(initial_state="S1")
    sm.add_state("S2")
    sm.add_transition("S1", "GO", "S2")

    try:
        res = sm.trigger("NONEXISTENT_EVENT")
        assert res is False
    except Exception:
        pass  # Raising exception on invalid event is valid
    assert sm.get_current_state() == "S1"
