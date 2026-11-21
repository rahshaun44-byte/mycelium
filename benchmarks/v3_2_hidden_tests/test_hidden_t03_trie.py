# benchmarks/v3_2_hidden_tests/test_hidden_t03_trie.py
"""Hidden Independent Invariant Tests for T03 PrefixTrie."""

import pytest

try:
    from prefix_trie import PrefixTrie
except ImportError:
    pass


def test_hidden_trie_insert_search_prefix():
    trie = PrefixTrie()
    trie.insert("apple")
    trie.insert("app")
    trie.insert("apricot")

    assert trie.search("apple") is True
    assert trie.search("app") is True
    assert trie.search("apricot") is True
    assert trie.search("appl") is False
    assert trie.search("banana") is False

    assert trie.starts_with("app") is True
    assert trie.starts_with("apr") is True
    assert trie.starts_with("z") is False


def test_hidden_trie_get_words_with_prefix():
    trie = PrefixTrie()
    words = ["car", "cart", "card", "cat", "dog"]
    for w in words:
        trie.insert(w)

    res = trie.get_words_with_prefix("car")
    assert sorted(res) == ["car", "card", "cart"]

    assert trie.get_words_with_prefix("do") == ["dog"]
    assert trie.get_words_with_prefix("z") == []


def test_hidden_trie_delete_prefix_isolation():
    trie = PrefixTrie()
    trie.insert("app")
    trie.insert("apple")

    # Deleting "app" must not delete "apple"
    assert trie.delete("app") is True
    assert trie.search("app") is False
    assert trie.search("apple") is True
    assert trie.starts_with("app") is True

    # Deleting non-existent word
    assert trie.delete("unknown") is False
