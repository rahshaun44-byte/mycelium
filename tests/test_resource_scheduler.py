# tests/test_resource_scheduler.py
"""
Test Suite: QuantumFlex Phase V2.1 Resource-Aware Scheduling
=============================================================
Certifies:
1. Model Memory Footprint Calculations:
   - 1.5B (1150MB), 7B (4700-4900MB), nomic (280MB).
2. Hardware Invariant Enforcement:
   - Prohibits heavy 7B models from ever being scheduled on g6pro (8GB RAM).
   - Pins 7B models to qfx-yoga (14GB RAM).
   - Completely disqualifies qfx-pixel (MOBILE_SIGNER) from compute workloads.
3. Resident Model Affinity Scoring:
   - Heavily rewards cache hits when a model is already resident in RAM (/api/ps).
4. Memory Headroom Disqualification:
   - Disqualifies candidates whose available RAM is insufficient for model + context headroom.
5. End-to-End Dynamic Workload Routing:
   - Selects optimal node considering RAM, latency, and cache hits.
"""

import pytest
from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.mesh_discovery import (
    ModelInfo,
    NodeCapacity,
    NodeReport,
    NodeRole,
    ServiceHealth,
)
from mcp_layer.mesh_registry import MeshRegistry
from mcp_layer.mesh_router import MeshRouter
from mcp_layer.resource_scheduler import (
    NodePlacementScore,
    ResourceScheduler,
)


@pytest.fixture
def mock_topology():
    """Builds a realistic snapshot of the 3-node QuantumFlex cluster."""
    yoga_cap = NodeCapacity(
        total_ram_mb=14624.4,
        available_ram_mb=7200.0,
        ram_usage_pct=50.7,
        swap_usage_pct=0.0,
        cpu_usage_pct=12.0,
    )
    g6pro_cap = NodeCapacity(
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
            services={
                "ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 0.5),
                "mcp": ServiceHealth("MCP", 9000, "SSE", "HEALTHY", 0.5),
            },
            installed_models=[
                ModelInfo("athena:latest", "1.5B", "Q4_K_M", 1150.0),
                ModelInfo("amara:latest", "7.6B", "Q4_K_M", 4900.0),
            ],
            resident_models=[
                ModelInfo("athena:latest", "1.5B", "Q4_K_M", 1150.0, is_resident=True),
            ],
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
            capacity=g6pro_cap,
            services={
                "ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 14.0),
                "kafka": ServiceHealth("Kafka", 9092, "TCP", "HEALTHY", 14.0),
            },
            installed_models=[
                ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4_K_M", 1150.0),
                ModelInfo("nomic-embed-text:latest", "137M", "F16", 280.0),
            ],
            resident_models=[
                ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4_K_M", 1150.0, is_resident=True),
            ],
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
            services={
                "adb": ServiceHealth("ADB Bridge", 5555, "TCP", "STANDBY", 210.0),
            },
            installed_models=[],
            resident_models=[],
            can_accept_workload=False,
            workload_rejection_reason="STANDBY_SIGNER_ONLY",
            node_role=NodeRole.MOBILE_SIGNER,
        ),
    }
    return nodes


def test_model_footprint_estimation():
    scheduler = ResourceScheduler()
    assert scheduler.estimate_model_footprint("qwen2.5-coder:1.5b") == 1150.0
    assert scheduler.estimate_model_footprint("amara:latest") == 4900.0
    assert scheduler.estimate_model_footprint("qwen2.5-coder:7b") == 4700.0
    assert scheduler.estimate_model_footprint("nomic-embed-text:latest") == 280.0


def test_heavy_7b_model_disqualifies_g6pro(mock_topology):
    """Invariant: 7B models must NEVER route to g6pro (8GB RAM)."""
    scheduler = ResourceScheduler()
    score_g6 = scheduler.evaluate_node(
        node_name="g6pro",
        model_name="amara:latest",
        workload_priority=WorkloadPriority.AGENT_EXECUTION,
        node_report=mock_topology["g6pro"],
    )
    assert not score_g6.eligible
    assert score_g6.disqualification_reason == "HARDWARE_INSUFFICIENT_FOR_HEAVY_MODEL"

    score_yoga = scheduler.evaluate_node(
        node_name="qfx-yoga",
        model_name="amara:latest",
        workload_priority=WorkloadPriority.AGENT_EXECUTION,
        node_report=mock_topology["qfx-yoga"],
    )
    assert score_yoga.eligible
    assert score_yoga.disqualification_reason is None
    assert score_yoga.total_score > 0


