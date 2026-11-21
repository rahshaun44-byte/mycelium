class IntervalSet:
    def __init__(self):
        self.intervals = []

    def add_interval(self, start: float, end: float) -> None:
        if start >= end:
            return

        new_interval = (start, end)
        merged = False

        for i, (s, e) in enumerate(self.intervals):
            if e < start:
                continue
            if end < s:
                break
            if start <= s and e <= end:
                # New interval completely within existing interval
                del self.intervals[i]
                self.intervals.append((s, start))
                self.intervals.append((end, e))
                merged = True
                break
            start = min(start, s)
            end = max(end, e)
            merged = True
            del self.intervals[i]
            break

        if not merged:
            self.intervals.append(new_interval)
        self.intervals.sort()

    def remove_interval(self, start: float, end: float) -> None:
        if start >= end:
            return

        new_intervals = []
        for s, e in self.intervals:
            if e < start or s > end:
                new_intervals.append((s, e))
            elif s < start < e:
                new_intervals.append((e, e))
            elif s < end < e:
                new_intervals.append((s, s))
            elif start <= s and e <= end:
                continue

        self.intervals = new_intervals
        self.intervals.sort()

    def contains(self, point: float) -> bool:
        for s, e in self.intervals:
            if s <= point <= e:
                return True
        return False

    def get_intervals(self) -> list[tuple[float, float]]:
        return self.intervals

    def total_length(self) -> float:
        return sum(e - s for s, e in self.intervals)