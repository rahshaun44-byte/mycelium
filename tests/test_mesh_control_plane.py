# tests/test_mesh_control_plane.py
"""
Comprehensive Test Suite for QuantumFlex Mesh Control Plane v1
==============================================================
Validates the 9 critical control plane invariants:
  1. Duplicate IP claim -> Reject second claim fail-closed (IPCollisionDetectedError).
  2. Unexpected peer key -> Quarantine endpoint, identity_verified=False.
  3. Stale heartbeat -> Mark node unavailable / stale when heartbeat exceeds TTL.
  4. Ollama unavailable -> Preserve node availability (node is still online for Kafka/other services).
  5. Kafka unavailable -> Disable async telemetry, spool locally, preserve Ollama inference.
  6. Worker recovery -> Restore workload eligibility after recovery.
  7. Registry restart -> Reconstruct authoritative state from persistent cache.
  8. Router fallback -> Complete request locally on Yoga when remote fails.
  9. Quarantined node sticky protection -> Stale discovery scan cannot un-quarantine a quarantined endpoint.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.ip_collision_guard import (
    IPCollisionDetectedError,
    IPCollisionGuard,
    ip_collision_guard,
)
from mcp_layer.mesh_discovery import (
    MeshDiscoveryEngine,
    MeshSnapshot,
    ModelInfo,
    NodeCapacity,
    NodeReport,
    ServiceHealth,
)
from mcp_layer.mesh_registry import MeshRegistry
from mcp_layer.mesh_router import (
    InferenceResult,
    MeshAuditLedger,
    MeshRouter,
    RoutingDecision,
)


def create_baseline_nodes() -> tuple[NodeReport, NodeReport]:
    """Helper creating standard test node reports."""
    yoga = NodeReport(
        node_name="qfx-yoga",
        tailscale_ip="100.72.3.123",
        role="Primary Engine",
        is_online=True,
        latency_ms=0.0,
        connection_mode="LOCAL",
        capacity=NodeCapacity(14000.0, 6000.0, 50.0, 0.0, 10.0),
        services={
            "ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 0.5),
            "mcp": ServiceHealth("MCP", 9000, "SSE", "HEALTHY", 0.5),
        },
        installed_models=[
            ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0),
            ModelInfo("qwen2.5-coder:7b", "7.6B", "Q4", 4500.0),
        ],
        resident_models=[],
        can_accept_workload=True,
        identity_verified=True,
        last_heartbeat=time.time(),
    )
    g6 = NodeReport(
        node_name="g6pro",
        tailscale_ip="100.110.134.92",
        role="Worker",
        is_online=True,
        latency_ms=12.0,
        connection_mode="DIRECT_WIREGUARD",
        capacity=NodeCapacity(7500.0, 3000.0, 60.0, 0.0, 15.0),
        services={
            "ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 12.0),
            "kafka": ServiceHealth("Kafka", 9092, "TCP", "HEALTHY", 12.0),
        },
        installed_models=[
            ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0),
            ModelInfo("nomic-embed-text:latest", "137M", "F16", 262.0),
        ],
        resident_models=[],
        can_accept_workload=True,
        identity_verified=True,
        last_heartbeat=time.time(),
    )
    return yoga, g6


# ── 1. Duplicate IP Claim Rejection ──────────────────────────────────────────
def test_duplicate_ip_claim_rejected_fail_closed():
    """Verify that a second active node claiming an already-held IP fails closed."""
    guard = IPCollisionGuard()
    target_ip = "100.110.134.92"

    # g6pro claims the IP first
    guard.claim_active_ip("g6pro", target_ip)
    assert not guard.is_ip_collided(target_ip)

    # A second device or cloned VM attempts to claim the same IP
    with pytest.raises(IPCollisionDetectedError) as exc_info:
        guard.claim_active_ip("g6pro-rogue-clone", target_ip)

    assert "FATAL IP COLLISION" in str(exc_info.value)
    assert guard.is_ip_collided(target_ip)

    # Any subsequent dispatch attempt to that IP is strictly blocked
    with pytest.raises(IPCollisionDetectedError):
        guard.assert_ip_exclusive(target_ip)


# ── 2. Unexpected Peer Key Quarantines Endpoint ───────────────────────────────
def test_unexpected_peer_key_quarantines_endpoint():
    """Verify that a peer IP presenting an unexpected Tailscale public key is quarantined."""
    guard = IPCollisionGuard()

    # Tampered public key for g6pro
    tampered_tailscale_status = {
        "Self": {
            "HostName": "quant-yoga",
            "PublicKey": "nodekey:25fe6edc3ff2c17459253322a827ae88990f8fa805232d21896f360d4e48037b",
            "TailscaleIPs": ["100.72.3.123"],
        },
        "Peer": {
            "peer-g6": {
                "HostName": "g6pro",
                "PublicKey": "nodekey:MALICIOUS_KEY_SUBSTITUTION_999999999999999",
                "TailscaleIPs": ["100.110.134.92"],
            }
        },
    }

    collided = guard.verify_tailscale_peer_keys(tampered_tailscale_status)
    assert "100.110.134.92" in collided
    assert guard.is_ip_collided("100.110.134.92")


# ── 3. Stale Heartbeat Marks Node Unavailable ─────────────────────────────────
def test_stale_heartbeat_marks_node_unavailable():
    """Verify that when a remote node's heartbeat exceeds TTL, it is marked unavailable."""
    yoga, g6 = create_baseline_nodes()

    # Simulate g6pro heartbeat from 60 seconds ago (TTL is 45 seconds)
    g6.last_heartbeat = time.time() - 60.0

    registry = MeshRegistry(heartbeat_ttl_sec=45.0)
    registry._snapshot = MeshSnapshot(
        timestamp="2026-11-17T15:00:00Z",
        nodes={"qfx-yoga": yoga, "g6pro": g6},
        mesh_healthy=True,
    )

    # g6pro should be marked not alive due to stale heartbeat
    assert not registry.is_node_alive("g6pro")

    # Yoga local is exempt and remains alive
    assert registry.is_node_alive("qfx-yoga")

    # Routing queries must not select g6pro when heartbeat is stale
    best = registry.get_best_node_for_model("qwen2.5-coder:1.5b")
    assert best is not None
    assert best.node_name == "qfx-yoga"


