# benchmarks/reference_implementations/interval_set.py
"""Reference Implementation for T06 IntervalSet."""

from __future__ import annotations
from typing import List, Tuple


class IntervalSet:
    def __init__(self) -> None:
        self._intervals: List[Tuple[float, float]] = []

    def add_interval(self, start: float, end: float) -> None:
        if start >= end:
            return
        new_intervals: List[Tuple[float, float]] = []
        cur_start, cur_end = float(start), float(end)

        for s, e in self._intervals:
            if e < cur_start:
                new_intervals.append((s, e))
            elif s > cur_end:
                new_intervals.append((cur_start, cur_end))
                cur_start, cur_end = s, e
            else:
                cur_start = min(cur_start, s)
                cur_end = max(cur_end, e)
        new_intervals.append((cur_start, cur_end))
        self._intervals = new_intervals

    def remove_interval(self, start: float, end: float) -> None:
        if start >= end:
            return
        new_intervals: List[Tuple[float, float]] = []
        rem_start, rem_end = float(start), float(end)

        for s, e in self._intervals:
            if e <= rem_start or s >= rem_end:
                new_intervals.append((s, e))
            else:
                if s < rem_start:
                    new_intervals.append((s, rem_start))
                if e > rem_end:
                    new_intervals.append((rem_end, e))
        self._intervals = new_intervals

    def contains(self, point: float) -> bool:
        p = float(point)
        for s, e in self._intervals:
            if s <= p <= e:
                return True
        return False

    def get_intervals(self) -> List[Tuple[float, float]]:
        return list(self._intervals)

    def total_length(self) -> float:
        return sum(e - s for s, e in self._intervals)