def test_pixel_completely_disqualified_from_compute(mock_topology):
    """Invariant: Pixel is a mobile hardware key anchor, exempt from compute."""
    scheduler = ResourceScheduler()
    score_pixel = scheduler.evaluate_node(
        node_name="qfx-pixel",
        model_name="qwen2.5-coder:1.5b",
        workload_priority=WorkloadPriority.INTERACTIVE_IDE,
        node_report=mock_topology["qfx-pixel"],
    )
    assert not score_pixel.eligible
    assert "ROLE_INELIGIBLE" in score_pixel.disqualification_reason or "STANDBY" in score_pixel.disqualification_reason


def test_resident_model_affinity_bonus(mock_topology):
    """If qwen2.5-coder:1.5b is resident on g6pro, it earns resident cache bonus."""
    scheduler = ResourceScheduler()
    score_g6 = scheduler.evaluate_node(
        node_name="g6pro",
        model_name="qwen2.5-coder:1.5b",
        workload_priority=WorkloadPriority.INTERACTIVE_IDE,
        node_report=mock_topology["g6pro"],
    )
    assert score_g6.eligible
    assert score_g6.is_resident is True
    assert score_g6.breakdown["resident_bonus"] == 50.0


def test_memory_headroom_exhaustion_disqualifies():
    """If available RAM is less than model size + context headroom, candidate is rejected."""
    scheduler = ResourceScheduler()
    tight_cap = NodeCapacity(
        total_ram_mb=7577.0,
        available_ram_mb=1200.0,  # 1200MB available
        ram_usage_pct=84.0,
        swap_usage_pct=0.0,
        cpu_usage_pct=10.0,
    )
    tight_node = NodeReport(
        node_name="g6pro",
        tailscale_ip="100.110.134.92",
        role="inference_worker",
        is_online=True,
        latency_ms=14.0,
        connection_mode="DIRECT_WIREGUARD",
        capacity=tight_cap,
        services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 14.0)},
        installed_models=[ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4_K_M", 1150.0)],
        resident_models=[],  # Not resident: loading 1150MB leaves only 50MB (< 512MB headroom)
        can_accept_workload=True,
        node_role=NodeRole.INFERENCE_WORKER,
    )

    score = scheduler.evaluate_node(
        node_name="g6pro",
        model_name="qwen2.5-coder:1.5b",
        workload_priority=WorkloadPriority.INTERACTIVE_IDE,
        node_report=tight_node,
    )
    assert not score.eligible
    assert "HEADROOM_EXHAUSTED" in score.disqualification_reason


def test_schedule_workload_picks_best_candidate(monkeypatch, mock_topology):
    """End-to-end test of schedule_workload selecting resident g6pro for IDE autocomplete."""
    from mcp_layer.mesh_discovery import MeshSnapshot

    fake_snapshot = MeshSnapshot(
        timestamp="2026-11-17T22:00:00Z",
        nodes=mock_topology,
        mesh_healthy=True,
    )

    scheduler = ResourceScheduler()
    monkeypatch.setattr(scheduler.registry, "get_cached_snapshot_sync", lambda: fake_snapshot)

    # IDE autocomplete with qwen2.5-coder:1.5b should select g6pro because it's resident
    decision = scheduler.schedule_workload(
        workload_priority=WorkloadPriority.INTERACTIVE_IDE,
        requested_model="qwen2.5-coder:1.5b",
    )
    assert decision.target_node == "g6pro"
    assert "100.110.134.92" in decision.target_endpoint

    # Heavy agent execution (amara:latest) must select qfx-yoga
    decision_heavy = scheduler.schedule_workload(
        workload_priority=WorkloadPriority.AGENT_EXECUTION,
        requested_model="amara:latest",
    )
    assert decision_heavy.target_node == "qfx-yoga"
    assert decision_heavy.target_endpoint in ("http://127.0.0.1:11434", "http://100.72.3.123:11434")
