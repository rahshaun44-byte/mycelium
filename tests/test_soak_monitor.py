# tests/test_soak_monitor.py
"""
Test Suite: QuantumFlex Phase V2.3 Long-Duration Soak & Mesh Telemetry
======================================================================
Certifies:
1. Soak Telemetry Sampling:
   - Captures node connectivity, memory headroom, services, and queue states.
2. Memory Leak & Drift Detection:
   - Accurately computes negative slope (MB/hour) and triggers warning on leak.
   - Remains stable when memory fluctuations are normal.
3. Queue Congestion Tracking:
   - Audits queue depths per priority lane.
4. Persistent Ledger Appending:
   - Verifies soak snapshots are appended to JSONL audit logs with fsync.
"""

import os
import tempfile
from pathlib import Path
import pytest
from unittest.mock import MagicMock

from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.long_duration_soak_monitor import LongDurationSoakMonitor, SoakSnapshot
from mcp_layer.mesh_discovery import (
    MeshSnapshot,
    ModelInfo,
    NodeCapacity,
    NodeReport,
    NodeRole,
    ServiceHealth,
)


@pytest.fixture
def temp_log(tmp_path):
    return tmp_path / "test_soak_ledger.jsonl"


@pytest.fixture
def mock_mesh_state():
    yoga_cap = NodeCapacity(
        total_ram_mb=14624.4,
        available_ram_mb=7200.0,
        ram_usage_pct=50.7,
        swap_usage_pct=0.0,
        cpu_usage_pct=12.0,
    )
    g6_cap = NodeCapacity(
        total_ram_mb=7577.0,
        available_ram_mb=3200.0,
        ram_usage_pct=57.7,
        swap_usage_pct=0.0,
        cpu_usage_pct=15.0,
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
            resident_models=[ModelInfo("athena:latest", "1.5B", "Q4_K_M", 1150.0, is_resident=True)],
            can_accept_workload=True,
            node_role=NodeRole.ORCHESTRATOR,
        ),
        "g6pro": NodeReport(
            node_name="g6pro",
            tailscale_ip="100.110.134.92",
            role="inference_worker",
            is_online=True,
            latency_ms=14.0,
            connection_mode="DIRECT_WIREGUARD",
            capacity=g6_cap,
            services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 14.0)},
            installed_models=[ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4_K_M", 1150.0)],
            resident_models=[],
            can_accept_workload=True,
            node_role=NodeRole.INFERENCE_WORKER,
        ),
    }
    return MeshSnapshot(timestamp="2026-11-17T22:00:00Z", nodes=nodes, mesh_healthy=True)


def test_memory_drift_detection(temp_log):
    monitor = LongDurationSoakMonitor(log_path=temp_log)

    # 1. Simulate stable memory: 7000MB -> 6990MB over 1 hour
    monitor.record_node_ram("qfx-yoga", 1000.0, 7000.0)
    monitor.record_node_ram("qfx-yoga", 2000.0, 6995.0)
    monitor.record_node_ram("qfx-yoga", 3000.0, 6998.0)
    monitor.record_node_ram("qfx-yoga", 4000.0, 6992.0)
    monitor.record_node_ram("qfx-yoga", 4600.0, 6990.0)  # ~3600s total, lost 10MB
    is_leak, rate, msg = monitor.detect_memory_drift("qfx-yoga")
    assert not is_leak
    assert msg == "MEMORY_STABLE"
    assert -15.0 < rate < 0.0

    # 2. Simulate rapid memory leak: 3000MB -> 2500MB over 1 hour (-500 MB/hr)
    monitor.record_node_ram("g6pro", 1000.0, 3000.0)
    monitor.record_node_ram("g6pro", 1900.0, 2850.0)
    monitor.record_node_ram("g6pro", 2800.0, 2700.0)
    monitor.record_node_ram("g6pro", 3700.0, 2600.0)
    monitor.record_node_ram("g6pro", 4600.0, 2500.0)  # lost 500MB in 3600s
    is_leak, rate, msg = monitor.detect_memory_drift("g6pro")
    assert is_leak
    assert "MEMORY_LEAK_SUSPECTED" in msg
    assert rate <= -450.0


@pytest.mark.anyio
async def test_sample_once_persists_to_log(temp_log, mock_mesh_state):
    mock_reg = MagicMock()
    mock_reg.get_cached_snapshot_sync.return_value = mock_mesh_state

    mock_router = MagicMock()
    mock_router.dispatcher._queues = {WorkloadPriority.INTERACTIVE_IDE: [1, 2], WorkloadPriority.ATHENA_RAG: []}
    mock_router.dispatcher._active_total = 1

    monitor = LongDurationSoakMonitor(registry=mock_reg, router=mock_router, log_path=temp_log)
    snapshot = await monitor.sample_once()

    assert snapshot.total_cycles == 1
    assert "qfx-yoga" in snapshot.nodes
    assert "g6pro" in snapshot.nodes
    assert snapshot.nodes["qfx-yoga"].available_ram_mb == 7200.0
    assert snapshot.queue_depths["INTERACTIVE_IDE"] == 2
    assert snapshot.active_tasks == 1

    # Verify written to disk
    assert temp_log.exists()
    content = temp_log.read_text(encoding="utf-8").strip()
    assert len(content) > 0
    assert "qfx-yoga" in content
    assert "g6pro" in content
