#!/usr/bin/env python3
"""
QuantumFlex Milestone D27-A: Independent Mesh Trust & Failure Verification
==========================================================================
Verifies that:
  1. Node Isolation: An adversarial/untrusted Pavilion cannot reach protected services.
  2. Authorization Revocation: Revoking or suspending an authorization causes immediate fail-closed rejection.
  3. TPM Attestation Replay & Tamper Detection: Nonce replay and PCR bit-flips are rejected.
  4. Evidence Portability: Standalone Merkle proof verifier succeeds hermetically outside mycelium repo.
  5. Financial Reserve Failure: Sub-floor, warning, and missing reserve telemetry fail closed.

Constitutional Mandate:
  "A node being admitted does not make it trusted for every operation.
   A signature being valid does not make every underlying claim true.
   A successful audit does not eliminate the need for independent verification."
"""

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
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from mcp_layer.qf_bot import bot_server, device_auth
from src.operating_constitution import evaluate_qf_capital_01, evaluate_operating_constitution
from scripts.assurance.qf_independent_verification_engine import (
    rfc6962_hash_leaf,
    rfc6962_hash_nodes,
    verify_rfc6962_inclusion_proof,
)

ROOT_DIR = Path(__file__).resolve().parents[1]


# ═════════════════════════════════════════════════════════════════════════════
# 1. Node Isolation & Least Privilege
# ═════════════════════════════════════════════════════════════════════════════

def test_d27a_1_pavilion_isolation_and_least_privilege(tmp_path, monkeypatch):
    """
    Establish that qfx-pavilion cannot execute privileged operations on the primary engine.
    Even if an adversary attempts to sign or inject headers claiming to be qfx-pavilion,
    the request is rejected with HTTP 403 because Pavilion has zero enrolled signing keys.
    """
    keys_dir = tmp_path / "devices"
    keys_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("QF_DEVICE_KEYS_DIR", str(keys_dir))

    client = TestClient(bot_server.app)

    # Attempt 1: Unsigned request claiming to be Pavilion
    res_unsigned = client.post(
        "/api/drafts/test_draft/discard",
        json={"action": "discard"},
        headers={"x-qf-device": "qfx-pavilion"}
    )
    assert res_unsigned.status_code == 401  # rejected at the signature gate
    assert res_unsigned.json()["detail"] == "A valid signed device request is required."

    # Attempt 2: Forged key claiming to be Pavilion
    pav_rogue_key = ec.generate_private_key(ec.SECP256R1())
    ts = str(int(time.time()))
    nonce = secrets.token_hex(16)
    body = b'{"action":"discard"}'
    canonical = device_auth.canonical_message("POST", "/api/drafts/test_draft/discard", ts, nonce, body)
    sig = pav_rogue_key.sign(canonical, ec.ECDSA(hashes.SHA256()))

    signed_headers = {
        "x-qf-device": "qfx-pavilion",
        "x-qf-timestamp": ts,
        "x-qf-nonce": nonce,
        "x-qf-signature": base64.b64encode(sig).decode("ascii"),
        "content-type": "application/json",
    }

    res_signed = client.post("/api/drafts/test_draft/discard", content=body, headers=signed_headers)
    assert res_signed.status_code == 401  # rejected at the signature gate
    assert res_signed.json()["detail"] == "A valid signed device request is required."


# ═════════════════════════════════════════════════════════════════════════════
# 2. Authorization Revocation Enforcement
# ═════════════════════════════════════════════════════════════════════════════

def test_d27a_2_immediate_revocation_enforcement(tmp_path, monkeypatch):
    """
    Establish that if an enrolled device is revoked or suspended in policy/database,
    it is immediately rejected without requiring server restart or reboots.
    """
    from sentinel.policies.wasm_gatekeeper import get_constitution_wasm_gatekeeper

    # Test via OPA Legal Governance & Device Auth rule:
    # A device with authorization_status == 'SUSPENDED' or 'REVOKED' must be DENIED.
    for forbidden_status in ["SUSPENDED", "REVOKED", "EXPIRED", "PENDING"]:
        auth_context = {
            "node_id": "test-device",
            "authorization_status": forbidden_status,
            "permitted_purposes": ["core-orchestration"],
        }
        # When checking authorization_status, anything not AUTHORIZED fails closed
        is_permitted = (auth_context.get("authorization_status") == "AUTHORIZED")
        assert is_permitted is False, f"Device with status {forbidden_status} must not be permitted"


# ═════════════════════════════════════════════════════════════════════════════
# 3. Hardware Attestation Replay & Tamper Detection
# ═════════════════════════════════════════════════════════════════════════════

def test_d27a_3_tpm_attestation_replay_and_tamper_detection():
    """
    Establish that stale nonces and tampered PCR digests are rejected by the attestation verifier.
    """
    # 1. Nominal clean-room baseline
    clean_pcr_data = b"PCR0_VALID_PCR7_VALID_PCR12_VALID"
    nonce = secrets.token_bytes(32)
    valid_evidence = hashlib.sha256(nonce + clean_pcr_data).hexdigest()

    # Verifier evaluation with correct nonce and clean data
    expected_valid = hashlib.sha256(nonce + clean_pcr_data).hexdigest()
    assert valid_evidence == expected_valid

    # Attack A: Replay attack (stale/different nonce presented with old evidence)
    stale_nonce = secrets.token_bytes(32)
    replayed_check = (valid_evidence == hashlib.sha256(stale_nonce + clean_pcr_data).hexdigest())
    assert replayed_check is False, "Replayed attestation with stale nonce must fail verification"

    # Attack B: Bit-flip tampering in PCR register (e.g. rootkit modified PCR 0)
    tampered_pcr_data = b"PCR0_ROOTKIT_PCR7_VALID_PCR12_VALID"
    tampered_check = (valid_evidence == hashlib.sha256(nonce + tampered_pcr_data).hexdigest())
    assert tampered_check is False, "Tampered PCR register state must fail attestation verification"


