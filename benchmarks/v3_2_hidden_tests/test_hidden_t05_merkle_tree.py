# benchmarks/v3_2_hidden_tests/test_hidden_t05_merkle_tree.py
"""Hidden Independent Invariant Tests for T05 MerkleTree."""

import hashlib
import pytest

try:
    from merkle_tree import MerkleTree
except ImportError:
    pass


def test_hidden_merkle_tree_empty_and_single():
    tree = MerkleTree()
    assert tree.get_root_hash() in (None, "")

    tree.add_leaf("data1")
    root = tree.get_root_hash()
    assert root is not None
    expected_leaf_hash = hashlib.sha256(b"data1").hexdigest()
    assert root == expected_leaf_hash


def test_hidden_merkle_tree_two_leaves():
    tree = MerkleTree(["a", "b"])
    h_a = hashlib.sha256(b"a").hexdigest()
    h_b = hashlib.sha256(b"b").hexdigest()
    expected_root = hashlib.sha256((h_a + h_b).encode("utf-8")).hexdigest()
    assert tree.get_root_hash() == expected_root


def test_hidden_merkle_proof_verification():
    leaves = ["tx1", "tx2", "tx3", "tx4"]
    tree = MerkleTree(leaves)
    root = tree.get_root_hash()

    proof0 = tree.get_proof(0)
    assert tree.verify_proof("tx1", proof0, root) is True

    # Tampered leaf fails
    assert tree.verify_proof("tx_tampered", proof0, root) is False

    # Corrupted root fails
    assert tree.verify_proof("tx1", proof0, "0000000000000000000000000000000000000000000000000000000000000000") is False
