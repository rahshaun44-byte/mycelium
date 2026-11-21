class IntervalSet:
    def __init__(self):
        self.intervals = []

    def add_interval(self, start: float, end: float) -> None:
        if start >= end:
            return

        new_intervals = []
        i = 0
        while i < len(self.intervals):
            if end < self.intervals[i][0]:
                new_intervals.append((start, end))
                new_intervals.extend(self.intervals[i:])
                break
            elif start <= self.intervals[i][1]:
                start = min(start, self.intervals[i][0])
                end = max(end, self.intervals[i][1])
            i += 1

        if start is not None and end is not None:
            new_intervals.append((start, end))

        new_intervals.extend(self.intervals[i:])
        self.intervals = new_intervals

    def remove_interval(self, start: float, end: float) -> None:
        if start >= end:
            return

        new_intervals = []
        for s, e in self.intervals:
            if s >= end or e <= start:
                new_intervals.append((s, e))
            elif s < start < e < end:
                new_intervals.append((s, start))
                new_intervals.append((end, e))
            elif start <= s < e <= end:
                new_intervals.append((e, end))
            elif s < start <= end <= e:
                new_intervals.append((s, start))

        self.intervals = new_intervals

    def contains(self, point: float) -> bool:
        for s, e in self.intervals:
            if s <= point <= e:
                return True
        return False

    def get_intervals(self) -> list[tuple[float, float]]:
        return sorted(self.intervals)

    def total_length(self) -> float:
        return sum(e - s for s, e in self.intervals)