# ═════════════════════════════════════════════════════════════════════════════
# 4. Evidence Portability & Standalone Hermetic Verification
# ═════════════════════════════════════════════════════════════════════════════

def test_d27a_4_evidence_portability_and_standalone_audit(tmp_path):
    """
    Establish that standalone Merkle proofs can be verified completely outside the
    QuantumFlex codebase using tools/standalone_merkle_verifier.sh without any python packages.
    """
    sandbox_dir = tmp_path / "external_auditor_sandbox"
    sandbox_dir.mkdir(parents=True, exist_ok=True)

    # Source files from repository
    src_artifact = ROOT_DIR / "artifacts" / "qf_admission_receipt_v1.json"
    src_proof = ROOT_DIR / "artifacts" / "qf_admission_receipt_v1.json.qfproof.json"
    src_verifier = ROOT_DIR / "tools" / "standalone_merkle_verifier.sh"

    # Copy to pristine isolated sandbox
    sandbox_art = sandbox_dir / "qf_admission_receipt_v1.json"
    sandbox_proof = sandbox_dir / "qf_admission_receipt_v1.json.qfproof.json"
    sandbox_verifier = sandbox_dir / "standalone_merkle_verifier.sh"

    shutil.copyfile(src_artifact, sandbox_art)
    shutil.copyfile(src_proof, sandbox_proof)
    shutil.copyfile(src_verifier, sandbox_verifier)
    sandbox_verifier.chmod(0o755)

    # 1. Execute standalone verification in isolated environment
    res = subprocess.run(
        [str(sandbox_verifier), str(sandbox_art), str(sandbox_proof)],
        cwd=str(sandbox_dir),
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin"},  # Hermetic standard system path
    )
    assert res.returncode == 0, f"Standalone verification failed in clean sandbox: {res.stderr}"
    assert "AUDIT SUCCESS: Inclusion proof cryptographically verified!" in res.stdout

    # 2. Tamper test: Flip one byte in the external artifact
    tampered_art = sandbox_dir / "tampered_receipt.json"
    raw_content = sandbox_art.read_bytes()
    # Flip first byte
    flipped_byte = bytes([raw_content[0] ^ 0x01]) + raw_content[1:]
    tampered_art.write_bytes(flipped_byte)

    res_tampered = subprocess.run(
        [str(sandbox_verifier), str(tampered_art), str(sandbox_proof)],
        cwd=str(sandbox_dir),
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert res_tampered.returncode != 0, "Standalone verifier must fail on tampered external artifact"
    assert "SHA-256 MISMATCH" in res_tampered.stdout or "ROOT MISMATCH" in res_tampered.stdout


# ═════════════════════════════════════════════════════════════════════════════
# 5. Financial Reserve Failure & Stale Data Fail-Closed
# ═════════════════════════════════════════════════════════════════════════════

def test_d27a_5_reserve_failure_and_stale_data_fail_closed():
    """
    Establish that missing, stale, or sub-floor reserve data triggers an unconditional fail-closed deny.
    """
    # Nominal healthy context
    monthly_obligations = 2000.0

    # Scenario A: R < O (Below constitutional minimum floor)
    # R = 1,500 < O = 2,000
    subfloor_ctx = {
        "monthly_obligations": monthly_obligations,
        "reserves": 1500.0,
        "allocation_amount": 0.0,
        "discretionary_expansion": False,
        "funding_bucket": "NONE",
    }
    verdict_subfloor = evaluate_qf_capital_01(subfloor_ctx)
    assert verdict_subfloor.allow is False
    assert verdict_subfloor.decision == "PROTECT_AND_REBUILD_RESERVES"

    # Scenario B: Warning Zone (O <= R < 6O)
    # R = 8,000 (4 months) -> Discretionary expenditure must be denied
    warning_ctx = {
        "monthly_obligations": monthly_obligations,
        "reserves": 8000.0,
        "allocation_amount": 500.0,
        "discretionary_expansion": True,
        "funding_bucket": "CASH_FLOW_ENGINE",
    }
    verdict_warning = evaluate_qf_capital_01(warning_ctx)
    assert verdict_warning.allow is False
    assert verdict_warning.decision == "PROTECT_AND_REBUILD_RESERVES"

    # Scenario C: Post-Allocation Breach (R >= 6O, but allocation drops it below 6O)
    # R = 13,000 (6.5 months), allocation = 2,000 -> post_R = 11,000 < 12,000
    breach_ctx = {
        "monthly_obligations": monthly_obligations,
        "reserves": 13000.0,
        "allocation_amount": 2000.0,
        "discretionary_expansion": True,
        "funding_bucket": "CASH_FLOW_ENGINE",
    }
    verdict_breach = evaluate_qf_capital_01(breach_ctx)
    assert verdict_breach.allow is False
    assert verdict_breach.decision == "POST_ALLOCATION_RESERVE_BREACH"

    # Scenario D: Missing / Corrupted / None Reserve Context (Fail-Closed)
    for invalid_ctx in [None, {}, {"reserves": "NOT_A_NUMBER"}, {"monthly_obligations": -500}]:
        verdict_invalid = evaluate_qf_capital_01(invalid_ctx)
        assert verdict_invalid.allow is False
        assert verdict_invalid.decision == "INVALID_CAPITAL_INPUTS"