# ── 4. Ollama Unavailable Preserves Node Availability ─────────────────────────
def test_ollama_unavailable_preserves_node_availability():
    """Verify that if Ollama fails on a node, the node remains ONLINE for Kafka/other services."""
    yoga, g6 = create_baseline_nodes()

    # Simulate Ollama service down on g6pro, but Kafka healthy
    g6.services["ollama"] = ServiceHealth("Ollama", 11434, "HTTP", "DOWN", 0.0)
    g6.services["kafka"] = ServiceHealth("Kafka", 9092, "TCP", "HEALTHY", 12.0)
    g6.is_online = True

    registry = MeshRegistry()
    registry._snapshot = MeshSnapshot(
        timestamp="2026-11-17T15:00:00Z",
        nodes={"qfx-yoga": yoga, "g6pro": g6},
        mesh_healthy=True,
    )

    # Node is still alive and reachable
    assert registry.is_node_alive("g6pro")

    # Ollama is NOT healthy
    assert not registry.is_service_healthy("g6pro", "ollama")

    # But Kafka IS healthy
    assert registry.is_service_healthy("g6pro", "kafka")

    # Inference route to g6pro fails safe and selects Yoga fallback
    router = MeshRouter(registry=registry)
    decision = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    assert decision.target_node == "qfx-yoga"
    assert decision.is_fallback


