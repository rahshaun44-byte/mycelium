# tests/test_ip_collision_guard.py
"""Unit tests for QuantumFlex IP Collision Guard & Anti-Aliasing Gate."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.ip_collision_guard import (
    AUTHORIZED_IPS,
    ENROLLED_MESH_IDENTITIES,
    IPCollisionDetectedError,
    IPCollisionGuard,
    SecurityPerimeterViolation,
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
from mcp_layer.mesh_router import MeshRouter, assert_authorized_node


def test_static_enrolled_inventory_uniqueness():
    """Validates that enrolled inventory defines strictly unique IPs."""
    guard = IPCollisionGuard()
    seen = set()
    for name, ident in ENROLLED_MESH_IDENTITIES.items():
        assert ident.tailscale_ip not in seen, f"Duplicate IP found: {ident.tailscale_ip}"
        seen.add(ident.tailscale_ip)


def test_perimeter_violation_for_foreign_ip():
    """Validates that any non-QuantumFlex device is strictly rejected."""
    guard = IPCollisionGuard()
    with pytest.raises(SecurityPerimeterViolation):
        guard.assert_authorized_node("192.168.1.99")

    with pytest.raises(SecurityPerimeterViolation):
        guard.assert_authorized_node("http://10.0.0.1:8080/malicious")

    # Authorized nodes should pass
    assert guard.assert_authorized_node("100.110.134.92") == "100.110.134.92"
    assert guard.assert_authorized_node("100.72.3.123") == "100.72.3.123"
    assert guard.assert_authorized_node("127.0.0.1") == "127.0.0.1"


def test_active_claim_collision_detection():
    """Validates that two nodes claiming the same IP trips the collision breaker."""
    guard = IPCollisionGuard()
    test_ip = "100.110.134.92"

    # First claim by g6pro succeeds
    guard.claim_active_ip("g6pro", test_ip)
    assert not guard.is_ip_collided(test_ip)

    # Second concurrent claim by a rogue or duplicate node fails immediately
    with pytest.raises(IPCollisionDetectedError) as exc_info:
        guard.claim_active_ip("rogue-clone", test_ip)

    assert "FATAL IP COLLISION" in str(exc_info.value)
    assert guard.is_ip_collided(test_ip)

    # Subsequent assertions fail closed
    with pytest.raises(IPCollisionDetectedError):
        guard.assert_ip_exclusive(test_ip)


def test_tailscale_peer_key_spoof_detection():
    """Detects when an active Tailscale peer IP has a spoofed or mismatched public key."""
    guard = IPCollisionGuard()

    # Simulated Tailscale status with an unauthorized key for g6pro
    spoofed_tailscale_data = {
        "Self": {
            "HostName": "quant-yoga",
            "PublicKey": "nodekey:25fe6edc3ff2c17459253322a827ae88990f8fa805232d21896f360d4e48037b",
            "TailscaleIPs": ["100.72.3.123"],
        },
        "Peer": {
            "peer-1": {
                "HostName": "g6pro",
                "PublicKey": "nodekey:INTRUDER_UNAUTHORIZED_SPOOF_KEY_1234567890",
                "TailscaleIPs": ["100.110.134.92"],
            }
        },
    }

    collided = guard.verify_tailscale_peer_keys(spoofed_tailscale_data)
    assert "100.110.134.92" in collided
    assert guard.is_ip_collided("100.110.134.92")


def test_tailscale_peer_duplicate_ip_detection():
    """Detects when two peers in Tailscale report the exact same IP address."""
    guard = IPCollisionGuard()

    duplicate_tailscale_data = {
        "Self": {
            "HostName": "quant-yoga",
            "PublicKey": "nodekey:25fe6edc3ff2c17459253322a827ae88990f8fa805232d21896f360d4e48037b",
            "TailscaleIPs": ["100.72.3.123"],
        },
        "Peer": {
            "peer-1": {
                "HostName": "g6pro-primary",
                "PublicKey": "nodekey:2614035185a77fa8041d6962b920ba1f6631924835c84c058fa556c35f6e865c",
                "TailscaleIPs": ["100.110.134.92"],
            },
            "peer-2": {
                "HostName": "g6pro-secondary-duplicate",
                "PublicKey": "nodekey:another_key_0000000000000000000000000000000",
                "TailscaleIPs": ["100.110.134.92"],
            },
        },
    }

    collided = guard.verify_tailscale_peer_keys(duplicate_tailscale_data)
    assert "100.110.134.92" in collided
    assert guard.is_ip_collided("100.110.134.92")


def test_arp_neighbor_table_mac_spoof_detection():
    """Detects ARP spoofing or MAC aliasing for enrolled LAN IP addresses."""
    guard = IPCollisionGuard()

    # Enrolled MAC for 192.168.4.148 (g6pro) is f0:03:8c:72:a3:60
    fake_arp_table = """
    IP address       HW type     Flags       HW address            Mask     Device
    192.168.4.148    0x1         0x2         aa:bb:cc:dd:ee:ff     *        wlp3s0
    192.168.4.1      0x1         0x2         a4:99:a8:7e:93:b2     *        wlp3s0
    """

    collided = guard.verify_arp_neighbor_table(fake_arp_table)
    assert "192.168.4.148" in collided
    assert guard.is_ip_collided("192.168.4.148")


def test_router_prevents_dispatch_to_collided_ip():
    """Validates that router refuses to select or dispatch to an IP undergoing collision."""
    from mcp_layer.ip_collision_guard import ip_collision_guard

    # Clean test state
    ip_collision_guard.clear_collision("100.110.134.92")

    registry = MeshRegistry()
    yoga = NodeReport(
        node_name="qfx-yoga",
        tailscale_ip="100.72.3.123",
        role="Primary Engine",
        is_online=True,
        latency_ms=0.0,
        connection_mode="LOCAL",
        capacity=NodeCapacity(14000.0, 6000.0, 50.0, 0.0, 10.0),
        services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 0.5)},
        installed_models=[ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0)],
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
        installed_models=[ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0)],
        resident_models=[],
        can_accept_workload=True,
    )
    registry._snapshot = MeshSnapshot(
        timestamp="2026-11-17T15:00:00Z",
        nodes={"qfx-yoga": yoga, "g6pro": g6},
        mesh_healthy=True,
    )

    router = MeshRouter(registry=registry)

    # Without collision, INTERACTIVE_IDE routes to preferred g6pro
    decision_normal = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    assert decision_normal.target_node == "g6pro"
    assert not decision_normal.is_fallback

    # Now simulate an IP collision on g6pro's IP
    ip_collision_guard._record_collision(
        ip="100.110.134.92",
        conflicting_nodes=["g6pro", "rogue-twin"],
        reason="Test duplicate IP collision injection",
    )

    # Router must reject g6pro and fallback to Yoga fail-closed
    decision_collided = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    assert decision_collided.target_node == "qfx-yoga"
    assert decision_collided.is_fallback
    assert decision_collided.fallback_reason == "IP_COLLISION_QUARANTINE"

    # Cleanup
    ip_collision_guard.clear_collision("100.110.134.92")


def test_arp_collision_never_records_a_household_device_mac(monkeypatch):
    """The LAN is shared with family devices (2026-11-24). If DHCP hands an enrolled
    node's address to someone else's phone or tablet, the guard must still detect the
    mismatch but must not store that device's MAC (or anything identifying it) in the
    collision record, the Ghost sink, or the log."""
    guard = IPCollisionGuard()
    absorbed = []
    monkeypatch.setattr(guard.ghost_sink, "absorb_anomaly", lambda **kw: absorbed.append(kw))
    family_mac = "aa:bb:cc:dd:ee:ff"
    fake_arp_table = f"""
    IP address       HW type     Flags       HW address            Mask     Device
    192.168.4.148    0x1         0x2         {family_mac}     *        wlp3s0
    """
    collided = guard.verify_arp_neighbor_table(fake_arp_table)
    assert "192.168.4.148" in collided          # still detected
    rec = guard._quarantined_collisions["192.168.4.148"]
    blob = repr(rec) + repr(absorbed)
    assert family_mac not in blob.lower()
    assert "aabbccddeeff" not in blob.lower().replace(":", "")


def test_guard_assert_authorized_node_matches_router_semantics():
    """2026-11-24 review: the guard's assert_authorized_node() still admitted the
    quarantined qfx-pavilion while the router-level wrapper of the same name blocked
    it. One name must mean one thing: both block quarantined hosts. Inventory
    membership (quarantine-agnostic) is the separately named assert_enrolled_host()."""
    from mcp_layer import mesh_router
    guard = IPCollisionGuard()
    for target in ("http://100.78.1.94:11434", "qfx-pavilion", "192.168.4.142"):
        with pytest.raises(SecurityPerimeterViolation):
            guard.assert_authorized_node(target)
        with pytest.raises(SecurityPerimeterViolation):
            mesh_router.assert_authorized_node(target)
    # Trusted nodes still pass through both.
    assert guard.assert_authorized_node("100.110.134.92") == "100.110.134.92"
    # Inventory check still sees the quarantined node (needed for collision tracking).
    assert guard.assert_enrolled_host("100.78.1.94") == "100.78.1.94"
    with pytest.raises(SecurityPerimeterViolation):
        guard.assert_enrolled_host("192.168.1.99")


def test_collision_tracking_still_covers_the_quarantined_node():
    """Quarantine blocks dispatch, not visibility: a duplicate claim on the
    Pavilion's address must still trip the collision breaker."""
    guard = IPCollisionGuard()
    monkey_absorbed = []
    guard.ghost_sink.absorb_anomaly = lambda **kw: monkey_absorbed.append(kw)
    guard.claim_active_ip("qfx-pavilion", "100.78.1.94")
    try:
        guard.claim_active_ip("qfx-yoga", "100.78.1.94")
    except Exception:
        pass
    assert guard.is_ip_collided("100.78.1.94")
