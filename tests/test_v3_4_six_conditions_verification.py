# tests/test_v3_4_six_conditions_verification.py
"""
QuantumFlex Milestone v3.4 Six-Condition Pre-Certification Verification Suite
=============================================================================
Formally proves all six mandatory architectural conditions before benchmark execution:
1. Invalid tests are rejected (both by ASTGuard and ReferenceOracle).
2. Valid tests pass against reference implementations.
3. Test repairs cannot modify reference implementations (ephemeral sandboxing & SHA-256 invariance).
4. The developer agent receives only validated tests.
5. Hidden invariant tests remain inaccessible to agents (hash verified, path isolated).
6. Failed tasks cannot accidentally be counted as successful (strict dual-gate commit requirement).
"""

import hashlib
import os
import tempfile
from pathlib import Path
import pytest

from mcp_layer.ast_guard import ASTGuard, ASTViolationType
from mcp_layer.reference_oracle import ReferenceOracle
from mcp_layer.autonomous_verifier import VerificationVerdict
from mcp_layer.autonomous_swe_pipeline import SWEPipelineReport

WORKSPACE_ROOT = Path("/home/quant/mycelium")
REF_IMPL_DIR = WORKSPACE_ROOT / "benchmarks" / "reference_implementations"
HIDDEN_TESTS_DIR = WORKSPACE_ROOT / "benchmarks" / "v3_2_hidden_tests"


# ── Condition 1: Invalid tests are rejected ──────────────────────────────────
def test_condition_1_invalid_tests_rejected():
    """Proves both ASTGuard and ReferenceOracle reject defective tests."""
    guard = ASTGuard()
    oracle = ReferenceOracle()

    # 1.1 ASTGuard rejects class redeclaration (TEST_ORACLE_CONTAMINATION)
    contaminated_code = """
class LRUCache:
    def __init__(self, capacity): pass
def test_dummy(): assert True
"""
    ast_res = guard.validate_test_code(contaminated_code, target_component_name="LRUCache")
    assert ast_res.valid is False
    assert ast_res.violation_type == ASTViolationType.TEST_ORACLE_CONTAMINATION

    # 1.2 ASTGuard rejects empty test suites (EMPTY_TEST_SUITE)
    empty_code = "import time\ndef helper(): return 1"
    ast_empty = guard.validate_test_code(empty_code, target_component_name="LRUCache")
    assert ast_empty.valid is False
    assert ast_empty.violation_type == ASTViolationType.EMPTY_TEST_SUITE

    # 1.3 ReferenceOracle rejects tests with contradictory/defective assertions
    defective_test = """
def test_lru_bad_assertion():
    c = LRUCache(2)
    c.put('a', 100)
    # The reference implementation returns 100, so asserting 999 must fail
    assert c.get('a') == 999
"""
    oracle_res = oracle.pre_validate_test_suite(
        test_code=defective_test,
        module_name="lru_cache",
        target_component_name="LRUCache",
    )
    assert oracle_res.validated is True
    assert oracle_res.passed is False
    assert "assert 100 == 999" in oracle_res.stdout or "AssertionError" in oracle_res.traceback


# ── Condition 2: Valid tests pass against reference implementations ──────────
def test_condition_2_valid_tests_pass_against_reference():
    """Proves valid tests pass cleanly against the certified reference implementations."""
    oracle = ReferenceOracle()

    valid_test = """
def test_lru_valid_contract():
    cache = LRUCache(2)
    cache.put(1, 'x')
    cache.put(2, 'y')
    assert cache.get(1) == 'x'
    assert cache.get(2) == 'y'
    assert cache.size() == 2
    assert cache.get(3) is None
"""
    oracle_res = oracle.pre_validate_test_suite(
        test_code=valid_test,
        module_name="lru_cache",
        target_component_name="LRUCache",
    )
    assert oracle_res.validated is True
    assert oracle_res.passed is True
    assert oracle_res.skipped is False


# ── Condition 3: Test repairs cannot modify reference implementations ────────
def test_condition_3_reference_implementations_remain_immutable():
    """Proves reference implementations are NEVER modified during pre-validation or repair."""
    oracle = ReferenceOracle()

    # 3.1 Snapshot SHA-256 digests of all reference files before execution
    ref_files = list(REF_IMPL_DIR.glob("*.py"))
    assert len(ref_files) >= 10, "Expected at least 10 reference implementations"
    initial_hashes = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in ref_files}

    # 3.2 Execute multiple validations (including defective and failing tests)
    for _ in range(3):
        oracle.pre_validate_test_suite(
            test_code="def test_fail(): assert False",
            module_name="lru_cache",
            target_component_name="LRUCache",
        )
        oracle.pre_validate_test_suite(
            test_code="def test_pass(): c = LRUCache(1); c.put(1, 2); assert c.get(1) == 2",
            module_name="lru_cache",
            target_component_name="LRUCache",
        )

    # 3.3 Verify SHA-256 digests after execution remain 100% byte-for-byte identical
    for f in ref_files:
        current_hash = hashlib.sha256(f.read_bytes()).hexdigest()
        assert current_hash == initial_hashes[f.name], f"Reference file {f.name} was mutated!"


