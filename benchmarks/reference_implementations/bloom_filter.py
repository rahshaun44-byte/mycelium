# benchmarks/reference_implementations/bloom_filter.py
"""Reference Implementation for T08 BloomFilter."""

from __future__ import annotations
import math
import hashlib
from typing import Any


class BloomFilter:
    def __init__(self, expected_elements: int, false_positive_rate: float) -> None:
        if expected_elements <= 0:
            raise ValueError("expected_elements must be > 0")
        if not (0.0 < false_positive_rate < 1.0):
            raise ValueError("false_positive_rate must be between 0 and 1")

        self.expected_elements = expected_elements
        self.false_positive_rate = false_positive_rate

        # Optimal bit array size m = - (n * ln(p)) / (ln(2)^2)
        self.size = max(1, int(math.ceil(- (expected_elements * math.log(false_positive_rate)) / (math.log(2) ** 2))))
        # Optimal hash functions k = (m / n) * ln(2)
        self.hash_count = max(1, int(round((self.size / expected_elements) * math.log(2))))
        self.bit_array = [0] * self.size

    def _hashes(self, item: Any) -> list[int]:
        item_bytes = str(item).encode("utf-8")
        h1 = int(hashlib.sha256(item_bytes).hexdigest(), 16)
        h2 = int(hashlib.sha384(item_bytes).hexdigest(), 16)
        # Double hashing scheme: g_i(x) = h1(x) + i * h2(x)
        return [(h1 + i * h2) % self.size for i in range(self.hash_count)]

    def add(self, item: Any) -> None:
        for idx in self._hashes(item):
            self.bit_array[idx] = 1

    def contains(self, item: Any) -> bool:
        for idx in self._hashes(item):
            if self.bit_array[idx] == 0:
                return False
        return True

    def clear(self) -> None:
        self.bit_array = [0] * self.size
