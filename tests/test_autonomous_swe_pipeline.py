# tests/test_autonomous_swe_pipeline.py
"""
Test Suite: QuantumFlex Phase V3.1 Autonomous Software Engineering Pipeline
============================================================================
Certifies:
1. Code Execution Sandbox:
   - Provisions isolated Git worktree; never touches operator working directory.
2. Automated Test Generation & Execution:
   - Executes tests in sandbox via subprocess with timeout boundaries.
3. Bounded Self-Correction Loop:
   - When tests fail, engages repair loop up to MAX_REWORK_ATTEMPTS.
   - Preserves complete defect and attempt telemetry in SWEPipelineReport.
4. Independent Validation & Separation of Duties:
   - Qwen Coder generates code; Amara independently evaluates verification verdict.
5. Controlled Git Integration & Engineering Audit Trail:
   - Produces clean worktree commits and records cryptographic audit digests.
"""

from pathlib import Path
import pytest
from unittest.mock import AsyncMock, MagicMock

from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline
from mcp_layer.autonomous_verifier import AutonomousVerifier
from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.mesh_router import InferenceResult
from mcp_layer.shared_working_memory import SharedWorkingMemory


@pytest.fixture
def mock_tx_manager(tmp_path):
    tm = MagicMock(spec=WorktreeTransactionManager)
    wt_path = tmp_path / "mock_worktree"
    wt_path.mkdir(parents=True, exist_ok=True)
    tm.create_worktree.return_value = {
        "status": "CREATED",
        "task_id": "test_task_01",
        "branch": "qf-agent-test_task_01",
        "worktree_path": str(wt_path),
    }
    tm.get_worktree_diff.return_value = "diff --git a/test.py b/test.py\n+def solve(): pass"
    tm.commit_worktree.return_value = {
        "status": "COMMITTED",
        "commit_hash": "a1b2c3d4e5f67890",
    }
    return tm, wt_path


@pytest.mark.anyio
async def test_swe_pipeline_happy_path(tmp_path, mock_tx_manager):
    tx_manager, wt_path = mock_tx_manager
    audit_file = tmp_path / "test_swe_audit.jsonl"
    mem_file = tmp_path / "test_swe_mem.jsonl"

    tx_manager.run_isolated_tests.return_value = {
        "status": "PASSED",
        "exit_code": 0,
        "stdout": "1 passed in 0.02s",
        "stderr": "",
    }

    mock_router = MagicMock()

    async def mock_dispatch(agent_id, prompt, priority, requested_model, system_prompt=None, timeout_sec=None, options=None):
        if "planner" in agent_id:
            resp = "Specification: Create a fast token bucket limiter."
        elif "qwen_test" in agent_id:
            resp = "def test_token_bucket(): assert True"
        else:
            resp = "def token_bucket(): return True"

        return InferenceResult(
            status="OK",
            target_node="g6pro" if "qwen" in agent_id else "qfx-yoga",
            model=requested_model or "default",
            response_text=resp,
            latency_ms=10.0,
            tokens_evaluated=15,
            eval_duration_ms=5.0,
        )

    mock_router.dispatch_inference = AsyncMock(side_effect=mock_dispatch)

    pipeline = AutonomousSWEPipeline(
        router=mock_router,
        tx_manager=tx_manager,
        verifier=AutonomousVerifier(),
        memory=SharedWorkingMemory(ledger_path=mem_file),
        audit_log=audit_file,
    )

    report = await pipeline.execute_task(
        task_id="task_swe_01",
        directive="Implement token bucket limiter",
        target_file_rel="src/limiter.py",
        test_file_rel="tests/test_limiter.py",
    )

    assert report.fully_certified
    assert report.tests_passed is True
    assert report.rework_attempts == 0
    assert report.commit_hash == "a1b2c3d4e5f67890"
    assert report.verification_verdict.verified is True
    assert report.verification_verdict.evaluator_model == "amara:latest"
    assert len(report.audit_digest) == 64

    # Verify audit file was written
    assert audit_file.exists()
    content = audit_file.read_text(encoding="utf-8")
    assert "task_swe_01" in content
    assert "token bucket" in content


@pytest.mark.anyio
async def test_swe_pipeline_rework_loop_recovers(tmp_path, mock_tx_manager):
    tx_manager, wt_path = mock_tx_manager
    audit_file = tmp_path / "test_swe_audit.jsonl"
    mem_file = tmp_path / "test_swe_mem.jsonl"

    # Simulate test failing once, then passing on rework attempt 1
    call_count = 0
    def mock_run_tests(**kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return {"status": "FAILED", "exit_code": 1, "stdout": "AssertionError", "stderr": ""}
        return {"status": "PASSED", "exit_code": 0, "stdout": "1 passed", "stderr": ""}

    tx_manager.run_isolated_tests.side_effect = mock_run_tests

    mock_router = MagicMock()

    async def mock_dispatch(agent_id, prompt, priority, requested_model, system_prompt=None, timeout_sec=None, options=None):
        resp = (
            "def test_token_bucket(): assert True"
            if "qwen_test" in agent_id
            else "def token_bucket(): return True"
        )
        return InferenceResult(
            status="OK",
            target_node="g6pro" if "qwen" in agent_id else "qfx-yoga",
            model=requested_model or "default",
            response_text=resp,
            latency_ms=10.0,
            tokens_evaluated=15,
            eval_duration_ms=5.0,
        )

    mock_router.dispatch_inference = AsyncMock(side_effect=mock_dispatch)

    pipeline = AutonomousSWEPipeline(
        router=mock_router,
        tx_manager=tx_manager,
        verifier=AutonomousVerifier(),
        memory=SharedWorkingMemory(ledger_path=mem_file),
        audit_log=audit_file,
    )

    report = await pipeline.execute_task(
        task_id="task_swe_rework",
        directive="Fix failing invariant in token bucket",
        target_file_rel="src/limiter.py",
        test_file_rel="tests/test_limiter.py",
        max_rework_attempts=2,
    )

    assert report.fully_certified
    assert report.tests_passed is True
    assert report.rework_attempts == 1
    assert len(report.rework_history) == 1
    assert report.rework_history[0].attempt_number == 1
    assert "AssertionError" in report.rework_history[0].test_stdout
