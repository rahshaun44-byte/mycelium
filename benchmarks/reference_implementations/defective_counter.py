# benchmarks/reference_implementations/bounded_counter.py
"""Reference Implementation for BoundedCounter (Defect Trial)."""

from __future__ import annotations


class BoundedCounter:
    def __init__(self, max_value: int) -> None:
        if max_value < 1:
            raise ValueError("max_value must be >= 1")
        self.max_val = max_value
        self.val = 0

    def inc(self, amount: int = 1) -> int:
        if self.val + amount > self.max_val:
            raise OverflowError(f"Counter exceeded maximum capacity of {self.max_val}")
        self.val += amount
        return self.val

    def increment(self, amount: int = 1) -> int:
        return self.inc(amount)

    def get_value(self) -> int:
        return self.val

    def reset(self) -> None:
        self.val = 0
