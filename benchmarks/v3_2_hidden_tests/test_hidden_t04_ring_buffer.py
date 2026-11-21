# benchmarks/v3_2_hidden_tests/test_hidden_t04_ring_buffer.py
"""Hidden Independent Invariant Tests for T04 RingBuffer."""

import pytest

try:
    from ring_buffer import RingBuffer
except ImportError:
    pass


def test_hidden_ring_buffer_fifo_order():
    buf = RingBuffer(3)
    assert buf.is_empty() is True
    assert buf.size() == 0

    assert buf.push("a") is True
    assert buf.push("b") is True
    assert buf.peek() == "a"
    assert buf.pop() == "a"
    assert buf.pop() == "b"
    assert buf.is_empty() is True


def test_hidden_ring_buffer_full_reject_and_overwrite():
    buf = RingBuffer(2)
    buf.push(1)
    buf.push(2)
    assert buf.is_full() is True

    # Without overwrite, push fails
    assert buf.push(3, overwrite=False) is False
    assert buf.size() == 2

    # With overwrite, oldest (1) is dropped, 3 is accepted
    assert buf.push(3, overwrite=True) is True
    assert buf.size() == 2
    assert buf.pop() == 2
    assert buf.pop() == 3


def test_hidden_ring_buffer_empty_exceptions():
    buf = RingBuffer(2)
    with pytest.raises(IndexError):
        buf.pop()
    with pytest.raises(IndexError):
        buf.peek()


def test_hidden_ring_buffer_wraparound_continuity():
    buf = RingBuffer(3)
    for cycle in range(10):
        assert buf.push(cycle * 10) is True
        assert buf.push(cycle * 10 + 1) is True
        assert buf.pop() == cycle * 10
        assert buf.pop() == cycle * 10 + 1
    assert buf.is_empty() is True
