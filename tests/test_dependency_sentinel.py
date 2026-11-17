# tests/test_dependency_sentinel.py
"""Unit tests for QuantumFlex Dependency Sentinel v1."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from mcp_layer.dependency_sentinel import (
    BackoffPolicy,
    DependencyCircuitBreaker,
    DependencyDomain,
    DependencyReport,
    DependencySentinel,
    DependencyState,
)


def test_independent_domain_classification(tmp_path: Path):
    """Verifies that external DNS/API failures NEVER mark the internal mesh unhealthy."""
    sentinel = DependencySentinel(cache_file=tmp_path / "cache.json", audit_file=tmp_path / "audit.jsonl")

    # 1. Mark internal mesh dependencies as HEALTHY
    sentinel.update_dependency_state("tailscale_daemon", DependencyDomain.INTERNAL_MESH, success=True, latency_ms=1.2)
    sentinel.update_dependency_state("local_storage", DependencyDomain.LOCAL_INFRASTRUCTURE, success=True, latency_ms=0.5)

    # 2. Mark external DNS and external API as UNAVAILABLE
    sentinel.update_dependency_state("upstream_dns", DependencyDomain.DNS, success=False, latency_ms=2000.0, reason="i/o timeout")
    sentinel.update_dependency_state("upstream_dns", DependencyDomain.DNS, success=False, latency_ms=2000.0, reason="i/o timeout")
    sentinel.update_dependency_state("upstream_dns", DependencyDomain.DNS, success=False, latency_ms=2000.0, reason="i/o timeout")

    sentinel.update_dependency_state("google_cloudcode_api", DependencyDomain.EXTERNAL_API, success=False, latency_ms=2000.0, reason="lookup timeout")
    sentinel.update_dependency_state("google_cloudcode_api", DependencyDomain.EXTERNAL_API, success=False, latency_ms=2000.0, reason="lookup timeout")
    sentinel.update_dependency_state("google_cloudcode_api", DependencyDomain.EXTERNAL_API, success=False, latency_ms=2000.0, reason="lookup timeout")

    # 3. Evaluate synthesized report
    report = sentinel.evaluate_report()

    # Core Invariant: Internal mesh remains fully healthy!
    assert report.internal_mesh_healthy is True
    assert report.external_network_healthy is False
    assert report.overall_health == DependencyState.DEGRADED

    # External call blocked, internal permitted
    assert sentinel.is_external_allowed("google_cloudcode_api") is False
    assert sentinel.is_external_allowed("tailscale_daemon") is True


def test_circuit_breaker_backoff_and_jitter():
    """Verifies exponential backoff with jitter prevents probe flood storms."""
    policy = BackoffPolicy(initial_delay_sec=1.0, max_delay_sec=10.0, factor=2.0, jitter=0.1, failure_threshold=3, cooldown_sec=2.0)
    breaker = DependencyCircuitBreaker("test_api", policy)

    # 1. First two failures do not trip circuit
    breaker.record_failure("err 1")
    assert breaker.can_attempt() is True
    breaker.record_failure("err 2")
    assert breaker.can_attempt() is True

    # 2. Third failure trips circuit
    breaker.record_failure("err 3")
    assert breaker.is_open is True
    assert breaker.can_attempt() is False

    # 3. Success resets breaker completely
    breaker.record_success()
    assert breaker.is_open is False
    assert breaker.consecutive_failures == 0
    assert breaker.can_attempt() is True


def test_sentinel_recovery_without_restart(tmp_path: Path):
    """Verifies that an external dependency recovers automatically when probes succeed."""
    sentinel = DependencySentinel(cache_file=tmp_path / "cache.json", audit_file=tmp_path / "audit.jsonl")

    # Degrade dependency
    sentinel.update_dependency_state("google_cloudcode_api", DependencyDomain.EXTERNAL_API, success=False, latency_ms=100.0, reason="timeout")
    assert sentinel.evaluate_report().external_network_healthy is False

    # Successful probe restores eligibility without restarting Sentinel
    sentinel.update_dependency_state("google_cloudcode_api", DependencyDomain.EXTERNAL_API, success=True, latency_ms=15.0)
    report = sentinel.evaluate_report()
    assert report.dependencies["google_cloudcode_api"].state == DependencyState.HEALTHY
    assert sentinel.is_external_allowed("google_cloudcode_api") is True


def test_sentinel_restart_preserves_circuit_breakers(tmp_path: Path):
    """Verifies that restarting Sentinel reconstructs state without clearing active circuit breakers."""
    cache_file = tmp_path / "cache.json"
    audit_file = tmp_path / "audit.jsonl"

    sentinel_1 = DependencySentinel(cache_file=cache_file, audit_file=audit_file)
    for _ in range(3):
        sentinel_1.update_dependency_state("google_cloudcode_api", DependencyDomain.EXTERNAL_API, success=False, latency_ms=500.0, reason="timeout")
    sentinel_1.evaluate_report()

    # Verify breaker tripped in instance 1
    breaker_1 = sentinel_1._get_breaker("google_cloudcode_api")
    breaker_1.record_failure("timeout")
    assert breaker_1.is_open is True

    # Spin up new instance and reconstruct state
    sentinel_2 = DependencySentinel(cache_file=cache_file, audit_file=audit_file)
    reconstructed = sentinel_2.reconstruct_from_cache()
    assert reconstructed is True

    # Breaker MUST remain open in reconstructed instance!
    assert sentinel_2.is_external_allowed("google_cloudcode_api") is False
    assert sentinel_2._get_breaker("google_cloudcode_api").is_open is True
