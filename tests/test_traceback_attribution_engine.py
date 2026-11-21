# tests/test_traceback_attribution_engine.py
"""Unit tests for Phase 1 Traceback & Attribution Engine."""

import pytest
from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline, FailureClassification


@pytest.fixture
def pipeline():
    return AutonomousSWEPipeline()


def test_diagnose_timeout_or_hang(pipeline):
    test_run = {
        "status": "TIMEOUT",
        "exit_code": -1,
        "stdout": "",
        "stderr": "Test execution timed out after 20s (possible infinite loop or hang)",
        "error": "Test execution timed out after 20s",
    }
    diag = pipeline.diagnose_test_failure(test_run, "src/interval_set.py", "tests/test_interval_set.py")
    assert diag.classification == FailureClassification.TIMEOUT_OR_HANG
    assert diag.confidence >= 0.9
    assert diag.recommended_agent == "qwen_dev"
    assert "timed out" in diag.evidence


def test_diagnose_test_defect_name_error(pipeline):
    test_run = {
        "status": "FAILED",
        "exit_code": 1,
        "stdout": "tests/test_token_bucket.py:15: NameError\nE NameError: name 'time' is not defined",
        "stderr": "",
    }
    diag = pipeline.diagnose_test_failure(test_run, "src/token_bucket.py", "tests/test_token_bucket.py")
    assert diag.classification == FailureClassification.TEST_DEFECT
    assert diag.recommended_agent == "qwen_test"
    assert diag.failing_file == "tests/test_token_bucket.py"
    assert diag.failing_line == 15


def test_diagnose_test_defect_collection_error(pipeline):
    test_run = {
        "status": "FAILED",
        "exit_code": 2,
        "stdout": "ERROR collecting tests/test_lru_cache.py\nImportError: cannot import name 'Node'",
        "stderr": "",
    }
    diag = pipeline.diagnose_test_failure(test_run, "src/lru_cache.py", "tests/test_lru_cache.py")
    assert diag.classification == FailureClassification.TEST_DEFECT
    assert diag.recommended_agent == "qwen_test"


def test_diagnose_test_defect_private_attribute(pipeline):
    test_run = {
        "status": "FAILED",
        "exit_code": 1,
        "stdout": "tests/test_ring_buffer.py:22: in test_empty\n> assert rb.items == []\nE AssertionError: assert [None, None] == []",
        "stderr": "",
    }
    diag = pipeline.diagnose_test_failure(test_run, "src/ring_buffer.py", "tests/test_ring_buffer.py")
    assert diag.classification == FailureClassification.TEST_DEFECT
    assert diag.recommended_agent == "qwen_test"


def test_diagnose_implementation_defect(pipeline):
    test_run = {
        "status": "FAILED",
        "exit_code": 1,
        "stdout": "src/bounded_counter.py:18: in inc\n> raise OverflowError('Max capacity')\nE OverflowError: Max capacity",
        "stderr": "",
    }
    diag = pipeline.diagnose_test_failure(test_run, "src/bounded_counter.py", "tests/test_bounded_counter.py")
    assert diag.classification == FailureClassification.IMPLEMENTATION_DEFECT
    assert diag.recommended_agent == "qwen_dev"
    assert diag.failing_file == "src/bounded_counter.py"
    assert diag.failing_line == 18


def test_diagnose_dependency_error(pipeline):
    test_run = {
        "status": "FAILED",
        "exit_code": 1,
        "stdout": "ModuleNotFoundError: No module named 'cryptography'",
        "stderr": "",
    }
    diag = pipeline.diagnose_test_failure(test_run, "src/merkle_tree.py", "tests/test_merkle_tree.py")
    assert diag.classification == FailureClassification.DEPENDENCY_ERROR
    assert diag.recommended_agent == "qwen_test"
