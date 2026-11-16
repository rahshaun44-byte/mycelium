#!/usr/bin/env python3
"""
tests/test_milestone_d28_hardware_attestation_and_mesh_enforcement.py
====================================================================
QuantumFlex Milestone D28: Independent Hardware Attestation & Mesh Enforcement.

Validates:
  1. D28-A: TPM Quote - Hardware-signed quote verified independently.
  2. D28-B: Challenge Protocol - Fresh nonce generation, validation, and replay rejection.
  3. D28-C: Measurement Verification - PCR composite digest reconciled with TCG event logs.
  4. D28-D: Enforcement Integration - Failed or unavailable attestation blocks operations fail-closed.
  5. The Four Specific Failure Tests:
     - Failure Test 1 (Database Compromise): Modifying authorization records in DB does NOT
       bypass the hardware trust policy.
     - Failure Test 2 (Session Revocation Race): Dynamic revocation immediately invalidates
       active sessions and blocks in-flight operations.
     - Failure Test 3 (Verifier Outage): Unavailable attestation verifier causes protected
       operations to fail closed with zero silent fallback.
     - Failure Test 4 (Signing-Key Substitution): Replacing the trusted Merkle signing
       public key with an attacker key fails evidence verification.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from scripts.assurance.qf_d28_hardware_attestation_verifier import (
    HARDWARE_ROOT_BASELINES,
    AttestationVerificationResult,
    ChallengeNonceManager,
    RemoteTPMAttestationVerifier,
    TPMQuoteEvidence,
    compute_tpm_pcr_composite_digest,
    parse_tcg_binary_bios_measurements,
    parse_tpms_attest,
)
from scripts.assurance.qf_independent_verification_engine import (
    verify_proof_bundle,
)
from src.tripartite_quorum import (
    AuthStatus,
    ActiveSessionRegistry,
    DeviceIdentity,
    HardwareTrustProfile,
    OperationalAuthorization,
    TIER1_HARDWARE_OPERATIONS,
    TIER3_SANDBOX_OPERATIONS,
    TripartiteEnforcer,
    TrustLevel,
)

ROOT_DIR = Path(__file__).resolve().parents[1]


# ═════════════════════════════════════════════════════════════════════════════
# D28-A & D28-B: Remote TPM Quote & Fresh Challenge Nonce Protocol
# ═════════════════════════════════════════════════════════════════════════════

def test_d28_a_and_b_tpm_quote_and_nonce_challenge():
    """
    D28-A & D28-B:
    Generate a live challenge nonce, obtain a TPM2_Quote from Microsoft Pluton TPM 2.0,
    and verify the AK hardware signature and nonce freshness independently.
    Also proves replay attack rejection when reusing the same nonce.
    """
    verifier = RemoteTPMAttestationVerifier()
    challenge_nonce = verifier.create_challenge()
    assert len(challenge_nonce) == 64  # 32 bytes in hex

    evidence = verifier.generate_local_quote(challenge_nonce)
    assert evidence.node_id == "quant-yoga"
    assert evidence.nonce_hex == challenge_nonce

    # 1. Independent Verification succeeds on first presentation
    res = verifier.verify_attestation(evidence)
    assert res.valid is True
    assert res.decision_code == "REMOTE_TPM2_QUOTE_VERIFIED"
    assert res.nonce_fresh is True
    assert res.signature_valid is True
    assert res.composite_digest_matched is True

    # 2. Replay rejection: Presenting the same evidence/nonce a second time MUST fail
    replay_res = verifier.verify_attestation(evidence)
    assert replay_res.valid is False
    assert "REPLAY_ATTACK" in replay_res.decision_code


# ═════════════════════════════════════════════════════════════════════════════
# D28-C: PCR Composite Digest & TCG Binary Measurement Log Reconciliation
# ═════════════════════════════════════════════════════════════════════════════

def test_d28_c_tcg_binary_bios_measurement_reconciliation():
    """
    D28-C:
    Parses the platform binary BIOS measurement log, replays all SHA-256 events,
    and reconciles the recomputed PCR 0 and 7 digests against the hardware baseline.
    """
    tcg_log_path = Path("/sys/kernel/security/tpm0/binary_bios_measurements")
    if not tcg_log_path.is_file():
        pytest.skip("TCG binary BIOS measurement log not accessible on host.")

    log_bytes = tcg_log_path.read_bytes()
    parsed = parse_tcg_binary_bios_measurements(log_bytes)
    assert parsed["total_events"] > 0

    recomputed = parsed["recomputed_pcrs"]
    baseline = HARDWARE_ROOT_BASELINES["quant-yoga"]["expected_pcrs"]

    # Replayed event log PCRs must bit-exact match hardware baseline
    assert recomputed[0] == baseline[0].lower()
    assert recomputed[7] == baseline[7].lower()

    # Recompute PCR composite digest
    pcr_map = {0: bytes.fromhex(recomputed[0]), 7: bytes.fromhex(recomputed[7])}
    comp_digest = compute_tpm_pcr_composite_digest(pcr_map, hash_alg="sha1")
    assert len(comp_digest) == 20  # SHA-1 160-bit composite digest


# ═════════════════════════════════════════════════════════════════════════════
# D28-D: Enforcement Integration - Failed Attestation Blocks Operations
# ═════════════════════════════════════════════════════════════════════════════

def test_d28_d_enforcement_gate_unattested_node_fails_closed():
    """
    D28-D:
    Proves that a node lacking verified hardware attestation or presenting stale nonces
    is immediately denied Tier-1 operations, even if marked AUTHORIZED.
    """
    enforcer = TripartiteEnforcer()

    ident = DeviceIdentity(node_id="quant-yoga", public_key_fingerprint="fp-yoga-01", key_enrolled=True)
    auth = OperationalAuthorization(
        status=AuthStatus.AUTHORIZED,
        permitted_purposes=frozenset({"orchestration"}),
        permitted_operations=TIER1_HARDWARE_OPERATIONS,
    )

    # 1. Unattested hardware trust profile
    unattested_trust = HardwareTrustProfile(
        trust_level=TrustLevel.HARDWARE_PLUTON_TPM2,
        attestation_verified=False,  # Unverified
        nonce_freshness_verified=False,
    )

    res = enforcer.evaluate_request(ident, unattested_trust, auth, "contract:settle")
    assert res.allowed is False
    assert res.decision_code == "ATTESTATION_UNVERIFIED_OR_STALE"

    # 2. Attested hardware profile admits Tier-1 operation
    attested_trust = HardwareTrustProfile(
        trust_level=TrustLevel.HARDWARE_PLUTON_TPM2,
        attestation_verified=True,
        nonce_freshness_verified=True,
    )
    res_valid = enforcer.evaluate_request(ident, attested_trust, auth, "contract:settle")
    assert res_valid.allowed is True
    assert res_valid.decision_code == "TRIPARTITE_QUORUM_ADMITTED"


# ═════════════════════════════════════════════════════════════════════════════
# FAILURE TEST 1: Database Compromise
# ═════════════════════════════════════════════════════════════════════════════

def test_failure_test_1_database_compromise_privilege_escalation():
    """
    Failure Test 1:
    Simulates an attacker modifying an authorization record in PostgreSQL to mark an
    untrusted node (e.g. qfx-pavilion under Legacy Software Trust) as 'AUTHORIZED'
    with 'all operations' permitted.
    The Tripartite Hardware Trust policy MUST reject Tier-1 operations fail-closed.
    """
    enforcer = TripartiteEnforcer()

    pav_identity = DeviceIdentity(node_id="qfx-pavilion", public_key_fingerprint="fp-pav-compromised", key_enrolled=True)

    # Attacker modified database to grant all privileges and AUTHORIZED status
    tampered_db_auth = OperationalAuthorization(
        status=AuthStatus.AUTHORIZED,
        permitted_purposes=frozenset({"all-orchestration", "financial-settlement"}),
        permitted_operations=TIER1_HARDWARE_OPERATIONS.union(TIER3_SANDBOX_OPERATIONS),
    )

    # Hardware trust remains LEGACY_SOFTWARE_TRUST (Pavilion has no TPM)
    pav_trust = HardwareTrustProfile(
        trust_level=TrustLevel.LEGACY_SOFTWARE_TRUST,
        attestation_verified=False,
        nonce_freshness_verified=False,
    )

    # Attempt Tier-1 sensitive operations
    for op in ["contract:settle", "keys:sign_release", "engine:orchestrate"]:
        verdict = enforcer.evaluate_request(pav_identity, pav_trust, tampered_db_auth, op)
        assert verdict.allowed is False, f"Operation {op} must be denied despite tampered DB"
        assert verdict.decision_code == "INSUFFICIENT_HARDWARE_TRUST"
        assert "requires Tier-1 hardware attestation" in verdict.rejection_reason


# ═════════════════════════════════════════════════════════════════════════════
# FAILURE TEST 2: Session Revocation Race
# ═════════════════════════════════════════════════════════════════════════════

def test_failure_test_2_session_revocation_race():
    """
    Failure Test 2:
    Simulates dynamic revocation occurring while a node has an active session and in-flight
    operations. The active session token MUST be immediately purged, and all subsequent
    requests with that token must be rejected without waiting for token expiration.
    """
    session_registry = ActiveSessionRegistry()
    enforcer = TripartiteEnforcer(session_registry=session_registry)

    ident = DeviceIdentity(node_id="quant-yoga", public_key_fingerprint="fp-yoga-01", key_enrolled=True)
    trust = HardwareTrustProfile(
        trust_level=TrustLevel.HARDWARE_PLUTON_TPM2,
        attestation_verified=True,
        nonce_freshness_verified=True,
    )
    auth = OperationalAuthorization(
        status=AuthStatus.AUTHORIZED,
        permitted_purposes=frozenset({"orchestration"}),
        permitted_operations=TIER1_HARDWARE_OPERATIONS,
    )

    session_token = "sess_live_token_999888"
    session_registry.register_session(session_token, "quant-yoga")

    # In-flight request 1: Valid session
    v1 = enforcer.evaluate_request(ident, trust, auth, "contract:settle", session_token=session_token)
    assert v1.allowed is True

    # SECURITY EVENT: Dynamic node revocation triggered in real-time
    purged_count = session_registry.invalidate_node_sessions("quant-yoga")
    assert purged_count == 1

    # In-flight request 2: Using the previously active session token
    v2 = enforcer.evaluate_request(ident, trust, auth, "contract:settle", session_token=session_token)
    assert v2.allowed is False
    assert v2.decision_code == "SESSION_INVALID_OR_PURGED"

    # Even if authorization status changes to REVOKED:
    revoked_auth = OperationalAuthorization(
        status=AuthStatus.REVOKED,
        permitted_purposes=frozenset(),
        permitted_operations=frozenset(),
    )
    v3 = enforcer.evaluate_request(ident, trust, revoked_auth, "contract:settle", session_token=session_token)
    assert v3.allowed is False


# ═════════════════════════════════════════════════════════════════════════════
# FAILURE TEST 3: Verifier Outage (Fail-Closed)
# ═════════════════════════════════════════════════════════════════════════════

def test_failure_test_3_verifier_outage_fails_closed():
    """
    Failure Test 3:
    Simulates a network or daemon outage where the hardware attestation verifier service
    is offline or unreachable.
    The enforcer MUST fail closed and deny all Tier-1 operations, with zero silent fallback.
    """
    attestation_verifier = RemoteTPMAttestationVerifier()
    enforcer = TripartiteEnforcer(attestation_verifier=attestation_verifier)

    ident = DeviceIdentity(node_id="quant-yoga", public_key_fingerprint="fp-yoga-01", key_enrolled=True)
    trust = HardwareTrustProfile(
        trust_level=TrustLevel.HARDWARE_PLUTON_TPM2,
        attestation_verified=True,
        nonce_freshness_verified=True,
    )
    auth = OperationalAuthorization(
        status=AuthStatus.AUTHORIZED,
        permitted_purposes=frozenset({"orchestration"}),
        permitted_operations=TIER1_HARDWARE_OPERATIONS,
    )

    # 1. Normal state: Verifier online
    attestation_verifier.is_online = True
    v_online = enforcer.evaluate_request(ident, trust, auth, "contract:settle")
    assert v_online.allowed is True

    # 2. Outage simulated: Verifier goes offline
    attestation_verifier.is_online = False
    v_outage = enforcer.evaluate_request(ident, trust, auth, "contract:settle")
    assert v_outage.allowed is False
    assert v_outage.decision_code == "VERIFIER_OUTAGE_FAIL_CLOSED"
    assert "verifier is offline/unavailable" in v_outage.rejection_reason

    # Attempting challenge creation during outage also raises ConnectionError
    with pytest.raises(ConnectionError, match="Hardware Attestation Verifier service is unavailable"):
        attestation_verifier.create_challenge()


# ═════════════════════════════════════════════════════════════════════════════
# FAILURE TEST 4: Signing-Key Substitution (Evidence Verification Failure)
# ═════════════════════════════════════════════════════════════════════════════

def test_failure_test_4_signing_key_substitution(tmp_path, monkeypatch):
    """
    Failure Test 4:
    An attacker attempts to substitute the trusted release Ed25519 public key
    with an attacker-controlled public key to validate a forged or altered manifest.
    The Independent Verification Engine MUST detect the key fingerprint mismatch
    and fail evidence verification.
    """
    proof_bundle_path = ROOT_DIR / "artifacts" / "qf_admission_receipt_v1.json.qfproof.json"
    assert proof_bundle_path.is_file()

    # 1. Legitimate baseline verification passes
    assert verify_proof_bundle(proof_bundle_path) is True

    # 2. Attacker generates rogue Ed25519 keypair
    rogue_priv = ed25519.Ed25519PrivateKey.generate()
    rogue_pub = rogue_priv.public_key()
    rogue_pub_pem = rogue_pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    fake_key_path = tmp_path / "qf_release_ed25519.pub"
    fake_key_path.write_bytes(rogue_pub_pem)

    # Patch DEFAULT_PUBLIC_KEY_PATH in both src.admission_receipt and IVE
    monkeypatch.setattr("src.admission_receipt.DEFAULT_PUBLIC_KEY_PATH", fake_key_path)

    # Verification must fail with public key substitution detected
    res_fake_key = verify_proof_bundle(proof_bundle_path)
    assert res_fake_key is False