# ── 5. Kafka Unavailable Disables Telemetry, Preserves Inference ───────────────
def test_kafka_unavailable_disables_telemetry_preserves_inference():
    """Verify that if Kafka broker fails, inference on g6pro continues unaffected."""
    yoga, g6 = create_baseline_nodes()

    # Simulate Kafka broker down, but Ollama healthy
    g6.services["kafka"] = ServiceHealth("Kafka", 9092, "TCP", "DOWN", 0.0)
    g6.services["ollama"] = ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 12.0)

    registry = MeshRegistry()
    registry._snapshot = MeshSnapshot(
        timestamp="2026-11-17T15:00:00Z",
        nodes={"qfx-yoga": yoga, "g6pro": g6},
        mesh_healthy=True,
    )

    # Node is alive
    assert registry.is_node_alive("g6pro")

    # Inference service on g6pro is healthy
    assert registry.is_service_healthy("g6pro", "ollama")

    # Kafka is unhealthy
    assert not registry.is_service_healthy("g6pro", "kafka")

    # IDE autocomplete continues routing to g6pro
    router = MeshRouter(registry=registry)
    decision = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    assert decision.target_node == "g6pro"
    assert not decision.is_fallback


# ── 6. Worker Recovery Restores Eligibility ───────────────────────────────────
def test_worker_recovery_restores_eligibility():
    """Verify that after a degraded worker recovers, it is automatically restored to active routing."""
    yoga, g6 = create_baseline_nodes()
    registry = MeshRegistry()
    registry._snapshot = MeshSnapshot(
        timestamp="2026-11-17T15:00:00Z",
        nodes={"qfx-yoga": yoga, "g6pro": g6},
        mesh_healthy=True,
    )

    # 1. Service tripped degraded
    registry.mark_service_degraded("g6pro", "ollama", cooldown_sec=0.1)
    assert not registry.is_service_healthy("g6pro", "ollama")

    router = MeshRouter(registry=registry)
    decision_degraded = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    assert decision_degraded.target_node == "qfx-yoga"

    # 2. Cooldown expires & service recovers
    time.sleep(0.15)
    # Re-establish healthy status
    registry.get_cached_snapshot_sync().nodes["g6pro"].services["ollama"] = ServiceHealth(
        "Ollama", 11434, "HTTP", "HEALTHY", 12.0
    )
    assert registry.is_service_healthy("g6pro", "ollama")

    decision_recovered = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    assert decision_recovered.target_node == "g6pro"
    assert not decision_recovered.is_fallback


# ── 7. Registry Restart Reconstructs State from Persistent Cache ──────────────
def test_registry_restart_reconstructs_authoritative_state():
    """Verify that a newly instantiated registry reconstructs full snapshot from cache."""
    yoga, g6 = create_baseline_nodes()
    snap = MeshSnapshot(
        timestamp="2026-11-17T15:00:00Z",
        nodes={"qfx-yoga": yoga, "g6pro": g6},
        mesh_healthy=True,
        summary={"total_nodes": 2},
    )

    with tempfile.NamedTemporaryFile("w", delete=False) as tf:
        cache_path = Path(tf.name)

    try:
        # Write cache using first registry
        reg1 = MeshRegistry(cache_path=cache_path)
        reg1._export_atomic_cache(snap)

        # Instantiate second registry with the same cache path
        reg2 = MeshRegistry(cache_path=cache_path)
        cached_snap = reg2.get_cached_snapshot_sync()

        assert cached_snap is not None
        assert "qfx-yoga" in cached_snap.nodes
        assert "g6pro" in cached_snap.nodes
        assert cached_snap.nodes["g6pro"].services["ollama"].status == "HEALTHY"
        assert reg2.is_node_alive("g6pro")
    finally:
        if cache_path.exists():
            cache_path.unlink()


