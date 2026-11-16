#!/usr/bin/env python3
"""
QuantumFlex Tripartite Mesh Security Framework (Milestone D28 Foundation)
=========================================================================
Implements the strict separation of three independent device properties:
  1. Identity      : Which device is communicating? (Cryptographic key / ID)
  2. Trust         : What verifiable hardware evidence supports its security posture?
                     (TPM 2.0 Quote, StrongBox Attestation, Legacy Software Trust)
  3. Authorization : What specific operations may it perform? (Least-privilege capabilities)

Fundamental Invariant:
  "A database entry marked AUTHORIZED does not make a node trusted for every operation.
   A valid signature does not prove underlying hardware claims.
   An admitted node receives only explicitly authorized privileges, and loses them
   immediately when its trust conditions fail."
"""

from __future__ import annotations

import enum
import time
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Set, Tuple


class TrustLevel(enum.Enum):
    HARDWARE_PLUTON_TPM2 = "HARDWARE_PLUTON_TPM2"
    HARDWARE_STRONGBOX = "HARDWARE_STRONGBOX"
    HARDWARE_DISCRETE_TPM2 = "HARDWARE_DISCRETE_TPM2"
    LEGACY_SOFTWARE_TRUST = "LEGACY_SOFTWARE_TRUST"
    UNATTESTED = "UNATTESTED"


class AuthStatus(enum.Enum):
    AUTHORIZED = "AUTHORIZED"
    SUSPENDED = "SUSPENDED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"
    PENDING = "PENDING"


@dataclass(frozen=True)
class DeviceIdentity:
    node_id: str
    public_key_fingerprint: str
    key_enrolled: bool


@dataclass(frozen=True)
class HardwareTrustProfile:
    trust_level: TrustLevel
    attestation_verified: bool
    evidence_digest: Optional[str] = None
    nonce_freshness_verified: bool = False
    pqc_algorithm: str = "Standard-WireGuard"


@dataclass(frozen=True)
class OperationalAuthorization:
    status: AuthStatus
    permitted_purposes: FrozenSet[str]
    permitted_operations: FrozenSet[str]


@dataclass(frozen=True)
class TripartiteEvaluationResult:
    allowed: bool
    decision_code: str
    identity_verified: bool
    trust_sufficient: bool
    authorized: bool
    rejection_reason: Optional[str] = None


class ActiveSessionRegistry:
    """Tracks active sessions and guarantees instant dynamic revocation across active connections."""

    def __init__(self):
        self._active_sessions: Dict[str, Dict[str, Any]] = {}  # token -> {node_id, created_at}
        self._revoked_nodes: Set[str] = set()

    def register_session(self, token: str, node_id: str) -> None:
        if node_id in self._revoked_nodes:
            raise PermissionError(f"Cannot register session: Node {node_id} is in revoked state.")
        self._active_sessions[token] = {
            "node_id": node_id,
            "created_at": time.time(),
        }

    def validate_session(self, token: str) -> Tuple[bool, Optional[str]]:
        sess = self._active_sessions.get(token)
        if not sess:
            return False, "SESSION_NOT_FOUND"
        node_id = sess["node_id"]
        if node_id in self._revoked_nodes:
            # Active purge
            del self._active_sessions[token]
            return False, f"NODE_REVOKED ({node_id})"
        return True, None

    def invalidate_node_sessions(self, node_id: str) -> int:
        """Immediately terminates all active sessions for a revoked or suspended node."""
        self._revoked_nodes.add(node_id)
        tokens_to_purge = [
            token for token, data in self._active_sessions.items()
            if data["node_id"] == node_id
        ]
        for token in tokens_to_purge:
            del self._active_sessions[token]
        return len(tokens_to_purge)

    def restore_node(self, node_id: str) -> None:
        self._revoked_nodes.discard(node_id)


# Operations requiring Tier-1 Hardware Root of Trust (TPM 2.0 / StrongBox)
TIER1_HARDWARE_OPERATIONS = frozenset({
    "engine:orchestrate",
    "contract:settle",
    "keys:sign_release",
    "ledger:commit",
    "financial:allocate",
})

# Operations allowed for Tier-2 Auxiliary Infrastructure
TIER2_INFRASTRUCTURE_OPERATIONS = frozenset({
    "kafka:broker",
    "stream:ingest",
    "telemetry:forward",
    "batch:read",
})

# Operations allowed for Tier-3 Isolated Sandboxes
TIER3_SANDBOX_OPERATIONS = frozenset({
    "sandbox:compute",
    "ghost-sink:absorb",
})


