# benchmarks/reference_implementations/merkle_tree.py
"""Reference Implementation for T05 MerkleTree."""

from __future__ import annotations
import hashlib
from typing import List, Optional, Tuple


class MerkleTree:
    def __init__(self, leaves: Optional[List[str]] = None) -> None:
        self.raw_leaves: List[str] = list(leaves) if leaves else []
        self._tree: List[List[str]] = []
        self._build_tree()

    def _hash(self, data: str) -> str:
        return hashlib.sha256(data.encode("utf-8")).hexdigest()

    def _build_tree(self) -> None:
        if not self.raw_leaves:
            self._tree = []
            return

        current_level = [self._hash(leaf) for leaf in self.raw_leaves]
        self._tree = [current_level]

        while len(current_level) > 1:
            next_level = []
            if len(current_level) % 2 == 1:
                current_level.append(current_level[-1])
            for i in range(0, len(current_level), 2):
                combined = current_level[i] + current_level[i + 1]
                next_level.append(self._hash(combined))
            self._tree.append(next_level)
            current_level = next_level

    def add_leaf(self, leaf: str) -> None:
        self.raw_leaves.append(leaf)
        self._build_tree()

    def get_root_hash(self) -> Optional[str]:
        if not self._tree or not self._tree[-1]:
            return None
        return self._tree[-1][0]

    def get_proof(self, index: int) -> List[Tuple[str, str]]:
        """Returns list of (sibling_hash, direction) where direction is 'left' or 'right'."""
        if not self.raw_leaves or index < 0 or index >= len(self.raw_leaves):
            return []

        proof: List[Tuple[str, str]] = []
        curr_idx = index

        for level in self._tree[:-1]:
            if len(level) % 2 == 1:
                level = level + [level[-1]]
            is_right = (curr_idx % 2 == 1)
            sibling_idx = curr_idx - 1 if is_right else curr_idx + 1
            if sibling_idx < len(level):
                direction = "left" if is_right else "right"
                proof.append((level[sibling_idx], direction))
            curr_idx //= 2

        return proof

    @classmethod
    def verify_proof(cls, leaf: str, proof: List[Tuple[str, str]], root_hash: str) -> bool:
        curr = hashlib.sha256(leaf.encode("utf-8")).hexdigest()
        for sibling_hash, direction in proof:
            if direction == "left":
                combined = sibling_hash + curr
            else:
                combined = curr + sibling_hash
            curr = hashlib.sha256(combined.encode("utf-8")).hexdigest()
        return curr == root_hash
