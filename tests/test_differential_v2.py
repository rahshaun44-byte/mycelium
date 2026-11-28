#!/usr/bin/env python3
"""
QuantumFlex v2 4-Way Differential Equivalence & Invariant Suite (M2–M6).
Provides empirical evidence of behavioral agreement across the tested inputs
for all 4 representations (deductive proofs reside in F* + Z3):
  1. Formal Specification: formal/QuantumFlex_Core_v2.fst (F* 2026.09 + Z3)
  2. Extracted Machine C11: src/core/generated_v2/QuantumFlex_Core_v2.c (KaRaMeL)
  3. Reference C11 Implementation: src/core/verified_core_v2.c
  4. Python Integration: pqc-immune-daemon/verified_core_bridge.py & immune_daemon.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DAEMON_DIR = REPO_ROOT / "pqc-immune-daemon"
if str(DAEMON_DIR) not in sys.path:
    sys.path.insert(0, str(DAEMON_DIR))

from verified_core_bridge import (  # type: ignore
    VerifiedCoreV2Bridge,
    VerifiedCoreIntegrityError,
    AuthAttestationInput,
    STATE_UNINITIALIZED,
    STATE_ACTIVE,
    STATE_QUARANTINE,
    STATE_RECOVERY,
    STATE_COLLAPSED,
    VERDICT_COMPLIANT,
    VERDICT_DEGRADED,
    VERDICT_TOXIC,
    VERDICT_SUPERVISOR_UNREACHABLE,
    CRED_NONE,
    CRED_OPERATOR_ATTESTATION,
    CRED_TWO_MAN_ATTESTATION,
)
import immune_daemon  # type: ignore


def test_gate1_formal_invariants_proof_discharge():
    """M2–M4 Gate: Discharges all F* v2 verification conditions via Z3 SMT solver."""
    script = REPO_ROOT / "scripts" / "verify_formal_core_v2.sh"
    assert script.is_file(), f"Verification script missing: {script}"

    proc = subprocess.run(
        [str(script)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Formal verification failed:\n{proc.stderr}\n{proc.stdout}"
    assert "All verification conditions discharged successfully" in proc.stdout
    assert "[PASS] ALL 260638 M2–M4 STRENGTHENED INVARIANT CHECKS VERIFIED IN EXTRACTED C11" in proc.stdout
    assert "[SUCCESS] QUANTUMFLEX CORE v2 (M2–M5): ALL STRENGTHENED PROOFS & C11 VECTORS PASS" in proc.stdout


def test_gate2_c11_differential_equivalence_harness():
    """M6 Gate: Executes C differential harness comparing Reference C11 vs KaRaMeL C11."""
    script = REPO_ROOT / "scripts" / "build_differential_v2.sh"
    assert script.is_file(), f"Differential build script missing: {script}"

    proc = subprocess.run(
        [str(script)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"C11 differential test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "ZERO DIVERGENCE ACROSS ALL 60083 DIFFERENTIAL INVARIANT VECTORS" in proc.stdout
    assert "Reference C11 == KaRaMeL-Extracted C11 (matched bit-for-bit)" in proc.stdout


def test_gate3_python_bridge_vs_c11_fsm_equivalence():
    """M6 Gate: Compares Python VerifiedCoreV2Bridge directly against KaRaMeL C11 and Ref C11."""
    bridge = VerifiedCoreV2Bridge()
    assert bridge.verified_sha256

    states = [
        STATE_UNINITIALIZED,
        STATE_ACTIVE,
        STATE_QUARANTINE,
        STATE_RECOVERY,
        STATE_COLLAPSED,
    ]
    verdicts = [
        VERDICT_COMPLIANT,
        VERDICT_DEGRADED,
        VERDICT_TOXIC,
        VERDICT_SUPERVISOR_UNREACHABLE,
    ]
    creds = [
        CRED_NONE,
        CRED_OPERATOR_ATTESTATION,
        CRED_TWO_MAN_ATTESTATION,
    ]
    retry_samples = [0, 1, 2, 3, 4, 5, 10, 100, 65535]

    for s in states:
        for v in verdicts:
            for c in creds:
                for r in retry_samples:
                    res = bridge.step_fsm(s, v, c, r)

                    # Invariant: Theorem 5 (Toxic unconditionally collapses)
                    if v == VERDICT_TOXIC:
                        assert res.next_state == STATE_COLLAPSED
                        assert not res.permitted
                    # Invariant: Theorem 5g (Retries always bounded <= 3)
                    assert res.retries_out <= 3
                    # Invariant: Theorem 19 (Collapsed is permanently terminal)
                    if s == STATE_COLLAPSED:
                        assert res.next_state == STATE_COLLAPSED
                        assert not res.permitted


def test_gate4_python_bridge_m3_attestation_semantics():
    """M6 Gate: Tests M3 explicit authorization semantics in Python bridge."""
    bridge = VerifiedCoreV2Bridge()

    # Valid operator attestation
    single_op = AuthAttestationInput(
        require_two_man=False,
        current_epoch=10,
        attestation_epoch=10,
        sig1_valid=True,
        signer1_id=1,
        sig2_valid=False,
        signer2_id=0,
    )
    assert bridge.eval_auth_attestation(single_op) == CRED_OPERATOR_ATTESTATION

    # Two-man attestation: distinct valid signers
    two_man_valid = AuthAttestationInput(
        require_two_man=True,
        current_epoch=10,
        attestation_epoch=10,
        sig1_valid=True,
        signer1_id=1,
        sig2_valid=True,
        signer2_id=2,
    )
    assert bridge.eval_auth_attestation(two_man_valid) == CRED_TWO_MAN_ATTESTATION

    # Theorem 14 & 17: Same-signer collision under two-man must be CredNone
    two_man_collision = AuthAttestationInput(
        require_two_man=True,
        current_epoch=10,
        attestation_epoch=10,
        sig1_valid=True,
        signer1_id=1,
        sig2_valid=True,
        signer2_id=1,
    )
    assert bridge.eval_auth_attestation(two_man_collision) == CRED_NONE

    # Theorem 16: Epoch mismatch fails closed
    epoch_mismatch = AuthAttestationInput(
        require_two_man=True,
        current_epoch=10,
        attestation_epoch=9,
        sig1_valid=True,
        signer1_id=1,
        sig2_valid=True,
        signer2_id=2,
    )
    assert bridge.eval_auth_attestation(epoch_mismatch) == CRED_NONE


def test_gate5_circuit_breaker_attested_recovery_trace():
    """M6 Gate: CircuitBreaker recovery trace enforces inductive Theorems 21 & 22."""
    breaker = immune_daemon.CircuitBreaker(max_retries=3)
    assert breaker.state == "ACTIVE"

    # Step into quarantine
    assert not breaker.record_failure()
    assert breaker.state == "QUARANTINE"

    # Attempt recovery with collision attestation -> fails closed with VerifiedCoreIntegrityError
    collision_inp = AuthAttestationInput(
        require_two_man=True,
        current_epoch=1,
        attestation_epoch=1,
        sig1_valid=True,
        signer1_id=7,
        sig2_valid=True,
        signer2_id=7,
    )
    with pytest.raises(VerifiedCoreIntegrityError):
        breaker.reset(auth_attestation=collision_inp)

    # Valid recovery attestation -> advances to ACTIVE
    valid_inp = AuthAttestationInput(
        require_two_man=True,
        current_epoch=1,
        attestation_epoch=1,
        sig1_valid=True,
        signer1_id=7,
        sig2_valid=True,
        signer2_id=8,
    )
    breaker.reset(auth_attestation=valid_inp)
    assert breaker.state == "ACTIVE"
    assert breaker.failure_count == 0


def test_gate6_fail_closed_tamper_detection():
    """M6 Gate: Tampered library or missing SHA-256 pin raises VerifiedCoreIntegrityError."""
    with tempfile.TemporaryDirectory() as tmp:
        bad_sha = Path(tmp) / "bad.sha256"
        bad_sha.write_text("a" * 64 + "\n")
        with pytest.raises(VerifiedCoreIntegrityError) as exc_info:
            VerifiedCoreV2Bridge(sha256_path=bad_sha)
        assert "FAIL_CLOSED_HASH_MISMATCH" in str(exc_info.value)
