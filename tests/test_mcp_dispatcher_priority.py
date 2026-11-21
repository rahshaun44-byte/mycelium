"""Tests for priority-lane scheduling and bounded concurrency in MCPToolDispatcher."""

from __future__ import annotations

import asyncio

import pytest

from mcp_layer.circuit_breaker import AgentCircuitBreaker, BreakerConfig
from mcp_layer.dispatcher import (
    MCPToolDispatcher,
    QueueFullError,
    SchedulerConfig,
    WorkloadPriority,
)


def test_higher_priority_preempts_queued_background_work() -> None:
    async def _run() -> None:
        breaker = AgentCircuitBreaker(BreakerConfig())
        cfg = SchedulerConfig(
            max_concurrent_tasks=1,
            max_queue_size=16,
            lane_concurrency={p: 1 for p in WorkloadPriority},
        )
        dispatcher = MCPToolDispatcher(breaker=breaker, scheduler_config=cfg)

        execution_order: list[str] = []
        gate = asyncio.Event()

        async def gated_tool(label: str, wait: bool = False) -> dict:
            if wait:
                await gate.wait()
            execution_order.append(label)
            return {"label": label}

        dispatcher.register_tool("work", gated_tool)

        # First task occupies the single worker slot
        t_blocker = asyncio.create_task(
            dispatcher.dispatch_async(
                "agent-1",
                "work",
                {"label": "blocker", "wait": True},
                priority=WorkloadPriority.AGENT_EXECUTION,
            )
        )
        await asyncio.sleep(0.02)

        # Queue low-priority then high-priority tasks while slot is occupied
        t_tel = asyncio.create_task(
            dispatcher.dispatch_async(
                "agent-2",
                "work",
                {"label": "telemetry"},
                priority=WorkloadPriority.TELEMETRY,
            )
        )
        t_idx = asyncio.create_task(
            dispatcher.dispatch_async(
                "agent-3",
                "work",
                {"label": "indexing"},
                priority=WorkloadPriority.VECTOR_INDEXING,
            )
        )
        t_rag = asyncio.create_task(
            dispatcher.dispatch_async(
                "agent-4",
                "work",
                {"label": "athena_rag"},
                priority=WorkloadPriority.ATHENA_RAG,
            )
        )
        t_ide = asyncio.create_task(
            dispatcher.dispatch_async(
                "agent-5",
                "work",
                {"label": "ide_chat"},
                priority=WorkloadPriority.INTERACTIVE_IDE,
            )
        )
        await asyncio.sleep(0.02)

        gate.set()
        await asyncio.gather(t_blocker, t_tel, t_idx, t_rag, t_ide)

        assert execution_order == [
            "blocker",
            "ide_chat",
            "athena_rag",
            "indexing",
            "telemetry",
        ]

    asyncio.run(_run())


def test_lane_concurrency_prevents_background_starvation() -> None:
    async def _run() -> None:
        breaker = AgentCircuitBreaker(BreakerConfig())
        cfg = SchedulerConfig(
            max_concurrent_tasks=2,
            max_queue_size=16,
            lane_concurrency={
                WorkloadPriority.INTERACTIVE_IDE: 2,
                WorkloadPriority.ATHENA_RAG: 2,
                WorkloadPriority.AGENT_EXECUTION: 2,
                WorkloadPriority.VECTOR_INDEXING: 1,
                WorkloadPriority.TELEMETRY: 1,
            },
        )
        dispatcher = MCPToolDispatcher(breaker=breaker, scheduler_config=cfg)
        idx_gate = asyncio.Event()
        finished: list[str] = []

        async def work(label: str, hold: bool = False) -> dict:
            if hold:
                await idx_gate.wait()
            finished.append(label)
            return {"label": label}

        dispatcher.register_tool("work", work)

        # Occupy the single VECTOR_INDEXING slot and queue a second indexing task
        t_idx1 = asyncio.create_task(
            dispatcher.dispatch_async(
                "idx-1",
                "work",
                {"label": "idx-1", "hold": True},
                priority=WorkloadPriority.VECTOR_INDEXING,
            )
        )
        await asyncio.sleep(0.02)
        t_idx2 = asyncio.create_task(
            dispatcher.dispatch_async(
                "idx-2",
                "work",
                {"label": "idx-2", "hold": False},
                priority=WorkloadPriority.VECTOR_INDEXING,
            )
        )

        # Interactive IDE must still run in the second global slot without waiting for idx-1
        res_ide = await asyncio.wait_for(
            dispatcher.dispatch_async(
                "ide-1",
                "work",
                {"label": "ide-1", "hold": False},
                priority=WorkloadPriority.INTERACTIVE_IDE,
            ),
            timeout=0.5,
        )
        assert res_ide["data"] == {"label": "ide-1"}
        assert "ide-1" in finished

        idx_gate.set()
        await asyncio.gather(t_idx1, t_idx2)

    asyncio.run(_run())


def test_bounded_queue_rejects_excess_without_tripping_breaker() -> None:
    async def _run() -> None:
        breaker = AgentCircuitBreaker(BreakerConfig(failure_threshold=2))
        cfg = SchedulerConfig(
            max_concurrent_tasks=1,
            max_queue_size=1,
            lane_concurrency={p: 1 for p in WorkloadPriority},
        )
        dispatcher = MCPToolDispatcher(breaker=breaker, scheduler_config=cfg)
        gate = asyncio.Event()

        async def slow_tool(n: int) -> dict:
            await gate.wait()
            return {"n": n}

        dispatcher.register_tool("slow", slow_tool)

        # 1 active + 1 queued = capacity reached
        t1 = asyncio.create_task(dispatcher.dispatch_async("a1", "slow", {"n": 1}))
        await asyncio.sleep(0.02)
        t2 = asyncio.create_task(dispatcher.dispatch_async("a2", "slow", {"n": 2}))
        await asyncio.sleep(0.02)

        with pytest.raises(QueueFullError):
            await dispatcher.dispatch_async("a3", "slow", {"n": 3})

        metrics = dispatcher.queue_metrics()
        assert metrics["rejected_total"] == 1

        gate.set()
        await asyncio.gather(t1, t2)

        # Circuit breaker must remain CLOSED (backpressure is not a tool failure)
        res = await dispatcher.dispatch_async("a3", "slow", {"n": 4})
        assert res["status"] == "OK"

    asyncio.run(_run())