class TripartiteEnforcer:
    """
    Evaluates requested operations against independent Identity, Trust, and Authorization axes.
    """

    def __init__(
        self,
        session_registry: Optional[ActiveSessionRegistry] = None,
        attestation_verifier: Optional[Any] = None,
    ):
        self.session_registry = session_registry or ActiveSessionRegistry()
        self.attestation_verifier = attestation_verifier

    def evaluate_request(
        self,
        identity: DeviceIdentity,
        trust: HardwareTrustProfile,
        auth: OperationalAuthorization,
        requested_op: str,
        session_token: Optional[str] = None,
    ) -> TripartiteEvaluationResult:
        # 1. Active Session Check (if session-authenticated)
        if session_token is not None:
            valid_sess, sess_reason = self.session_registry.validate_session(session_token)
            if not valid_sess:
                return TripartiteEvaluationResult(
                    allowed=False,
                    decision_code="SESSION_INVALID_OR_PURGED",
                    identity_verified=identity.key_enrolled,
                    trust_sufficient=trust.attestation_verified,
                    authorized=False,
                    rejection_reason=sess_reason,
                )

        # 2. Identity Verification Axis
        if not identity.key_enrolled:
            return TripartiteEvaluationResult(
                allowed=False,
                decision_code="UNENROLLED_DEVICE_IDENTITY",
                identity_verified=False,
                trust_sufficient=False,
                authorized=False,
                rejection_reason=f"Device '{identity.node_id}' has no verified enrolled key.",
            )

        # 3. Authorization Status Axis (Fail-Closed)
        if auth.status != AuthStatus.AUTHORIZED:
            # Dynamically purge any existing sessions on the fly
            self.session_registry.invalidate_node_sessions(identity.node_id)
            return TripartiteEvaluationResult(
                allowed=False,
                decision_code=f"AUTHORIZATION_{auth.status.value}",
                identity_verified=True,
                trust_sufficient=trust.attestation_verified,
                authorized=False,
                rejection_reason=f"Device '{identity.node_id}' status is {auth.status.value}.",
            )

        # 4. Capability Authorization Axis
        if requested_op not in auth.permitted_operations:
            return TripartiteEvaluationResult(
                allowed=False,
                decision_code="OPERATION_NOT_AUTHORIZED",
                identity_verified=True,
                trust_sufficient=trust.attestation_verified,
                authorized=False,
                rejection_reason=f"Operation '{requested_op}' is not in permitted operations for {identity.node_id}.",
            )

        # 5. Independent Trust Axis (Hardware Boundary Enforcement)
        # Even if marked AUTHORIZED in database, the operation requires matching hardware trust
        if requested_op in TIER1_HARDWARE_OPERATIONS:
            # If an attestation verifier is attached, ensure it is online and available (Fail-Closed)
            if self.attestation_verifier is not None:
                is_online = getattr(self.attestation_verifier, "is_online", True)
                if not is_online:
                    return TripartiteEvaluationResult(
                        allowed=False,
                        decision_code="VERIFIER_OUTAGE_FAIL_CLOSED",
                        identity_verified=True,
                        trust_sufficient=False,
                        authorized=True,
                        rejection_reason="Hardware attestation verifier is offline/unavailable; Tier-1 operations fail closed.",
                    )

            if trust.trust_level not in (TrustLevel.HARDWARE_PLUTON_TPM2, TrustLevel.HARDWARE_STRONGBOX):
                return TripartiteEvaluationResult(
                    allowed=False,
                    decision_code="INSUFFICIENT_HARDWARE_TRUST",
                    identity_verified=True,
                    trust_sufficient=False,
                    authorized=True,
                    rejection_reason=f"Operation '{requested_op}' requires Tier-1 hardware attestation; node trust is {trust.trust_level.value}.",
                )
            if not trust.attestation_verified or not trust.nonce_freshness_verified:
                return TripartiteEvaluationResult(
                    allowed=False,
                    decision_code="ATTESTATION_UNVERIFIED_OR_STALE",
                    identity_verified=True,
                    trust_sufficient=False,
                    authorized=True,
                    rejection_reason="Hardware attestation evidence is unverified or challenge nonce is stale.",
                )

        # Tier-3 isolated sandbox operations can be run by LEGACY_SOFTWARE_TRUST
        if trust.trust_level == TrustLevel.LEGACY_SOFTWARE_TRUST and requested_op not in TIER3_SANDBOX_OPERATIONS:
            return TripartiteEvaluationResult(
                allowed=False,
                decision_code="LEGACY_NODE_RESTRICTION",
                identity_verified=True,
                trust_sufficient=False,
                authorized=True,
                rejection_reason=f"Node under LEGACY_SOFTWARE_TRUST is strictly confined to sandbox compute; denied '{requested_op}'.",
            )

        return TripartiteEvaluationResult(
            allowed=True,
            decision_code="TRIPARTITE_QUORUM_ADMITTED",
            identity_verified=True,
            trust_sufficient=True,
            authorized=True,
            rejection_reason=None,
        )
