# tests/test_v3_4_test_oracle_guards.py
"""
Unit tests for QuantumFlex Milestone v3.4 Test Oracle Guards:
1. ASTGuard: Test oracle contamination, class redeclaration, empty suites, and syntax checks.
2. ReferenceOracle: Ephemeral pre-validation against certified reference implementations.
"""

import pytest
from pathlib import Path

from mcp_layer.ast_guard import ASTGuard, ASTViolationType
from mcp_layer.reference_oracle import ReferenceOracle


def test_ast_guard_valid_test_suite():
    guard = ASTGuard()
    code = """
import pytest

def test_cache_put_get():
    cache = LRUCache(2)
    cache.put("a", 1)
    assert cache.get("a") == 1

def test_cache_miss():
    cache = LRUCache(2)
    assert cache.get("b") is None
"""
    res = guard.validate_test_code(code, target_component_name="LRUCache")
    assert res.valid is True
    assert res.violation_type is None
    assert res.test_function_count == 2
    assert "test_cache_put_get" in res.declared_test_functions


def test_ast_guard_detects_class_redeclaration():
    guard = ASTGuard()
    # The QA model redeclares class LRUCache inside test file
    code = """
import pytest

class LRUCache:
    def __init__(self, cap):
        self.cap = cap
    def get(self, k):
        return None

def test_something():
    c = LRUCache(2)
    assert c.get(1) is None
"""
    res = guard.validate_test_code(code, target_component_name="LRUCache")
    assert res.valid is False
    assert res.violation_type == ASTViolationType.TEST_ORACLE_CONTAMINATION
    assert "class LRUCache" in res.reason
    assert "Remove all `class LRUCache`" in res.remediation_instruction


def test_ast_guard_detects_mock_class():
    guard = ASTGuard()
    code = """
class MockTokenBucket:
    pass

def test_mock():
    assert True
"""
    res = guard.validate_test_code(code, target_component_name="TokenBucketRateLimiter")
    assert res.valid is False
    assert res.violation_type == ASTViolationType.TEST_ORACLE_CONTAMINATION


def test_ast_guard_detects_empty_test_suite():
    guard = ASTGuard()
    code = """
# Just helper functions and imports, no pytest tests
import time

def helper_setup():
    return True
"""
    res = guard.validate_test_code(code, target_component_name="PrefixTrie")
    assert res.valid is False
    assert res.violation_type == ASTViolationType.EMPTY_TEST_SUITE
    assert res.test_function_count == 0


def test_ast_guard_detects_syntax_error():
    guard = ASTGuard()
    code = """
def test_broken(
    assert True
"""
    res = guard.validate_test_code(code, target_component_name="RingBuffer")
    assert res.valid is False
    assert res.violation_type == ASTViolationType.SYNTAX_ERROR
    assert "line 3" in res.reason or "line 2" in res.reason


def test_ast_guard_allows_test_class():
    guard = ASTGuard()
    code = """
class TestMerkleTree:
    def test_leaf_add(self):
        tree = MerkleTree()
        assert tree is not None
"""
    res = guard.validate_test_code(code, target_component_name="MerkleTree")
    assert res.valid is True
    assert res.test_function_count == 1
    assert "TestMerkleTree.test_leaf_add" in res.declared_test_functions


def test_reference_oracle_valid_test():
    oracle = ReferenceOracle()
    valid_test = """
def test_lru_basic():
    c = LRUCache(2)
    c.put(1, 10)
    assert c.get(1) == 10
    assert c.get(2) is None
    assert c.size() == 1
"""
    res = oracle.pre_validate_test_suite(
        test_code=valid_test,
        module_name="lru_cache",
        target_component_name="LRUCache",
    )
    assert res.validated is True
    assert res.passed is True
    assert res.skipped is False


def test_reference_oracle_catches_invalid_test_assertions():
    oracle = ReferenceOracle()
    # Test asserts an impossible property that contradicts reference
    invalid_test = """
def test_lru_impossible():
    c = LRUCache(2)
    c.put(1, 10)
    # Reference implementation returns 10, not 999
    assert c.get(1) == 999
"""
    res = oracle.pre_validate_test_suite(
        test_code=invalid_test,
        module_name="lru_cache",
        target_component_name="LRUCache",
    )
    assert res.validated is True
    assert res.passed is False
    assert "assert 10 == 999" in res.stdout or "AssertionError" in res.traceback


def test_reference_oracle_handles_missing_reference():
    oracle = ReferenceOracle()
    res = oracle.pre_validate_test_suite(
        test_code="def test_foo(): assert True",
        module_name="non_existent_component_xyz",
        target_component_name="NonExistent",
    )
    assert res.validated is True
    assert res.passed is True
    assert res.skipped is True
