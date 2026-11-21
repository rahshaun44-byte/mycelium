# benchmarks/reference_implementations/lru_cache.py
"""Reference Implementation for T01 LRUCache."""

from __future__ import annotations
from typing import Any, Optional


class _Node:
    def __init__(self, key: Any = None, value: Any = None):
        self.key = key
        self.value = value
        self.prev: Optional[_Node] = None
        self.next: Optional[_Node] = None


class LRUCache:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self._cache: dict[Any, _Node] = {}
        self._head = _Node()  # Dummy head (most recent)
        self._tail = _Node()  # Dummy tail (least recent)
        self._head.next = self._tail
        self._tail.prev = self._head

    def _remove(self, node: _Node) -> None:
        p = node.prev
        n = node.next
        if p:
            p.next = n
        if n:
            n.prev = p

    def _add_to_front(self, node: _Node) -> None:
        node.prev = self._head
        node.next = self._head.next
        if self._head.next:
            self._head.next.prev = node
        self._head.next = node

    def get(self, key: Any) -> Any:
        if key not in self._cache:
            return None
        node = self._cache[key]
        self._remove(node)
        self._add_to_front(node)
        return node.value

    def put(self, key: Any, value: Any) -> None:
        if self.capacity <= 0:
            return

        if key in self._cache:
            node = self._cache[key]
            node.value = value
            self._remove(node)
            self._add_to_front(node)
            return

        if len(self._cache) >= self.capacity:
            # Evict least recently used (node before tail)
            lru = self._tail.prev
            if lru and lru != self._head:
                self._remove(lru)
                if lru.key in self._cache:
                    del self._cache[lru.key]

        new_node = _Node(key, value)
        self._add_to_front(new_node)
        self._cache[key] = new_node

    def size(self) -> int:
        return len(self._cache)

    def clear(self) -> None:
        self._cache.clear()
        self._head.next = self._tail
        self._tail.prev = self._head
