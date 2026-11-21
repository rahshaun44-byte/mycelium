# benchmarks/v3_2_hidden_tests/test_hidden_t10_priority_queue.py
"""Hidden Independent Invariant Tests for T10 PriorityWorkloadQueue."""

import pytest

try:
    from priority_workload_queue import PriorityWorkloadQueue
except ImportError:
    pass


def test_hidden_queue_priority_order():
    pq = PriorityWorkloadQueue(max_size=10)
    pq.enqueue("low_task", priority=3, payload="data_low")
    pq.enqueue("crit_task", priority=0, payload="data_crit")
    pq.enqueue("high_task", priority=1, payload="data_high")

    t1, p1, d1 = pq.dequeue()
    assert t1 == "crit_task" and p1 == 0

    t2, p2, d2 = pq.dequeue()
    assert t2 == "high_task" and p2 == 1

    t3, p3, d3 = pq.dequeue()
    assert t3 == "low_task" and p3 == 3


def test_hidden_queue_fifo_tie_breaking():
    pq = PriorityWorkloadQueue(max_size=5)
    pq.enqueue("item_first", priority=1)
    pq.enqueue("item_second", priority=1)
    pq.enqueue("item_third", priority=1)

    t1, _, _ = pq.dequeue()
    t2, _, _ = pq.dequeue()
    t3, _, _ = pq.dequeue()

    assert t1 == "item_first"
    assert t2 == "item_second"
    assert t3 == "item_third"


def test_hidden_queue_aging_prevents_starvation():
    pq = PriorityWorkloadQueue(max_size=5)
    pq.enqueue("old_low_prio", priority=2)
    # Age by 2 boosts priority from 2 to 0
    pq.age_tasks(priority_boost=2)

    pq.enqueue("new_medium_prio", priority=1)

    # The aged task now has priority 0 and should dequeue before the new medium priority task
    t, p, _ = pq.dequeue()
    assert t == "old_low_prio"
    assert p == 0


def test_hidden_queue_empty_exception():
    pq = PriorityWorkloadQueue(max_size=5)
    with pytest.raises(IndexError):
        pq.dequeue()
    with pytest.raises(IndexError):
        pq.peek()
