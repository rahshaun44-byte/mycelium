#!/usr/bin/env python3
"""
Unit tests for the QuantumFlex Tripartite Mesh Security Framework.
Verifies the independent separation of Identity, Trust, and Authorization,
alongside dynamic active session invalidation.
"""

import pytest
from src.tripartite_quorum import (
    ActiveSessionRegistry,
    AuthStatus,
    DeviceIdentity,
    HardwareTrustProfile,
    OperationalAuthorization,
    TripartiteEnforcer,
    TrustLevel,
)


def test_session_invalidation_on_node_revocation():
    """Verify that revoking or suspending a node immediately invalidates active sessions."""
    registry = ActiveSessionRegistry()
    node_id = "g6pro"
    token = "session-token-abc-123"

    # Register active session
    registry.register_session(token, node_id)
    valid, _ = registry.validate_session(token)
    assert valid is True

    # Invalidate sessions upon revocation
    purged = registry.invalidate_node_sessions(node_id)
    assert purged == 1

    # Immediate rejection on presentation of existing session token
    valid_after, reason = registry.validate_session(token)
    assert valid_after is False
    assert "SESSION_NOT_FOUND" in reason or "NODE_REVOKED" in reason


def test_pavilion_trust_axis_blocks_privilege_escalation():
    """
    Establish that even if database authorization is tampered with to grant Pavilion
    'contract:settle', the Trust Axis independently rejects the operation because
    Pavilion has LEGACY_SOFTWARE_TRUST (No TPM).
    """
    enforcer = TripartiteEnforcer()

    pav_identity = DeviceIdentity(
        node_id="qfx-pavilion",
        public_key_fingerprint="sha256:pavilion-key",
        key_enrolled=True,
    )
    pav_trust = HardwareTrustProfile(
        trust_level=TrustLevel.LEGACY_SOFTWARE_TRUST,
        attestation_verified=False,
        nonce_freshness_verified=False,
    )
    # Simulating adversary who compromised DB to grant high permissions
    tampered_auth = OperationalAuthorization(
        status=AuthStatus.AUTHORIZED,
        permitted_purposes=frozenset({"settlement", "core-orchestration"}),
        permitted_operations=frozenset({"contract:settle", "sandbox:compute"}),
    )

    # 1. Privileged operation must be rejected by Trust Axis
    res = enforcer.evaluate_request(pav_identity, pav_trust, tampered_auth, "contract:settle")
    assert res.allowed is False
    assert res.decision_code in ("INSUFFICIENT_HARDWARE_TRUST", "LEGACY_NODE_RESTRICTION")
    assert "contract:settle" in res.rejection_reason

    # 2. Permitted sandbox compute succeeds
    res_sandbox = enforcer.evaluate_request(pav_identity, pav_trust, tampered_auth, "sandbox:compute")
    assert res_sandbox.allowed is True
    assert res_sandbox.decision_code == "TRIPARTITE_QUORUM_ADMITTED"


def test_g6pro_infrastructure_boundary():
    """Establish that G6Pro is admitted for Kafka streaming, but rejected for core engine orchestration."""
    enforcer = TripartiteEnforcer()

    g6_identity = DeviceIdentity(
        node_id="g6pro",
        public_key_fingerprint="sha256:g6pro-tpm2",
        key_enrolled=True,
    )
    g6_trust = HardwareTrustProfile(
        trust_level=TrustLevel.HARDWARE_DISCRETE_TPM2,
        attestation_verified=True,
        nonce_freshness_verified=True,
    )
    g6_auth = OperationalAuthorization(
        status=AuthStatus.AUTHORIZED,
        permitted_purposes=frozenset({"kafka-streaming", "telemetry-forwarding"}),
        permitted_operations=frozenset({"kafka:broker", "stream:ingest"}),
    )

    # Permitted streaming operation
    res_stream = enforcer.evaluate_request(g6_identity, g6_trust, g6_auth, "kafka:broker")
    assert res_stream.allowed is True

    # Unauthorized core orchestration operation
    res_core = enforcer.evaluate_request(g6_identity, g6_trust, g6_auth, "engine:orchestrate")
    assert res_core.allowed is False
    assert res_core.decision_code == "OPERATION_NOT_AUTHORIZED"


def test_stale_attestation_blocks_tier1_operations():
    """Establish that even an authorized Yoga node fails closed if its hardware attestation nonce is stale."""
    enforcer = TripartiteEnforcer()

    yoga_identity = DeviceIdentity(
        node_id="qfx-yoga",
        public_key_fingerprint="sha256:yoga-pluton",
        key_enrolled=True,
    )
    # Stale nonce / unverified attestation
    stale_trust = HardwareTrustProfile(
        trust_level=TrustLevel.HARDWARE_PLUTON_TPM2,
        attestation_verified=True,
        nonce_freshness_verified=False,  # Stale challenge!
    )
    yoga_auth = OperationalAuthorization(
        status=AuthStatus.AUTHORIZED,
        permitted_purposes=frozenset({"core-orchestration"}),
        permitted_operations=frozenset({"engine:orchestrate"}),
    )

    res = enforcer.evaluate_request(yoga_identity, stale_trust, yoga_auth, "engine:orchestrate")
    assert res.allowed is False
    assert res.decision_code == "ATTESTATION_UNVERIFIED_OR_STALE"


def test_unenrolled_identity_rejection():
    """Establish that an unknown/unenrolled node identity is rejected before trust or authorization evaluation."""
    enforcer = TripartiteEnforcer()

    unknown_identity = DeviceIdentity(
        node_id="rogue-node",
        public_key_fingerprint="sha256:unknown",
        key_enrolled=False,
    )
    trust = HardwareTrustProfile(
        trust_level=TrustLevel.HARDWARE_PLUTON_TPM2,
        attestation_verified=True,
        nonce_freshness_verified=True,
    )
    auth = OperationalAuthorization(
        status=AuthStatus.AUTHORIZED,
        permitted_purposes=frozenset({"core-orchestration"}),
        permitted_operations=frozenset({"engine:orchestrate"}),
    )

    res = enforcer.evaluate_request(unknown_identity, trust, auth, "engine:orchestrate")
    assert res.allowed is False
    assert res.decision_code == "UNENROLLED_DEVICE_IDENTITY"
