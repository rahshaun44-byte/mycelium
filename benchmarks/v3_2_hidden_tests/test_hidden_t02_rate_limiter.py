# benchmarks/v3_2_hidden_tests/test_hidden_t02_rate_limiter.py
"""Hidden Independent Invariant Tests for T02 TokenBucketRateLimiter."""

import time
import pytest

try:
    from token_bucket_limiter import TokenBucketRateLimiter
except ImportError:
    pass


def test_hidden_limiter_initial_acquire():
    limiter = TokenBucketRateLimiter(capacity=5.0, fill_rate=1.0)
    assert limiter.acquire(3.0) is True
    assert limiter.get_available_tokens() <= 2.1
    assert limiter.acquire(2.0) is True
    # Bucket is empty; cannot acquire 1 token immediately
    assert limiter.acquire(1.0) is False


def test_hidden_limiter_refill_over_time():
    limiter = TokenBucketRateLimiter(capacity=2.0, fill_rate=10.0)  # 10 tokens/sec
    assert limiter.acquire(2.0) is True
    assert limiter.acquire(1.0) is False
    time.sleep(0.12)  # Refills ~1.2 tokens
    assert limiter.acquire(1.0) is True


def test_hidden_limiter_does_not_exceed_capacity():
    limiter = TokenBucketRateLimiter(capacity=3.0, fill_rate=100.0)
    time.sleep(0.05)
    assert limiter.get_available_tokens() <= 3.01
    assert limiter.acquire(3.0) is True
    assert limiter.acquire(1.0) is False


def test_hidden_limiter_reset():
    limiter = TokenBucketRateLimiter(capacity=4.0, fill_rate=1.0)
    assert limiter.acquire(4.0) is True
    assert limiter.acquire(1.0) is False
    limiter.reset()
    assert limiter.get_available_tokens() >= 3.9
    assert limiter.acquire(2.0) is True
