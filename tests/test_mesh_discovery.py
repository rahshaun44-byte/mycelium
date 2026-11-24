# tests/test_mesh_discovery.py
"""Unit and integration tests for QuantumFlex Mesh Discovery (Phase 1)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import httpx

from mcp_layer.mesh_discovery import (
    MeshDiscoveryEngine,
    MeshSnapshot,
    ModelInfo,
    NodeCapacity,
    NodeReport,
    ServiceHealth,
    format_mesh_status,
)


def test_mesh_discovery_local_and_remote_success():
    """Verifies that discovery discovers local and remote nodes and formats cleanly."""
    async def _run():
        engine = MeshDiscoveryEngine(timeout_sec=1.0)

        # Mock Ollama tags response
        mock_tags_yoga = {
            "models": [
                {
                    "name": "qwen2.5-coder:7b",
                    "size": 4683087561,
                    "details": {"parameter_size": "7.6B", "quantization_level": "Q4_K_M"},
                }
            ]
        }
        mock_tags_g6 = {
            "models": [
                {
                    "name": "qwen2.5-coder:1.5b",
                    "size": 986062089,
                    "details": {"parameter_size": "1.5B", "quantization_level": "Q4_K_M"},
                }
            ]
        }
        mock_ps_g6 = {
            "models": [
                {
                    "name": "qwen2.5-coder:1.5b",
                    "size_vram": 986062089,
                    "expires_at": "2026-11-17T18:30:00Z",
                    "details": {"parameter_size": "1.5B", "quantization_level": "Q4_K_M"},
                }
            ]
        }

        async def mock_get(url: str, **kwargs):
            req = httpx.Request("GET", url)
            if "127.0.0.1" in url and "tags" in url:
                return httpx.Response(200, json=mock_tags_yoga, request=req)
            elif "100.110.134.92" in url and "tags" in url:
                return httpx.Response(200, json=mock_tags_g6, request=req)
            elif "100.110.134.92" in url and "ps" in url:
                return httpx.Response(200, json=mock_ps_g6, request=req)
            return httpx.Response(404, request=req)

        with patch.object(engine, "ping_tailscale_peer", new_callable=AsyncMock) as mock_ping, \
             patch.object(engine, "probe_tcp_port", new_callable=AsyncMock) as mock_tcp, \
             patch.object(httpx.AsyncClient, "get", side_effect=mock_get):

            mock_ping.side_effect = lambda ip: (True, 5.0, "DIRECT_WIREGUARD") if "110" in ip else (False, 0.0, "OFFLINE")
            mock_tcp.return_value = (True, 2.0)

            snapshot = await engine.scan_mesh()

            assert "qfx-yoga" in snapshot.nodes
            assert "g6pro" in snapshot.nodes
            assert snapshot.nodes["qfx-yoga"].is_online is True
            assert snapshot.nodes["g6pro"].is_online is True
            assert snapshot.nodes["g6pro"].connection_mode == "DIRECT_WIREGUARD"
            assert snapshot.nodes["g6pro"].services["kafka"].status == "HEALTHY"
            assert len(snapshot.nodes["g6pro"].installed_models) == 1
            assert len(snapshot.nodes["g6pro"].resident_models) == 1
            assert snapshot.nodes["g6pro"].resident_models[0].is_resident is True

            formatted = format_mesh_status(snapshot)
            assert "QUANTUMFLEX MESH STATUS" in formatted
            assert "qfx-yoga" in formatted
            assert "g6pro" in formatted
            assert "[RESIDENT IN RAM]" in formatted

    asyncio.run(_run())


def test_mesh_discovery_offline_node_rejection():
    """Verifies that an unreachable node is marked offline with explicit reason."""
    async def _run():
        engine = MeshDiscoveryEngine(timeout_sec=0.5)

        with patch.object(engine, "ping_tailscale_peer", new_callable=AsyncMock) as mock_ping:
            mock_ping.return_value = (False, 0.0, "OFFLINE")

            report = await engine.probe_node(
                "qfx-pixel",
                {"tailscale_ip": "100.108.225.93", "role": "HUD", "is_local": False, "ports": {}},
                MagicMock(),
            )

            assert report.is_online is False
            assert report.can_accept_workload is False
            assert report.workload_rejection_reason == "NODE_OFFLINE"

    asyncio.run(_run())


def test_format_mesh_status_structure():
    """Verifies string table rendering format."""
    dummy_node = NodeReport(
        node_name="test-node",
        tailscale_ip="100.64.0.1",
        role="Worker",
        is_online=True,
        latency_ms=10.5,
        connection_mode="DIRECT_WIREGUARD",
        capacity=NodeCapacity(8000.0, 4000.0, 50.0, 0.0, 10.0),
        services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 10.5)},
        installed_models=[ModelInfo("test:latest", "7B", "Q4", 4000.0)],
        resident_models=[],
        can_accept_workload=True,
    )
    snap = MeshSnapshot(
        timestamp="2026-11-17T18:00:00Z",
        nodes={"test-node": dummy_node},
        mesh_healthy=True,
        summary={"online_nodes": ["test-node"], "kafka_broker_online": True},
    )

    out = format_mesh_status(snap)
    assert "test-node" in out
    assert "10.5ms" in out
    assert "OLLAMA:11434" in out
    assert "test:latest" in out


def test_pavilion_discovered_online_remains_quarantined_and_restricted():
    """qfx-pavilion is in KNOWN_MESH_NODES; being ONLINE in Tailscale never promotes trust or workload acceptance."""
    from mcp_layer.mesh_discovery import KNOWN_MESH_NODES, NodeRole
    from mcp_layer.mesh_registry import MeshRegistry

    assert "qfx-pavilion" in KNOWN_MESH_NODES
    assert KNOWN_MESH_NODES["qfx-pavilion"]["tailscale_ip"] == "100.78.1.94"
    assert KNOWN_MESH_NODES["qfx-pavilion"]["role"] == NodeRole.LEGACY_QUARANTINE.value
    assert KNOWN_MESH_NODES["qfx-pavilion"]["ports"] == {}

    async def _run():
        engine = MeshDiscoveryEngine(timeout_sec=1.0)
        with patch.object(engine, "ping_tailscale_peer", new_callable=AsyncMock) as mock_ping, \
             patch.object(engine, "probe_tcp_port", new_callable=AsyncMock) as mock_tcp, \
             patch.object(httpx.AsyncClient, "get", new_callable=AsyncMock) as mock_get:
            req = httpx.Request("GET", "http://127.0.0.1:11434/api/tags")
            mock_get.return_value = httpx.Response(200, json={"models": []}, request=req)
            mock_tcp.return_value = (True, 1.5)
            mock_ping.side_effect = lambda ip: (
                (True, 148.0, "DERP_RELAY") if ip == "100.78.1.94" else (True, 15.0, "DIRECT_WIREGUARD")
            )

            with patch("mcp_layer.ip_collision_guard.ip_collision_guard.verify_tailscale_peer_keys", return_value=[]), \
                 patch("mcp_layer.ip_collision_guard.ip_collision_guard.verify_arp_neighbor_table", return_value=[]):
                snap = await engine.scan_mesh()

            pav = snap.nodes["qfx-pavilion"]
            assert pav.is_online is True
            assert pav.connectivity_state == "ONLINE"
            assert pav.identity_state == "VERIFIED"
            assert pav.hardware_integrity == "UNVERIFIED"
            assert pav.authorization_state == "RESTRICTED"
            assert pav.trust_state == "QUARANTINED"
            assert pav.can_accept_workload is False
            assert pav.workload_rejection_reason == "QUARANTINED_LEGACY_NODE"
            assert pav.services == {}

            yoga = snap.nodes["qfx-yoga"]
            assert yoga.connectivity_state == "ONLINE"
            assert yoga.identity_state == "VERIFIED"
            assert yoga.hardware_integrity == "ATTESTED"
            assert yoga.authorization_state == "AUTHORIZED"
            assert yoga.trust_state == "TRUSTED"

            rendered = format_mesh_status(snap)
            assert "qfx-pavilion" in rendered
            assert "TS-KEY-ID" in rendered
            assert "HW-ATTEST" in rendered
            assert "UNVERIFIED" in rendered
            assert "RESTRICTED" in rendered
            assert "QUARANTINED" in rendered

            # Defense-in-depth: even if services/models were somehow attached, MeshRegistry refuses QUARANTINED nodes
            pav.services["ollama"] = ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 5.0)
            pav.installed_models = [ModelInfo("rogue-model:latest", "1.5B", "Q4", 900.0, is_resident=True)]
            pav.resident_models = list(pav.installed_models)
            reg = MeshRegistry(discovery_engine=engine)
            reg._snapshot = snap
            assert reg.get_best_node_for_model("rogue-model:latest") is None
            assert reg.get_service_endpoint("ollama", preferred_node="qfx-pavilion") != "http://100.78.1.94:11434"

    asyncio.run(_run())


def test_amara_dashboard_separates_connectivity_identity_authorization_and_trust():
    """Dashboard distinguishes ONLINE/OFFLINE, VERIFIED/UNVERIFIED, AUTHORIZED/RESTRICTED, TRUSTED/QUARANTINED."""
    import json as _json
    import subprocess as _sp
    from amara import dashboard

    fake_ts = {
        "BackendState": "Running",
        "Self": {
            "TailscaleIPs": ["100.72.3.123"],
            "PublicKey": "nodekey:25fe6edc3ff2c17459253322a827ae88990f8fa805232d21896f360d4e48037b",
            "Online": True,
        },
        "Peer": {
            "k1": {
                "HostName": "g6pro",
                "DNSName": "g6pro-1.tailad5805.ts.net.",
                "TailscaleIPs": ["100.110.134.92"],
                "PublicKey": "nodekey:2614035185a77fa8041d6962b920ba1f6631924835c84c058fa556c35f6e865c",
                "Online": True,
                "Active": True,
            },
            "k2": {
                "HostName": "qfx-pavilion",
                "DNSName": "qfx-pavilion.tailad5805.ts.net.",
                "TailscaleIPs": ["100.78.1.94"],
                "PublicKey": "nodekey:844e509f91f9f4ed4766514de8f83649e5e4328c295ceaf6ef2af6b34ece015e",
                "Online": True,
                "Active": True,
            },
            "k3": {
                "HostName": "Pixel 11 Pro",
                "DNSName": "pixel-11-pro-1.tailad5805.ts.net.",
                "TailscaleIPs": ["100.108.225.93"],
                "PublicKey": "nodekey:FORGED_SPOOF_KEY_000000",
                "Online": True,
                "Active": True,
            },
        },
    }

    with patch.object(_sp, "run", return_value=_sp.CompletedProcess(["tailscale"], 0, _json.dumps(fake_ts), "")):
        nodes = {n["id"]: n for n in dashboard.get_live_mesh_nodes()}

    # Pavilion: ONLINE + VERIFIED Tailscale key, yet HW UNVERIFIED + RESTRICTED + QUARANTINED
    pav = nodes["qfx-pavilion"]
    assert pav["connectivity"] == "ONLINE"
    assert pav["identity"] == "VERIFIED"
    assert pav["hardware_integrity"] == "UNVERIFIED"
    assert pav["authorization"] == "RESTRICTED"
    assert pav["trust"] == "QUARANTINED"
    assert "Pluton" not in pav["hardware_trust"]
    assert "No TPM" in pav["hardware_trust"]

    # g6pro: active online trusted Kafka/worker node
    g6 = nodes["g6pro"]
    assert g6["connectivity"] == "ONLINE"
    assert g6["identity"] == "VERIFIED"
    assert g6["hardware_integrity"] == "ATTESTED"
    assert g6["authorization"] == "AUTHORIZED"
    assert g6["trust"] == "TRUSTED"

    # Negative control: forged peer key flips identity -> UNVERIFIED, authorization -> RESTRICTED, trust -> QUARANTINED
    pix = nodes["qfx-pixel"]
    assert pix["connectivity"] == "ONLINE"
    assert pix["identity"] == "UNVERIFIED"
    assert pix["hardware_integrity"] == "UNVERIFIED"
    assert pix["authorization"] == "RESTRICTED"
    assert pix["trust"] == "QUARANTINED"

    html = dashboard.generate_mesh_nodes_html(list(nodes.values()))
    assert "KEY-ID:VERIFIED" in html
    assert "HW:UNVERIFIED" in html
    assert "TRUST:QUARANTINED" in html
    assert "AUTH:RESTRICTED" in html


def test_amara_dashboard_fails_closed_when_tailscale_unavailable():
    """When Tailscale CLI fails or daemon is stopped, ALL nodes (including Yoga) fail closed to UNVERIFIED/QUARANTINED."""
    import json as _json
    import subprocess as _sp
    from amara import dashboard

    # Case 1: tailscale CLI non-zero exit
    with patch.object(_sp, "run", return_value=_sp.CompletedProcess(["tailscale"], 1, "", "tailscaled down")):
        nodes = dashboard.get_live_mesh_nodes()
    assert len(nodes) == 4
    for n in nodes:
        assert n["connectivity"] == "OFFLINE", f"{n['id']} did not fail closed on connectivity"
        assert n["identity"] == "UNVERIFIED", f"{n['id']} self-certified identity without Tailscale"
        assert n["hardware_integrity"] == "UNVERIFIED"
        assert n["authorization"] == "RESTRICTED"
        assert n["trust"] == "QUARANTINED"

    # Case 2: tailscaled BackendState == Stopped (cached Self.PublicKey must not be trusted as live)
    stopped_ts = {
        "BackendState": "Stopped",
        "Self": {
            "TailscaleIPs": ["100.72.3.123"],
            "PublicKey": "nodekey:25fe6edc3ff2c17459253322a827ae88990f8fa805232d21896f360d4e48037b",
            "Online": False,
        },
        "Peer": {},
    }
    with patch.object(_sp, "run", return_value=_sp.CompletedProcess(["tailscale"], 0, _json.dumps(stopped_ts), "")):
        nodes_stopped = dashboard.get_live_mesh_nodes()
    for n in nodes_stopped:
        assert n["connectivity"] == "OFFLINE"
        assert n["identity"] == "UNVERIFIED"
        assert n["authorization"] == "RESTRICTED"
        assert n["trust"] == "QUARANTINED"


def test_no_scheduler_or_router_path_can_bypass_quarantine():
    """Verifies MeshRouter, assert_authorized_node, and ResourceScheduler fail closed against quarantined nodes."""
    from mcp_layer.dispatcher import WorkloadPriority
    from mcp_layer.ip_collision_guard import SecurityPerimeterViolation
    from mcp_layer.mesh_discovery import NodeRole
    from mcp_layer.mesh_registry import MeshRegistry
    from mcp_layer.mesh_router import MeshRouter, assert_authorized_node
    from mcp_layer.resource_scheduler import ResourceScheduler

    # 1. Direct endpoint membrane blocks quarantined enrolled node IP and hostname
    with pytest.raises(SecurityPerimeterViolation):
        assert_authorized_node("http://100.78.1.94:11434")
    with pytest.raises(SecurityPerimeterViolation):
        assert_authorized_node("http://192.168.4.142:11434")
    with pytest.raises(SecurityPerimeterViolation):
        assert_authorized_node("qfx-pavilion")

    # 2. Router & Scheduler reject qfx-pavilion even if mocked online with healthy Ollama & models
    pav_report = NodeReport(
        node_name="qfx-pavilion",
        tailscale_ip="100.78.1.94",
        role=NodeRole.LEGACY_QUARANTINE.value,
        is_online=True,
        latency_ms=5.0,
        connection_mode="DIRECT_WIREGUARD",
        capacity=NodeCapacity(16000.0, 12000.0, 20.0, 0.0, 5.0),
        services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 5.0)},
        installed_models=[ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0, is_resident=True)],
        resident_models=[ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0, is_resident=True)],
        can_accept_workload=True,  # Even if caller forged can_accept_workload=True
        node_role=NodeRole.LEGACY_QUARANTINE,
    )
    yoga_report = NodeReport(
        node_name="qfx-yoga",
        tailscale_ip="100.72.3.123",
        role=NodeRole.ORCHESTRATOR.value,
        is_online=True,
        latency_ms=0.1,
        connection_mode="LOCAL",
        capacity=NodeCapacity(14000.0, 8000.0, 40.0, 0.0, 10.0),
        services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 0.5)},
        installed_models=[ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0, is_resident=False)],
        resident_models=[],
        can_accept_workload=True,
        node_role=NodeRole.ORCHESTRATOR,
    )

    reg = MeshRegistry()
    reg._snapshot = MeshSnapshot(
        timestamp="2026-11-24T22:00:00Z",
        nodes={"qfx-yoga": yoga_report, "qfx-pavilion": pav_report},
        mesh_healthy=True,
    )
    router = MeshRouter(registry=reg)
    sched = ResourceScheduler(registry=reg, router=router)

    viable, ep, _ = router._is_candidate_viable("qfx-pavilion", "ollama")
    assert viable is False and ep is None

    pav_score = sched.evaluate_node(
        "qfx-pavilion", "qwen2.5-coder:1.5b", WorkloadPriority.INTERACTIVE_IDE, pav_report
    )
    assert pav_score.eligible is False

    # 3. Dynamically quarantined worker (g6pro) must NOT bypass ResourceScheduler via healthy node_report fallback
    g6_quarantined = NodeReport(
        node_name="g6pro",
        tailscale_ip="100.110.134.92",
        role=NodeRole.INFERENCE_WORKER.value,
        is_online=True,
        latency_ms=5.0,
        connection_mode="DIRECT_WIREGUARD",
        capacity=NodeCapacity(7577.0, 5000.0, 30.0, 0.0, 10.0),
        services={"ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 5.0)},
        installed_models=[ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0, is_resident=True)],
        resident_models=[ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0, is_resident=True)],
        can_accept_workload=False,
        node_role=NodeRole.INFERENCE_WORKER,
        trust_state="QUARANTINED",
    )
    reg._quarantined_nodes.add("g6pro")
    reg._snapshot.nodes["g6pro"] = g6_quarantined
    g6_score = sched.evaluate_node(
        "g6pro", "qwen2.5-coder:1.5b", WorkloadPriority.INTERACTIVE_IDE, g6_quarantined
    )
    assert g6_score.eligible is False
    decision = sched.schedule_workload(WorkloadPriority.INTERACTIVE_IDE, "qwen2.5-coder:1.5b")
    assert decision.target_node == "qfx-yoga"

