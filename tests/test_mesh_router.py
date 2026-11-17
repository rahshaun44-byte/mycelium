# tests/test_mesh_router.py
"""Unit tests for QuantumFlex Intelligent Mesh Router (Phase 3)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.mesh_discovery import (
    MeshSnapshot,
    ModelInfo,
    NodeCapacity,
    NodeReport,
    ServiceHealth,
)
from mcp_layer.mesh_registry import MeshRegistry
from mcp_layer.mesh_router import (
    MeshRouter,
    SecurityPerimeterViolation,
    assert_authorized_node,
)


def create_mock_snapshot() -> MeshSnapshot:
    yoga = NodeReport(
        node_name="qfx-yoga",
        tailscale_ip="100.72.3.123",
        role="Primary Engine",
        is_online=True,
        latency_ms=0.0,
        connection_mode="LOCAL",
        capacity=NodeCapacity(14000.0, 6000.0, 50.0, 0.0, 10.0),
        services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 0.5)},
        installed_models=[
            ModelInfo("amara:latest", "7.6B", "Q4", 4500.0),
            ModelInfo("qwen2.5-coder:7b", "7.6B", "Q4", 4500.0),
            ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0),
        ],
        resident_models=[],
        can_accept_workload=True,
    )

    g6 = NodeReport(
        node_name="g6pro",
        tailscale_ip="100.110.134.92",
        role="Worker",
        is_online=True,
        latency_ms=10.0,
        connection_mode="DIRECT_WIREGUARD",
        capacity=NodeCapacity(7500.0, 3000.0, 60.0, 0.0, 15.0),
        services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 10.0)},
        installed_models=[
            ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0),
            ModelInfo("nomic-embed-text:latest", "137M", "F16", 262.0),
        ],
        resident_models=[],
        can_accept_workload=True,
    )

    return MeshSnapshot(
        timestamp="2026-11-17T18:00:00Z",
        nodes={"qfx-yoga": yoga, "g6pro": g6},
        mesh_healthy=True,
        summary={"online_nodes": ["qfx-yoga", "g6pro"]},
    )


def test_security_perimeter_isolation():
    """Verifies that non-QuantumFlex hosts and IPs are rejected immediately."""
    # Authorized hosts must pass without error
    assert_authorized_node("127.0.0.1")
    assert_authorized_node("100.72.3.123")
    assert_authorized_node("100.110.134.92")
    assert_authorized_node("100.108.225.93")
    assert_authorized_node("http://100.110.134.92:11434")

    # Unauthorized LAN/WAN devices must be blocked fail-closed
    with pytest.raises(SecurityPerimeterViolation):
        assert_authorized_node("192.168.4.139")  # Unadmitted LAN device

    with pytest.raises(SecurityPerimeterViolation):
        assert_authorized_node("8.8.8.8")        # Public internet

    with pytest.raises(SecurityPerimeterViolation):
        assert_authorized_node("attacker.internal")


def test_model_suitability_routing_decisions():
    """Verifies that workload priority matches appropriate hardware and model."""
    registry = MeshRegistry()
    registry._snapshot = create_mock_snapshot()
    router = MeshRouter(registry=registry)

    # 1. P1 INTERACTIVE_IDE routes to g6pro worker with 1.5B model
    decision_ide = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    assert decision_ide.target_node == "g6pro"
    assert decision_ide.model == "qwen2.5-coder:1.5b"
    assert decision_ide.is_fallback is False

    # 2. P3 AGENT_EXECUTION routes to qfx-yoga (7B model; never to g6pro)
    decision_agent = router.select_route(WorkloadPriority.AGENT_EXECUTION)
    assert decision_agent.target_node == "qfx-yoga"
    assert "7b" in decision_agent.model.lower()
    assert decision_agent.is_fallback is False

    # 3. P4 VECTOR_INDEXING routes to g6pro (nomic embedding)
    decision_vec = router.select_route(WorkloadPriority.VECTOR_INDEXING)
    assert decision_vec.target_node == "g6pro"
    assert "nomic" in decision_vec.model.lower()


def test_router_circuit_breaker_fallback_to_local_yoga():
    """Verifies that when remote worker is degraded, router falls back to Yoga."""
    registry = MeshRegistry()
    registry._snapshot = create_mock_snapshot()
    router = MeshRouter(registry=registry)

    # Simulate g6pro degradation / circuit trip
    registry.mark_service_degraded("g6pro", "ollama", cooldown_sec=10.0)

    # Requesting P1 INTERACTIVE_IDE should now automatically select local fallback on Yoga
    decision = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    assert decision.target_node == "qfx-yoga"
    assert decision.is_fallback is True
    assert decision.target_endpoint == "http://127.0.0.1:11434"


def test_end_to_end_inference_dispatch():
    """Verifies end-to-end inference scheduling through the priority dispatcher."""
    async def _run():
        registry = MeshRegistry()
        registry._snapshot = create_mock_snapshot()
        router = MeshRouter(registry=registry)

        mock_payload = {
            "response": "ACK_ROUTER",
            "eval_count": 5,
            "eval_duration": 50000000,
        }

        with patch.object(router, "_execute_ollama_generate", new_callable=AsyncMock) as mock_exec:
            mock_exec.return_value = mock_payload
            router.dispatcher.register_tool("mesh.ollama.generate", mock_exec)

            result = await router.dispatch_inference(
                agent_id="test_agent",
                prompt="test prompt",
                priority=WorkloadPriority.INTERACTIVE_IDE,
            )

            assert result.status == "OK"
            assert result.target_node == "g6pro"
            assert result.response_text == "ACK_ROUTER"
            assert result.tokens_evaluated == 5

    asyncio.run(_run())


def test_all_workload_priorities_have_verified_fallback():
    """Guarantees every priority lane has a valid fallback ladder and resolves safely when primary fails."""
    from mcp_layer.mesh_router import MODEL_SUITABILITY_MATRIX

    registry = MeshRegistry()
    registry._snapshot = create_mock_snapshot()
    router = MeshRouter(registry=registry)

    for priority, rule in MODEL_SUITABILITY_MATRIX.items():
        # Every rule must define a fallback node and fallback ladder
        assert rule.fallback_node is not None, f"Priority {priority} missing fallback_node"
        assert len(rule.fallback_ladder) >= 1, f"Priority {priority} has empty fallback_ladder"

        # Simulate preferred node failure
        registry.mark_service_degraded(rule.preferred_node, "ollama", cooldown_sec=10.0)

        # Route must succeed and engage fallback safely
        decision = router.select_route(priority)
        assert decision.is_fallback is True
        assert decision.target_node is not None
        assert decision.target_endpoint is not None
        # assert_authorized_node extracts host and validates boundary
        clean_host = assert_authorized_node(decision.target_endpoint)
        assert clean_host in ("127.0.0.1", "100.72.3.123", "100.110.134.92")

        # Clear degradation for next check
        registry._degraded_overrides.clear()


def test_athena_rag_falls_back_from_yoga_to_g6pro():
    """Verifies bidirectional fallback: Athena RAG on Yoga falls back to worker g6pro when Yoga is degraded."""
    registry = MeshRegistry()
    registry._snapshot = create_mock_snapshot()
    router = MeshRouter(registry=registry)

    # When Yoga is degraded, Athena RAG must fall back to g6pro
    registry.mark_service_degraded("qfx-yoga", "ollama", cooldown_sec=10.0)
    decision = router.select_route(WorkloadPriority.ATHENA_RAG, requested_model="qwen2.5-coder:1.5b")
    assert decision.target_node == "g6pro"
    assert decision.is_fallback is True
    assert "100.110.134.92" in decision.target_endpoint

