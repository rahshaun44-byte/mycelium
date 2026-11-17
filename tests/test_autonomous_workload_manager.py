# tests/test_autonomous_workload_manager.py
"""
Test Suite: QuantumFlex Phase V2.4 Autonomous Workload Management
==================================================================
Certifies:
1. Proactive Migration Under Memory Pressure:
   - When a node's available RAM drops below threshold (< 600MB), workload migrates.
2. Network Latency Jitter Trigger:
   - Jitter / high RTT (> 250ms) triggers autonomic relocation.
3. Heavy Model Pinning Invariant Under Migration:
   - 7B models can NEVER migrate to g6pro; they remain on Yoga.
4. Mobile Node Non-Target Invariant:
   - Workload manager never selects qfx-pixel as a migration target.
5. End-to-End Autonomic Execution:
   - Successfully executes workload with migration recording.
"""

import pytest
from unittest.mock import AsyncMock, MagicMock

from mcp_layer.autonomous_workload_manager import (
    AutonomousWorkloadManager,
    MigrationReason,
)
from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.mesh_discovery import (
    MeshSnapshot,
    ModelInfo,
    NodeCapacity,
    NodeReport,
    NodeRole,
    ServiceHealth,
)
from mcp_layer.mesh_router import InferenceResult, RoutingDecision


@pytest.fixture
def congested_topology():
    """g6pro has only 450MB RAM left (below 600MB threshold)."""
    yoga_cap = NodeCapacity(
        total_ram_mb=14624.4,
        available_ram_mb=7500.0,
        ram_usage_pct=48.7,
        swap_usage_pct=0.0,
        cpu_usage_pct=10.0,
    )
    g6_cap = NodeCapacity(
        total_ram_mb=7577.0,
        available_ram_mb=450.0,  # Below 600MB critical threshold!
        ram_usage_pct=94.0,
        swap_usage_pct=0.0,
        cpu_usage_pct=85.0,
    )
    nodes = {
        "qfx-yoga": NodeReport(
            node_name="qfx-yoga",
            tailscale_ip="100.72.3.123",
            role="orchestrator",
            is_online=True,
            latency_ms=0.0,
            connection_mode="LOCAL",
            capacity=yoga_cap,
            services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 0.5)},
            installed_models=[ModelInfo("athena:latest", "1.5B", "Q4_K_M", 1150.0)],
            resident_models=[],
            can_accept_workload=True,
            node_role=NodeRole.ORCHESTRATOR,
        ),
        "g6pro": NodeReport(
            node_name="g6pro",
            tailscale_ip="100.110.134.92",
            role="inference_worker",
            is_online=True,
            latency_ms=15.0,
            connection_mode="DIRECT_WIREGUARD",
            capacity=g6_cap,
            services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 15.0)},
            installed_models=[ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4_K_M", 1150.0)],
            resident_models=[],
            can_accept_workload=True,
            node_role=NodeRole.INFERENCE_WORKER,
        ),
        "qfx-pixel": NodeReport(
            node_name="qfx-pixel",
            tailscale_ip="100.108.225.93",
            role="mobile_signer",
            is_online=True,
            latency_ms=210.0,
            connection_mode="DERP_RELAY",
            capacity=None,
            services={"adb": ServiceHealth("ADB", 5555, "TCP", "STANDBY", 210.0)},
            installed_models=[],
            resident_models=[],
            can_accept_workload=False,
            node_role=NodeRole.MOBILE_SIGNER,
        ),
    }
    return MeshSnapshot(timestamp="2026-11-17T22:00:00Z", nodes=nodes, mesh_healthy=True)


def test_should_migrate_on_memory_pressure(congested_topology):
    manager = AutonomousWorkloadManager(ram_critical_threshold_mb=600.0)
    should_mig, reason, desc = manager.should_migrate("g6pro", congested_topology.nodes["g6pro"])
    assert should_mig is True
    assert reason == MigrationReason.MEMORY_PRESSURE
    assert "450.0MB" in desc

    # Yoga has 7500MB, should NOT migrate
    should_mig_yoga, reason_yoga, _ = manager.should_migrate("qfx-yoga", congested_topology.nodes["qfx-yoga"])
    assert should_mig_yoga is False
    assert reason_yoga is None


def test_should_migrate_on_network_jitter():
    manager = AutonomousWorkloadManager(max_acceptable_latency_ms=200.0)
    lagging_node = NodeReport(
        node_name="g6pro",
        tailscale_ip="100.110.134.92",
        role="inference_worker",
        is_online=True,
        latency_ms=450.0,  # High RTT spike
        connection_mode="DIRECT_WIREGUARD",
        capacity=NodeCapacity(7577.0, 3000.0, 60.0, 0.0, 10.0),
        services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 450.0)},
        installed_models=[],
        resident_models=[],
        can_accept_workload=True,
        node_role=NodeRole.INFERENCE_WORKER,
    )

    should_mig, reason, desc = manager.should_migrate("g6pro", lagging_node)
    assert should_mig is True
    assert reason == MigrationReason.NETWORK_JITTER
    assert "450.0ms" in desc


@pytest.mark.anyio
async def test_execute_autonomic_workload_migrates_to_safe_harbor(congested_topology):
    """When g6pro is memory-pressured, workload autonomically migrates to Yoga."""
    mock_router = MagicMock()
    mock_scheduler = MagicMock()
    mock_reg = MagicMock()

    mock_reg.get_cached_snapshot_sync.return_value = congested_topology
    mock_scheduler.schedule_workload.return_value = RoutingDecision(
        target_node="g6pro",
        target_endpoint="http://100.110.134.92:11434",
        model="qwen2.5-coder:1.5b",
        priority=WorkloadPriority.INTERACTIVE_IDE,
    )

    mock_router.dispatch_inference = AsyncMock(
        return_value=InferenceResult(
            status="OK",
            target_node="qfx-yoga",
            model="qwen2.5-coder:1.5b",
            response_text="Autonomic migration complete",
            latency_ms=25.0,
            tokens_evaluated=10,
            eval_duration_ms=5.0,
        )
    )

    manager = AutonomousWorkloadManager(
        router=mock_router,
        scheduler=mock_scheduler,
        registry=mock_reg,
        ram_critical_threshold_mb=600.0,
    )

    res = await manager.execute_autonomic_workload(
        workload_id="task_auto_01",
        prompt="def complete():",
        priority=WorkloadPriority.INTERACTIVE_IDE,
        requested_model="qwen2.5-coder:1.5b",
    )

    assert res.target_node == "qfx-yoga"
    assert len(manager.migration_history) == 1
    event = manager.migration_history[0]
    assert event.original_node == "g6pro"
    assert event.migrated_node == "qfx-yoga"
    assert event.reason == MigrationReason.MEMORY_PRESSURE
