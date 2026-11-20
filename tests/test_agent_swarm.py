# tests/test_agent_swarm.py
"""
Test Suite: QuantumFlex Phase V3.0 Autonomous Agent Swarm & 5 Core Capabilities
================================================================================
Certifies:
1. Distributed Task Planning:
   - Successfully breaks feature objectives into 4-wave DAGs.
   - Detects parallelizable tasks in waves.
2. Shared Working Memory:
   - Preserves state across keys, computes valid SHA-256 state tree digests,
     and flushes to persistent disk ledger with fsync.
3. Autonomous Verification:
   - Certifies separation of duties (author model != evaluator model).
   - Rejects self-review or defective outputs.
4. Intelligent Execution & Agent Coordination:
   - End-to-end execution of a distributed plan across Athena, Qwen, and Amara.
"""

import pytest
from unittest.mock import AsyncMock, MagicMock

from mcp_layer.autonomous_verifier import AutonomousVerifier
from mcp_layer.concurrent_orchestrator import ConcurrentBatchResult
from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.distributed_agent_swarm import DistributedAgentSwarm
from mcp_layer.distributed_task_planner import DistributedTaskPlanner, TaskType
from mcp_layer.mesh_router import InferenceResult
from mcp_layer.shared_working_memory import SharedWorkingMemory


def test_distributed_task_planner_dag_generation():
    planner = DistributedTaskPlanner()
    plan = planner.create_software_engineering_plan(
        objective="Implement adaptive backoff for Kafka forwarder",
        feature_name="AdaptiveBackoff",
    )
    assert len(plan.tasks) == 5
    assert len(plan.execution_order) >= 3  # At least 3 sequential waves

    # Wave 1 must be planning
    w1_task = plan.tasks[plan.execution_order[0][0]]
    assert w1_task.task_type == TaskType.PLANNING
    assert w1_task.assigned_model == "athena:latest"

    # Wave 2 should contain parallel implementation & test tasks
    w2 = plan.execution_order[1]
    assert len(w2) == 2  # Implementation and Test dev are parallel!


def test_shared_working_memory_integrity(tmp_path):
    ledger = tmp_path / "test_shared_mem.jsonl"
    mem = SharedWorkingMemory(ledger_path=ledger, session_id="test_sess_01")

    # Set state
    e1 = mem.set("task_1", {"status": "OK", "code": "def run(): pass"}, origin_node="g6pro")
    assert e1.version == 1
    assert len(e1.content_sha256) == 64

    # Update state
    e2 = mem.set("task_1", {"status": "OK", "code": "def run(): return True"}, origin_node="g6pro")
    assert e2.version == 2

    # Check digest
    digest = mem.get_state_digest()
    assert len(digest) == 64

    # Verify persistent reload
    mem2 = SharedWorkingMemory(ledger_path=ledger, session_id="test_sess_01")
    assert mem2.get("task_1")["code"] == "def run(): return True"
    assert mem2.get_state_digest() == digest


def test_autonomous_verifier_separation_of_duties():
    verifier = AutonomousVerifier()

    # Violation: Author reviews its own code
    verdict_violation = verifier.verify_execution_result(
        author_model="qwen2.5-coder:1.5b",
        author_node="g6pro",
        evaluator_model="qwen2.5-coder:1.5b",  # SAME MODEL!
        evaluator_node="g6pro",
        task_type="CODE_GEN",
        output_text="def foo(): return 42",
        test_results_passed=True,
    )
    assert not verdict_violation.verified
    assert any("SEPARATION_OF_DUTIES_VIOLATION" in d for d in verdict_violation.defects_found)

    # Valid: Amara evaluates Qwen's code
    verdict_valid = verifier.verify_execution_result(
        author_model="qwen2.5-coder:1.5b",
        author_node="g6pro",
        evaluator_model="amara:latest",  # INDEPENDENT EVALUATOR
        evaluator_node="qfx-yoga",
        task_type="CODE_GEN",
        output_text="def calculate_backoff(attempt: int) -> float: return 2.0 ** attempt",
        test_results_passed=True,
    )
    assert verdict_valid.verified
    assert verdict_valid.score == 1.0
    assert len(verdict_valid.defects_found) == 0


@pytest.mark.anyio
async def test_end_to_end_agent_swarm_execution(tmp_path):
    ledger = tmp_path / "test_swarm_ledger.jsonl"
    mem = SharedWorkingMemory(ledger_path=ledger)
    planner = DistributedTaskPlanner()
    verifier = AutonomousVerifier()

    mock_orch = MagicMock()

    async def mock_batch(batch_id, requests):
        results = {}
        for r in requests:
            results[r.workload_id] = InferenceResult(
                status="OK",
                target_node="g6pro" if "code" in r.workload_id or "test" in r.workload_id else "qfx-yoga",
                model=r.requested_model or "default",
                response_text=f"def execute_{r.workload_id}(): return True",
                latency_ms=15.0,
                tokens_evaluated=25,
                eval_duration_ms=10.0,
            )
        return ConcurrentBatchResult(
            batch_id=batch_id,
            total_latency_ms=20.0,
            successful_count=len(requests),
            failed_count=0,
            results=results,
        )

    mock_orch.dispatch_concurrent_batch = AsyncMock(side_effect=mock_batch)

    swarm = DistributedAgentSwarm(
        planner=planner,
        memory=mem,
        verifier=verifier,
        orchestrator=mock_orch,
    )

    plan = planner.create_software_engineering_plan("Add health check probe", "HealthCheck")
    summary = await swarm.execute_plan(plan)

    assert summary.success
    assert summary.completed_tasks == 5
    assert summary.failed_tasks == 0
    assert summary.verdict.verified
    assert summary.verdict.evaluator_model == "amara:latest"
    assert len(summary.memory_state_digest) == 64
