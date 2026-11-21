class RingBuffer:
    def __init__(self, capacity: int):
        if capacity < 1:
            raise ValueError("Capacity must be >= 1")
        self.capacity = capacity
        self.buffer = [None] * capacity
        self.head = 0
        self.tail = 0
        self.size_count = 0

    def push(self, item: Any, overwrite: bool = False) -> bool:
        if self.is_full():
            if not overwrite:
                return False
            else:
                self.pop()
        self.buffer[self.tail] = item
        self.tail = (self.tail + 1) % self.capacity
        if self.size_count < self.capacity:
            self.size_count += 1
        return True

    def pop(self) -> Any:
        if self.is_empty():
            raise IndexError("Buffer is empty")
        item = self.buffer[self.head]
        self.buffer[self.head] = None
        self.head = (self.head + 1) % self.capacity
        self.size_count -= 1
        return item

    def peek(self) -> Any:
        if self.is_empty():
            raise IndexError("Buffer is empty")
        return self.buffer[self.head]

    def is_empty(self) -> bool:
        return self.size_count == 0

    def is_full(self) -> bool:
        return self.size_count == self.capacity

    def size(self) -> int:
        return self.size_count