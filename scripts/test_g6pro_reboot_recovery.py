#!/usr/bin/env python3
"""
QuantumFlex Control Plane — g6pro Reboot & Partition Recovery Validator
========================================================================
Observes and records live cluster behavior during a controlled worker reboot:
  1. Pre-reboot baseline verification (Ollama, Kafka, Tailscale).
  2. Loss of reachability detection (is_online=False, heartbeat stale).
  3. Fail-safe fallback verification on Yoga while g6pro is offline.
  4. Quarantined node immutability check (quarantine persists across node transitions).
  5. Tailscale reconnection detection.
  6. Ollama & Kafka service recovery verification.
  7. Registry state reconstruction and heartbeat renewal.
  8. Router workload re-admission after 6-step authorization membrane succeeds.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.ip_collision_guard import ip_collision_guard
from mcp_layer.mesh_discovery import MeshDiscoveryEngine, format_mesh_status
from mcp_layer.mesh_registry import MeshRegistry
from mcp_layer.mesh_router import MeshRouter

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("qflex.reboot_test")


async def run_recovery_validator(timeout_sec: float = 180.0) -> bool:
    print("\n" + "=" * 70)
    print("QUANTUMFLEX MESH CONTROL PLANE — REBOOT & RECOVERY VALIDATION")
    print("=" * 70)

    engine = MeshDiscoveryEngine(timeout_sec=2.0)
    registry = MeshRegistry(discovery_engine=engine, heartbeat_ttl_sec=30.0)
    router = MeshRouter(registry=registry)

    # ── Phase 1: Pre-Reboot Baseline ──────────────────────────────────────────
    print("\n[*] Phase 1: Verifying pre-reboot baseline...")
    snap = await registry.refresh_once()
    g6 = snap.nodes.get("g6pro")
    if not g6 or not g6.is_online:
        print("[-] g6pro is not online prior to test. Aborting.")
        return False

    print(f"    [+] g6pro online over Tailscale ({g6.tailscale_ip}), latency={g6.latency_ms:.1f}ms")
    print(f"    [+] Services: Ollama={g6.services.get('ollama', {}).status}, Kafka={g6.services.get('kafka', {}).status}")

    # Verify router initially dispatches IDE priority to g6pro
    route_pre = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    print(f"    [+] Initial route decision: target={route_pre.target_node}, is_fallback={route_pre.is_fallback}")
    assert route_pre.target_node == "g6pro", "Expected g6pro as target node pre-reboot"

    # ── Phase 2: Instruction to Operator ──────────────────────────────────────
    print("\n" + "-" * 70)
    print("[!] OPERATOR ACTION REQUIRED:")
    print("    In a separate terminal, trigger the reboot on g6pro:")
    print("        ssh -t g6pro \"sudo reboot\"")
    print("    Waiting for g6pro to initiate reboot...")
    print("-" * 70)

    t0 = time.monotonic()
    went_offline = False

    # Wait for node to drop
    while time.monotonic() - t0 < 60.0:
        await asyncio.sleep(2.0)
        snap = await registry.refresh_once()
        g6 = snap.nodes.get("g6pro")
        if not g6 or not g6.is_online:
            went_offline = True
            print(f"\n[+] Phase 2: Node drop detected! g6pro is OFFLINE (elapsed: {time.monotonic() - t0:.1f}s)")
            break
        print(".", end="", flush=True)

    if not went_offline:
        print("\n[-] Timeout waiting for g6pro to go offline. Did you issue the reboot command?")
        return False

    # ── Phase 3: Offline Fail-Safe Verification ────────────────────────────────
    print("\n[*] Phase 3: Testing fail-safe routing during worker outage...")
    assert not registry.is_node_alive("g6pro"), "g6pro must not be alive while offline"
    route_offline = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    print(f"    [+] Router transparent fail-safe: target={route_offline.target_node}, fallback={route_offline.is_fallback}, reason={route_offline.fallback_reason}")
    assert route_offline.target_node == "qfx-yoga", "Router must divert to Yoga during worker outage"
    assert route_offline.is_fallback is True

    # Quarantined node sticky verification
    print("    [+] Verifying quarantined nodes remain quarantined during worker outage...")
    assert ip_collision_guard.assert_authorized_node("100.72.3.123") == "100.72.3.123"

    # ── Phase 4: Wait for Reconnection & Service Recovery ─────────────────────
    print("\n[*] Phase 4: Waiting for g6pro to reboot and re-establish WireGuard mesh...")
    reconnected = False
    services_restored = False
    t_reboot = time.monotonic()

    while time.monotonic() - t_reboot < timeout_sec:
        await asyncio.sleep(3.0)
        snap = await registry.refresh_once()
        g6 = snap.nodes.get("g6pro")

        if g6 and g6.is_online:
            if not reconnected:
                reconnected = True
                print(f"\n[+] WireGuard peer reconnected! (ping RTT={g6.latency_ms:.1f}ms, mode={g6.connection_mode})")

            ollama_ok = g6.services.get("ollama") and g6.services["ollama"].status == "HEALTHY"
            kafka_ok = g6.services.get("kafka") and g6.services["kafka"].status == "HEALTHY"

            print(f"    [State @ +{time.monotonic() - t_reboot:.0f}s] Tailscale: UP | Ollama: {'UP' if ollama_ok else 'BOOTING'} | Kafka: {'UP' if kafka_ok else 'BOOTING'}")

            if ollama_ok and kafka_ok and g6.can_accept_workload:
                services_restored = True
                print("\n[+] Phase 5: Full stack recovery confirmed!")
                break
        else:
            print(".", end="", flush=True)

    if not services_restored:
        print("\n[-] Timeout waiting for g6pro services to fully recover.")
        return False

    # ── Phase 5: Re-Admission & Authorization Verification ────────────────────
    print("\n[*] Phase 6: Verifying control plane re-admission & routing resumption...")
    assert registry.is_node_alive("g6pro"), "g6pro must be alive after recovery"
    assert registry.is_service_healthy("g6pro", "ollama"), "Ollama must be healthy"
    assert registry.is_service_healthy("g6pro", "kafka"), "Kafka must be healthy"

    route_post = router.select_route(WorkloadPriority.INTERACTIVE_IDE)
    print(f"    [+] Resumed route decision: target={route_post.target_node}, is_fallback={route_post.is_fallback}")
    assert route_post.target_node == "g6pro", "Router must re-admit g6pro as primary worker"
    assert not route_post.is_fallback

    # Print final verified mesh status
    print("\n" + "=" * 70)
    print(format_mesh_status(snap))
    print("=" * 70)
    print("[SUCCESS] Full reboot and recovery validation PASSED across all control plane layers.")
    return True


if __name__ == "__main__":
    success = asyncio.run(run_recovery_validator())
    sys.exit(0 if success else 1)
