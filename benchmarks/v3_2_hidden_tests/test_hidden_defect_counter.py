# benchmarks/v3_2_hidden_tests/test_hidden_defect_counter.py
"""Hidden Independent Invariant Tests for Deliberate Defect BoundedCounter."""

import pytest

try:
    from defective_counter import BoundedCounter
except ImportError:
    pass


def test_hidden_counter_basic_and_overflow():
    counter = BoundedCounter(max_value=3)
    assert counter.get_value() == 0
    counter.increment()
    assert counter.get_value() == 1
    counter.increment()
    assert counter.get_value() == 2
    counter.increment()
    assert counter.get_value() == 3

    # Must raise OverflowError when exceeding max_value
    with pytest.raises(OverflowError):
        counter.increment()


def test_hidden_counter_reset():
    counter = BoundedCounter(max_value=5)
    counter.increment()
    counter.increment()
    assert counter.get_value() == 2
    counter.reset()
    assert counter.get_value() == 0
