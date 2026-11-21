# benchmarks/reference_implementations/prefix_trie.py
"""Reference Implementation for T03 PrefixTrie."""

from __future__ import annotations
from typing import List


class _TrieNode:
    def __init__(self) -> None:
        self.children: dict[str, _TrieNode] = {}
        self.is_terminal: bool = False


class PrefixTrie:
    def __init__(self) -> None:
        self.root = _TrieNode()

    def insert(self, word: str) -> None:
        node = self.root
        for ch in word:
            if ch not in node.children:
                node.children[ch] = _TrieNode()
            node = node.children[ch]
        node.is_terminal = True

    def search(self, word: str) -> bool:
        node = self.root
        for ch in word:
            if ch not in node.children:
                return False
            node = node.children[ch]
        return node.is_terminal

    def starts_with(self, prefix: str) -> bool:
        node = self.root
        for ch in prefix:
            if ch not in node.children:
                return False
            node = node.children[ch]
        return True

    def delete(self, word: str) -> bool:
        def _delete_helper(curr: _TrieNode, w: str, depth: int) -> tuple[bool, bool]:
            # Returns (word_found_and_deleted, should_delete_child_node)
            if depth == len(w):
                if not curr.is_terminal:
                    return False, False
                curr.is_terminal = False
                return True, len(curr.children) == 0

            ch = w[depth]
            if ch not in curr.children:
                return False, False

            deleted, should_delete_child = _delete_helper(curr.children[ch], w, depth + 1)
            if should_delete_child:
                del curr.children[ch]

            can_delete_curr = (not curr.is_terminal) and len(curr.children) == 0
            return deleted, can_delete_curr

        deleted, _ = _delete_helper(self.root, word, 0)
        return deleted

    def get_words_with_prefix(self, prefix: str) -> List[str]:
        node = self.root
        for ch in prefix:
            if ch not in node.children:
                return []
            node = node.children[ch]

        results: List[str] = []

        def _dfs(curr: _TrieNode, path: list[str]) -> None:
            if curr.is_terminal:
                results.append(prefix + "".join(path))
            for ch in sorted(curr.children.keys()):
                path.append(ch)
                _dfs(curr.children[ch], path)
                path.pop()

        _dfs(node, [])
        return sorted(results)
