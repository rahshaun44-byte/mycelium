# benchmarks/reference_implementations/token_bucket_limiter.py
"""Reference Implementation for T02 TokenBucketRateLimiter."""

from __future__ import annotations
import time


class TokenBucketRateLimiter:
    def __init__(self, capacity: float, fill_rate: float) -> None:
        self.capacity = float(capacity)
        self.fill_rate = float(fill_rate)
        self.tokens = float(capacity)
        self.last_update = time.monotonic()

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self.last_update
        self.last_update = now
        self.tokens = min(self.capacity, self.tokens + elapsed * self.fill_rate)

    def acquire(self, tokens: float = 1.0) -> bool:
        self._refill()
        if self.tokens >= tokens:
            self.tokens -= tokens
            return True
        return False

    def get_available_tokens(self) -> float:
        self._refill()
        return self.tokens

    def reset(self) -> None:
        self.tokens = self.capacity
        self.last_update = time.monotonic()
