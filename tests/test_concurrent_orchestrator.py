# tests/test_concurrent_orchestrator.py
"""
Test Suite: QuantumFlex Phase V2.2 Concurrent Model Orchestration
==================================================================
Certifies:
1. Priority-Preserving Dual-Model Execution:
   - Athena RAG (Priority 2) and IDE Autocomplete (Priority 1) dispatch concurrently.
2. True Physical Resource Concurrency:
   - Simulates or executes parallel workloads on Yoga (local) and g6pro (remote).
3. Fault Isolation Under Concurrency:
   - If one concurrent workload fails or times out, the other completes successfully.
4. Paired RAG and Code API Workflow:
   - Verifies execute_paired_rag_and_code returns structured results for both tasks.
"""

import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock

from mcp_layer.concurrent_orchestrator import (
    ConcurrentBatchResult,
    ConcurrentModelOrchestrator,
    ConcurrentWorkloadRequest,
)
from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.mesh_router import InferenceResult, RoutingDecision


@pytest.mark.anyio
async def test_concurrent_batch_dispatch_success():
    """Verifies two concurrent workloads dispatch and aggregate results."""
    mock_router = MagicMock()
    mock_scheduler = MagicMock()

    # Setup mock scheduler return decisions
    mock_scheduler.schedule_workload.side_effect = lambda prio, model: RoutingDecision(
        target_node="qfx-yoga" if prio == WorkloadPriority.ATHENA_RAG else "g6pro",
        target_endpoint="http://127.0.0.1:11434" if prio == WorkloadPriority.ATHENA_RAG else "http://100.110.134.92:11434",
        model=model or "default",
        priority=prio,
    )

    # Setup mock router dispatch
    async def mock_dispatch(agent_id, prompt, priority, requested_model, system_prompt=None):
        await asyncio.sleep(0.01)  # tiny yield
        node = "qfx-yoga" if priority == WorkloadPriority.ATHENA_RAG else "g6pro"
        return InferenceResult(
            status="OK",
            target_node=node,
            model=requested_model,
            response_text=f"Response for {agent_id} from {node}",
            latency_ms=10.0,
            tokens_evaluated=15,
            eval_duration_ms=5.0,
        )

    mock_router.dispatch_inference = AsyncMock(side_effect=mock_dispatch)

    orchestrator = ConcurrentModelOrchestrator(router=mock_router, scheduler=mock_scheduler)

    requests = [
        ConcurrentWorkloadRequest(
            workload_id="rag_task",
            priority=WorkloadPriority.ATHENA_RAG,
            prompt="Explain the Byzantine refractory invariant",
            requested_model="athena:latest",
        ),
        ConcurrentWorkloadRequest(
            workload_id="code_task",
            priority=WorkloadPriority.INTERACTIVE_IDE,
            prompt="def solve():",
            requested_model="qwen2.5-coder:1.5b",
        ),
    ]

    batch_res = await orchestrator.dispatch_concurrent_batch("batch_test_01", requests)
    assert batch_res.all_successful
    assert batch_res.successful_count == 2
    assert batch_res.failed_count == 0
    assert "rag_task" in batch_res.results
    assert "code_task" in batch_res.results
    assert batch_res.results["rag_task"].target_node == "qfx-yoga"
    assert batch_res.results["code_task"].target_node == "g6pro"


@pytest.mark.anyio
async def test_concurrent_batch_fault_isolation():
    """If one workload raises an exception, the other concurrent workload still completes."""
    mock_router = MagicMock()
    mock_scheduler = MagicMock()

    mock_scheduler.schedule_workload.side_effect = lambda prio, model: RoutingDecision(
        target_node="qfx-yoga" if prio == WorkloadPriority.ATHENA_RAG else "g6pro",
        target_endpoint="http://127.0.0.1:11434" if prio == WorkloadPriority.ATHENA_RAG else "http://100.110.134.92:11434",
        model=model or "default",
        priority=prio,
    )

    async def mock_dispatch(agent_id, prompt, priority, requested_model, system_prompt=None):
        if priority == WorkloadPriority.ATHENA_RAG:
            raise RuntimeError("Database connection timed out during vector fetch")
        return InferenceResult(
            status="OK",
            target_node="g6pro",
            model=requested_model,
            response_text="Code autocomplete completed",
            latency_ms=12.0,
            tokens_evaluated=10,
            eval_duration_ms=4.0,
        )

    mock_router.dispatch_inference = AsyncMock(side_effect=mock_dispatch)

    orchestrator = ConcurrentModelOrchestrator(router=mock_router, scheduler=mock_scheduler)

    requests = [
        ConcurrentWorkloadRequest(
            workload_id="failing_rag",
            priority=WorkloadPriority.ATHENA_RAG,
            prompt="Failing lookup",
            requested_model="athena:latest",
        ),
        ConcurrentWorkloadRequest(
            workload_id="healthy_code",
            priority=WorkloadPriority.INTERACTIVE_IDE,
            prompt="def valid():",
            requested_model="qwen2.5-coder:1.5b",
        ),
    ]

    batch_res = await orchestrator.dispatch_concurrent_batch("batch_fail_iso", requests)
    assert not batch_res.all_successful
    assert batch_res.successful_count == 1
    assert batch_res.failed_count == 1
    assert "healthy_code" in batch_res.results
    assert "failing_rag" in batch_res.errors
    assert "Database connection timed out" in batch_res.errors["failing_rag"]


@pytest.mark.anyio
async def test_paired_rag_and_code_workflow():
    """Verifies the paired high-level API executes and returns both responses."""
    mock_router = MagicMock()
    mock_scheduler = MagicMock()

    mock_scheduler.schedule_workload.side_effect = lambda prio, model: RoutingDecision(
        target_node="qfx-yoga" if prio == WorkloadPriority.ATHENA_RAG else "g6pro",
        target_endpoint="http://127.0.0.1:11434" if prio == WorkloadPriority.ATHENA_RAG else "http://100.110.134.92:11434",
        model=model or "default",
        priority=prio,
    )

    async def mock_dispatch(agent_id, prompt, priority, requested_model, system_prompt=None):
        return InferenceResult(
            status="OK",
            target_node="qfx-yoga" if priority == WorkloadPriority.ATHENA_RAG else "g6pro",
            model=requested_model,
            response_text=f"Response for {priority.name}",
            latency_ms=15.0,
            tokens_evaluated=20,
            eval_duration_ms=8.0,
        )

    mock_router.dispatch_inference = AsyncMock(side_effect=mock_dispatch)

    orchestrator = ConcurrentModelOrchestrator(router=mock_router, scheduler=mock_scheduler)

    rag_res, code_res = await orchestrator.execute_paired_rag_and_code(
        batch_id="paired_01",
        rag_prompt="Retrieve system invariants",
        code_prompt="return True",
    )

    assert rag_res.target_node == "qfx-yoga"
    assert rag_res.model == "athena:latest"
    assert code_res.target_node == "g6pro"
    assert code_res.model == "qwen2.5-coder:1.5b"
