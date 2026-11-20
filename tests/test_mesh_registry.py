# tests/test_mesh_registry.py
"""Unit tests for QuantumFlex Mesh Registry (Phase 2)."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcp_layer.mesh_discovery import (
    MeshSnapshot,
    ModelInfo,
    NodeCapacity,
    NodeReport,
    ServiceHealth,
)
from mcp_layer.mesh_registry import MeshRegistry


def create_mock_snapshot() -> MeshSnapshot:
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
            ModelInfo("amara:latest", "7.6B", "Q4", 4500.0),
            ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0),
        ],
        resident_models=[
            ModelInfo("amara:latest", "7.6B", "Q4", 4500.0, is_resident=True),
        ],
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
        services={
            "ollama": ServiceHealth("Ollama", 11434, "HTTP", "HEALTHY", 10.0),
            "kafka": ServiceHealth("Kafka", 9092, "TCP", "HEALTHY", 10.0),
        },
        installed_models=[
            ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0),
            ModelInfo("nomic-embed-text:latest", "137M", "F16", 262.0),
        ],
        resident_models=[
            ModelInfo("qwen2.5-coder:1.5b", "1.5B", "Q4", 940.0, is_resident=True),
        ],
        can_accept_workload=True,
    )

    return MeshSnapshot(
        timestamp="2026-11-17T18:00:00Z",
        nodes={"qfx-yoga": yoga, "g6pro": g6},
        mesh_healthy=True,
        summary={"online_nodes": ["qfx-yoga", "g6pro"], "kafka_broker_online": True},
    )


def test_registry_best_node_for_model_selection():
    """Verifies that model routing selects nodes with installed/resident models."""
    registry = MeshRegistry()
    registry._snapshot = create_mock_snapshot()

    # 1. nomic-embed-text only exists on g6pro
    node_nomic = registry.get_best_node_for_model("nomic-embed-text")
    assert node_nomic is not None
    assert node_nomic.node_name == "g6pro"

    # 2. amara only exists on yoga
    node_amara = registry.get_best_node_for_model("amara:latest")
    assert node_amara is not None
    assert node_amara.node_name == "qfx-yoga"

    # 3. qwen2.5-coder:1.5b exists on both, both have it resident, lowest latency wins (yoga is local)
    node_15b = registry.get_best_node_for_model("qwen2.5-coder:1.5b")
    assert node_15b is not None

    # 4. non-existent model returns None
    node_none = registry.get_best_node_for_model("nonexistent-model:70b")
    assert node_none is None


def test_registry_service_endpoint_resolution_and_fallback():
    """Verifies resolution of service endpoints with preferred node and fallback."""
    registry = MeshRegistry()
    registry._snapshot = create_mock_snapshot()

    # Preferred g6pro for kafka
    kafka_url = registry.get_service_endpoint("kafka", preferred_node="g6pro")
    assert kafka_url == "http://100.110.134.92:9092"

    # Preferred g6pro for ollama
    ollama_url = registry.get_service_endpoint("ollama", preferred_node="g6pro")
    assert ollama_url == "http://100.110.134.92:11434"

    # Degrade g6pro ollama manually (e.g. circuit breaker trip)
    registry.mark_service_degraded("g6pro", "ollama", cooldown_sec=10.0)

    # Now requesting preferred g6pro ollama falls back to yoga!
    fallback_url = registry.get_service_endpoint("ollama", preferred_node="g6pro")
    assert fallback_url == "http://127.0.0.1:11434"


def test_registry_atomic_cache_export():
    """Verifies atomic JSON cache export on snapshot update."""
    with tempfile.TemporaryDirectory() as tmpdir:
        cache_file = Path(tmpdir) / "test_mesh.json"
        registry = MeshRegistry(cache_path=cache_file)
        snap = create_mock_snapshot()

        registry._export_atomic_cache(snap)

        assert cache_file.exists()
        with open(cache_file, "r") as f:
            data = json.load(f)
        assert data["mesh_healthy"] is True
        assert "qfx-yoga" in data["nodes"]
        assert "g6pro" in data["nodes"]
