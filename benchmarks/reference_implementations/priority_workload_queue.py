# benchmarks/reference_implementations/priority_workload_queue.py
"""Reference Implementation for T10 PriorityWorkloadQueue."""

from __future__ import annotations
import heapq
from typing import Any, Tuple


class PriorityWorkloadQueue:
    def __init__(self, max_size: int = 100) -> None:
        self.max_size = max_size
        self._heap: list[Tuple[int, int, str, Any]] = []  # (priority, seq, task_id, payload)
        self._seq = 0

    def enqueue(self, task_id: str, priority: int = 1, payload: Any = None) -> bool:
        if len(self._heap) >= self.max_size:
            return False
        heapq.heappush(self._heap, (priority, self._seq, task_id, payload))
        self._seq += 1
        return True

    def dequeue(self) -> Tuple[str, int, Any]:
        if not self._heap:
            raise IndexError("dequeue from empty PriorityWorkloadQueue")
        prio, _, task_id, payload = heapq.heappop(self._heap)
        return task_id, prio, payload

    def peek(self) -> Tuple[str, int, Any]:
        if not self._heap:
            raise IndexError("peek from empty PriorityWorkloadQueue")
        prio, _, task_id, payload = self._heap[0]
        return task_id, prio, payload

    def age_tasks(self, priority_boost: int = 1) -> None:
        new_heap = []
        for prio, seq, task_id, payload in self._heap:
            boosted = max(0, prio - priority_boost)
            new_heap.append((boosted, seq, task_id, payload))
        heapq.heapify(new_heap)
        self._heap = new_heap

    def is_empty(self) -> bool:
        return len(self._heap) == 0

    def size(self) -> int:
        return len(self._heap)
