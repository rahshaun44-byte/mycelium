# benchmarks/v3_2_hidden_tests/test_hidden_t01_lru_cache.py
"""Hidden Independent Invariant Tests for T01 LRUCache."""

import pytest
import sys
from pathlib import Path

# Dynamic import helper is injected by the runner when testing worktrees
try:
    from lru_cache import LRUCache
except ImportError:
    pass


def test_hidden_lru_basic_get_put():
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    assert cache.get("a") == 1
    assert cache.get("b") == 2
    assert cache.get("nonexistent") is None


def test_hidden_lru_eviction_order():
    cache = LRUCache(2)
    cache.put("k1", "v1")
    cache.put("k2", "v2")
    # Access k1 so k2 becomes least recently used
    _ = cache.get("k1")
    cache.put("k3", "v3")  # Should evict k2
    assert cache.get("k2") is None
    assert cache.get("k1") == "v1"
    assert cache.get("k3") == "v3"


def test_hidden_lru_update_key_preserves_capacity_and_promotes():
    cache = LRUCache(2)
    cache.put(10, "ten")
    cache.put(20, "twenty")
    cache.put(10, "ten_updated")  # Update existing key
    assert cache.size() == 2
    cache.put(30, "thirty")  # Should evict 20, keeping 10 and 30
    assert cache.get(20) is None
    assert cache.get(10) == "ten_updated"
    assert cache.get(30) == "thirty"


def test_hidden_lru_clear_and_size():
    cache = LRUCache(3)
    assert cache.size() == 0
    cache.put("x", 100)
    cache.put("y", 200)
    assert cache.size() == 2
    cache.clear()
    assert cache.size() == 0
    assert cache.get("x") is None
    assert cache.get("y") is None


def test_hidden_lru_zero_capacity_noop():
    cache = LRUCache(0)
    cache.put("a", 1)
    assert cache.get("a") is None
    assert cache.size() == 0
