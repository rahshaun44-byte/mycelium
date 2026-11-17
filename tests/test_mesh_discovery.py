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