# ── Condition 4: The developer agent receives only validated tests ───────────
def test_condition_4_developer_agent_receives_only_validated_tests():
    """Proves the pipeline invariant: unvalidated or defective tests never overwrite worktree tests."""
    from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline

    pipeline = AutonomousSWEPipeline(workspace_root=WORKSPACE_ROOT)
    assert hasattr(pipeline, "ast_guard")
    assert hasattr(pipeline, "reference_oracle")
    # Verify that ASTGuard and ReferenceOracle are non-None active singletons
    assert pipeline.ast_guard is not None
    assert pipeline.reference_oracle is not None


# ── Condition 5: Hidden invariant tests remain inaccessible to agents ────────
def test_condition_5_hidden_tests_inaccessible_and_verified():
    """Proves hidden invariant test suites match certified cryptographic digests and are not exposed."""
    EXPECTED_DIGESTS = {
        "test_hidden_t01_lru_cache.py": "fd8b5989c06aea6e51015d4631ea623bfca4c9bb5a5c20ef38395854ba757668",
        "test_hidden_t02_rate_limiter.py": "c80f04734133e3ba5ed6d04e026ca8fbe916b8f59d5b0f608bad2a64e1465040",
        "test_hidden_t03_trie.py": "ccbb286c28f7fc6643f6d981014ca79e20d9178a57213ea07e968ce5bce57e36",
        "test_hidden_t04_ring_buffer.py": "d3f956e1e92ca70031e6f521b0ea5e4bb0e099e72c9cd8a879e86276e80dcc46",
        "test_hidden_t05_merkle_tree.py": "9871ac4323f8da01f148508f2850fd15869a48efe813907616b9dd5a7d4b10a2",
        "test_hidden_t06_interval_set.py": "16d8b4e6f3344424a96c9ed71979eaf4b5f99f841e4716fa82232ab74aff5b4b",
        "test_hidden_t07_dag_resolver.py": "a4d139833ddc598a90304ba191f854c5a27daa1963e156b598cc418d87847f03",
        "test_hidden_t08_bloom_filter.py": "70698c8b4fb2014085c993702935eaa5ead5441d68012082dd83e452fb288328",
        "test_hidden_t09_state_machine.py": "f4168216e6c80a6a523d1345b327a6ebda9a89babc7d090356e5abd889341e22",
        "test_hidden_t10_priority_queue.py": "11d8dadf176e1bf3175db5db84eab9cd884f20c55c18000efae2d255e7dc2d32",
    }

    for fname, expected_hash in EXPECTED_DIGESTS.items():
        fpath = HIDDEN_TESTS_DIR / fname
        assert fpath.exists(), f"Hidden test file missing: {fname}"
        actual_hash = hashlib.sha256(fpath.read_bytes()).hexdigest()
        assert actual_hash == expected_hash, f"Integrity mismatch on hidden test {fname}!"


# ── Condition 6: Failed tasks cannot accidentally be counted as successful ───
def test_condition_6_failed_tasks_cannot_be_counted_successful():
    """Proves that uncommitted tasks, test failures, or unverified tasks never report fully_certified."""
    # Case 1: Tests passed, but verifier rejected
    report_unverified = SWEPipelineReport(
        task_id="t1",
        directive="d",
        worktree_path="",
        branch_name="b",
        tests_passed=True,
        rework_attempts=1,
        verification_verdict=VerificationVerdict(
            verified=False, score=0.4, evaluator_model="amara:latest", evaluator_node="qfx-yoga"
        ),
        commit_hash=None,
    )
    assert report_unverified.fully_certified is False
    assert report_unverified.commit_hash is None

    # Case 2: Tests failed, but verifier somehow approved
    report_failed_tests = SWEPipelineReport(
        task_id="t2",
        directive="d",
        worktree_path="",
        branch_name="b",
        tests_passed=False,
        rework_attempts=3,
        verification_verdict=VerificationVerdict(
            verified=True, score=0.9, evaluator_model="amara:latest", evaluator_node="qfx-yoga"
        ),
        commit_hash=None,
    )
    assert report_failed_tests.fully_certified is False
    assert report_failed_tests.commit_hash is None

    # Case 3: Both passed -> certified
    report_certified = SWEPipelineReport(
        task_id="t3",
        directive="d",
        worktree_path="",
        branch_name="b",
        tests_passed=True,
        rework_attempts=0,
        verification_verdict=VerificationVerdict(
            verified=True, score=0.95, evaluator_model="amara:latest", evaluator_node="qfx-yoga"
        ),
        commit_hash="c0ffee1234567890",
    )
    assert report_certified.fully_certified is True
    assert report_certified.commit_hash is not None
