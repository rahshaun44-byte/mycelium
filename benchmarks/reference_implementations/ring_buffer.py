# benchmarks/reference_implementations/ring_buffer.py
"""Reference Implementation for T04 RingBuffer."""

from __future__ import annotations
from typing import Any, List


class RingBuffer:
    def __init__(self, capacity: int) -> None:
        if capacity < 1:
            raise ValueError("Capacity must be >= 1")
        self.capacity = capacity
        self._buf: List[Any] = [None] * capacity
        self._head = 0  # Read pointer (oldest)
        self._tail = 0  # Write pointer
        self._count = 0

    def push(self, item: Any, overwrite: bool = False) -> bool:
        if self._count == self.capacity:
            if not overwrite:
                return False
            # Overwrite oldest: advance head
            self._head = (self._head + 1) % self.capacity
            self._count -= 1

        self._buf[self._tail] = item
        self._tail = (self._tail + 1) % self.capacity
        self._count += 1
        return True

    def pop(self) -> Any:
        if self._count == 0:
            raise IndexError("pop from empty RingBuffer")
        item = self._buf[self._head]
        self._buf[self._head] = None
        self._head = (self._head + 1) % self.capacity
        self._count -= 1
        return item

    def peek(self) -> Any:
        if self._count == 0:
            raise IndexError("peek from empty RingBuffer")
        return self._buf[self._head]

    def is_empty(self) -> bool:
        return self._count == 0

    def is_full(self) -> bool:
        return self._count == self.capacity

    def size(self) -> int:
        return self._count