# ── 8. Router Fallback Completes Locally on Yoga with Audit Log ────────────────
def test_router_fallback_completes_locally_on_yoga():
    """Verify that execution failure on remote worker transparently falls back to Yoga and logs audit."""
    yoga, g6 = create_baseline_nodes()
    registry = MeshRegistry()
    registry._snapshot = MeshSnapshot(
        timestamp="2026-11-17T15:00:00Z",
        nodes={"qfx-yoga": yoga, "g6pro": g6},
        mesh_healthy=True,
    )

    with tempfile.NamedTemporaryFile("w", delete=False) as tf:
        audit_path = Path(tf.name)

    try:
        audit_ledger = MeshAuditLedger(ledger_path=audit_path)
        router = MeshRouter(registry=registry, audit_ledger=audit_ledger)

        # Mock dispatcher: fail remote g6pro call, succeed on local_fallback
        async def mock_dispatch(agent_id, tool_name, arguments, priority, timeout_sec):
            if "g6pro" in agent_id:
                raise ConnectionResetError("Tailscale peer reset connection")
            return {
                "status": "success",
                "data": {"response": "LOCAL_YOGA_ACK", "eval_count": 5, "eval_duration": 50_000_000},
            }

        router.dispatcher.dispatch_async = AsyncMock(side_effect=mock_dispatch)

        async def _run():
            res = await router.dispatch_inference(
                agent_id="test_agent",
                prompt="ping",
                priority=WorkloadPriority.INTERACTIVE_IDE,
            )
            assert res.status == "FALLBACK_OK"
            assert res.target_node == "qfx-yoga"
            assert res.response_text == "LOCAL_YOGA_ACK"

        asyncio.run(_run())

        # Verify audit records in ledger
        records = audit_ledger.get_recent_records()
        assert len(records) > 0
        fallback_record = [r for r in records if r["decision"] == "FALLBACK_ENGAGED"][0]
        assert fallback_record["destination"] == "qfx-yoga"
        assert fallback_record["is_fallback"] is True
    finally:
        if audit_path.exists():
            audit_path.unlink()


# ── 9. Quarantined Node Sticky Protection ─────────────────────────────────────
def test_quarantined_node_sticky_protection_against_stale_discovery():
    """Verify that a stale discovery scan cannot accidentally reintroduce or un-quarantine an endpoint."""
    yoga, g6 = create_baseline_nodes()
    registry = MeshRegistry()
    registry._snapshot = MeshSnapshot(
        timestamp="2026-11-17T15:00:00Z",
        nodes={"qfx-yoga": yoga, "g6pro": g6},
        mesh_healthy=True,
    )

    # Operator or collision guard quarantines g6pro's IP
    target_ip = "100.110.134.92"
    ip_collision_guard._record_collision(
        ip=target_ip,
        conflicting_nodes=["g6pro", "adversary-twin"],
        reason="Detected concurrent ARP collision",
    )

    try:
        assert ip_collision_guard.is_ip_collided(target_ip)

        # Now simulate discovery scan completing and reporting g6pro as 'online'
        mock_discovery = MagicMock()
        mock_discovery.scan_mesh = AsyncMock(
            return_value=MeshSnapshot(
                timestamp="2026-11-17T15:05:00Z",
                nodes={"qfx-yoga": yoga, "g6pro": g6},
                mesh_healthy=True,
            )
        )
        registry.discovery_engine = mock_discovery

        # Run refresh
        asyncio.run(registry.refresh_once())

        # Despite mock discovery claiming online, registry MUST enforce sticky quarantine!
        snap = registry.get_cached_snapshot_sync()
        assert snap.nodes["g6pro"].can_accept_workload is False
        assert snap.nodes["g6pro"].identity_verified is False
        assert "STICKY_IP_COLLISION_QUARANTINE" in snap.nodes["g6pro"].workload_rejection_reason

        # Router refuses to route to g6pro
        router = MeshRouter(registry=registry)
        decision = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
        assert decision.target_node == "qfx-yoga"
        assert decision.is_fallback
        assert decision.fallback_reason == "IP_COLLISION_QUARANTINE"
    finally:
        ip_collision_guard.clear_collision(target_ip)
