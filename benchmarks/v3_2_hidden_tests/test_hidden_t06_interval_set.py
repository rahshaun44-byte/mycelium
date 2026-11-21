# benchmarks/v3_2_hidden_tests/test_hidden_t06_interval_set.py
"""Hidden Independent Invariant Tests for T06 IntervalSet."""

import pytest

try:
    from interval_set import IntervalSet
except ImportError:
    pass


def test_hidden_interval_add_disjoint():
    iset = IntervalSet()
    iset.add_interval(1.0, 3.0)
    iset.add_interval(7.0, 9.0)
    assert iset.get_intervals() == [(1.0, 3.0), (7.0, 9.0)]
    assert iset.contains(2.0) is True
    assert iset.contains(5.0) is False
    assert iset.contains(8.0) is True
    assert iset.total_length() == pytest.approx(4.0)


def test_hidden_interval_overlapping_merge():
    iset = IntervalSet()
    iset.add_interval(1.0, 5.0)
    iset.add_interval(3.0, 8.0)
    assert iset.get_intervals() == [(1.0, 8.0)]
    assert iset.total_length() == pytest.approx(7.0)

    # Adjacent merge
    iset.add_interval(8.0, 10.0)
    assert iset.get_intervals() == [(1.0, 10.0)]
    assert iset.total_length() == pytest.approx(9.0)


def test_hidden_interval_split_by_removal():
    iset = IntervalSet()
    iset.add_interval(0.0, 10.0)
    # Punch a hole in the middle [3, 7]
    iset.remove_interval(3.0, 7.0)
    intervals = iset.get_intervals()
    assert len(intervals) == 2
    assert intervals[0] == (0.0, 3.0)
    assert intervals[1] == (7.0, 10.0)
    assert iset.contains(5.0) is False
    assert iset.contains(2.0) is True
    assert iset.contains(8.0) is True
    assert iset.total_length() == pytest.approx(6.0)
