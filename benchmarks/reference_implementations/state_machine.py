# benchmarks/reference_implementations/state_machine.py
"""Reference Implementation for T09 StateMachine."""

from __future__ import annotations
from typing import Any, Callable, Dict, Optional, Tuple


class StateMachine:
    def __init__(self, initial_state: str) -> None:
        self._states: set[str] = {initial_state}
        self._current_state: str = initial_state
        # (from_state, event) -> (to_state, guard_fn)
        self._transitions: Dict[Tuple[str, str], Tuple[str, Optional[Callable[[Any], bool]]]] = {}

    def add_state(self, state: str) -> None:
        self._states.add(state)

    def add_transition(
        self,
        from_state: str,
        event: str,
        to_state: str,
        guard: Optional[Callable[[Any], bool]] = None,
    ) -> None:
        self._states.add(from_state)
        self._states.add(to_state)
        self._transitions[(from_state, event)] = (to_state, guard)

    def can_trigger(self, event: str, context: Any = None) -> bool:
        key = (self._current_state, event)
        if key not in self._transitions:
            return False
        _, guard = self._transitions[key]
        if guard is not None:
            try:
                return bool(guard(context))
            except Exception:
                return False
        return True

    def trigger(self, event: str, context: Any = None) -> bool:
        key = (self._current_state, event)
        if key not in self._transitions:
            return False
        to_state, guard = self._transitions[key]
        if guard is not None:
            try:
                if not guard(context):
                    return False
            except Exception:
                return False
        self._current_state = to_state
        return True

    def get_current_state(self) -> str:
        return self._current_state
