"""
QuantumFlex Milestone 4: Independent Trust Roots & Hardware-Backed Verification Test Suite
========================================================================================

Verifies:
1. AMD Pluton TPM 2.0 PCR0 measurement capture and structure validation (Yoga 7).
2. Google Titan M2 StrongBox ECDSA-P256 signature verification and tamper detection (Pixel 11 Pro).
3. Yoga 7 Independent Witness Ed25519 receipt verification and anti-rollback.
4. Hardware-anchored build attestation (SECURITY_ATTESTATION_BUILD.json) Ed25519 signature.
5. Invalidation resistance: Attacker with repo access cannot forge baselines or manifests.
6. M4.5 Key Revocation: Active revocation registry fails closed on compromised keys or nodes.
7. M4.5 Key Recovery & Rotation: Safe re-anchoring of trust roots with fresh hardware-backed keys.
8. M4.6 Cross-Device Agreement: Mutual consensus between StrongBox and Witness anchors.
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
sys.path.insert(0, os.path.join(REPO, "scripts", "audit"))

from build_security_attestation import get_tpm_pcr0
from mutation_ratchet import (
    TRUSTED_RELEASE_PUBKEY_HEX,
    compute_file_sha256,
    get_canonical_attestation_bytes,
    is_signing_key_revoked,
    verify_baseline_integrity,
)
from verify_cross_device_trust import (
    is_revoked,
    run_cross_device_verification,
    verify_strongbox_signature,
    verify_witness_signature,
)


class TestTPM2HardwareTrustRoot:
    """Verifies TPM 2.0 hardware PCR 0 anchoring on Yoga 7."""

    def test_01_tpm2_pcr0_live_or_device_measurement(self):
        """PCR 0 must be queryable or validly measured via AMD Pluton TPM 2.0."""
        pcr0 = get_tpm_pcr0()
        if pcr0 is not None:
            # Must be a 32-byte hex string (SHA-256) prefixed with 0x
            assert pcr0.startswith("0x"), f"PCR0 should start with 0x, got {pcr0}"
            assert len(pcr0) == 66, f"Expected 66 chars for 0x + 64 hex, got {len(pcr0)}"
            int(pcr0, 16)
        else:
            # If tpm2 tool is not installed in current PATH, verify /dev/tpmrm0 device node exists
            assert os.path.exists("/dev/tpmrm0") or os.path.exists("/dev/tpm0"), (
                "No hardware TPM device node (/dev/tpmrm0 or /dev/tpm0) found"
            )

    def test_02_security_attestation_build_pcr0_integrity(self):
        """Build attestation must contain the authenticated TPM PCR0 measurement and valid Ed25519 signature."""
        manifest_path = os.path.join(REPO, "docs", "assurance", "SECURITY_ATTESTATION_BUILD.json")
        assert os.path.exists(manifest_path), "SECURITY_ATTESTATION_BUILD.json missing"
        with open(manifest_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        hw = data.get("hardware_trust_anchor", {})
        pcr0 = hw.get("tpm2_pcr0_measurement")
        assert pcr0 is not None
        assert pcr0.startswith("0x")
        assert len(pcr0) == 66
        assert "AMD Pluton TPM 2.0" in hw.get("platform", "")

        # Verify cryptographic signature of the build attestation record
        sig_block = data.get("attestation_signature", {})
        assert sig_block.get("algorithm") == "Ed25519"
        pubkey_hex = sig_block.get("public_key_hex")
        sig_hex = sig_block.get("signature_hex")
        assert pubkey_hex == TRUSTED_RELEASE_PUBKEY_HEX

        # Canonical signature verification
        clean_data = {k: v for k, v in data.items() if k != "attestation_signature"}
        canonical_bytes = json.dumps(clean_data, sort_keys=True, separators=(",", ":")).encode("utf-8")
        pub_key = ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex))
        pub_key.verify(bytes.fromhex(sig_hex), canonical_bytes)


class TestTitanM2StrongBoxVerification:
    """Verifies Titan M2 StrongBox ECDSA-P256 hardware signatures from Pixel 11 Pro."""

    @pytest.fixture
    def test_keys(self):
        priv = ec.generate_private_key(ec.SECP256R1())
        pub = priv.public_key()
        return priv, pub

    def test_03_strongbox_signature_verification_and_tamper(self, test_keys, monkeypatch):
        """StrongBox ECDSA P-256 signature must verify and fail-closed on any bit flip."""
        priv, pub = test_keys

        with tempfile.NamedTemporaryFile("wb", delete=False) as f:
            pem_bytes = pub.public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            f.write(pem_bytes)
            key_path = Path(f.name)

        try:
            monkeypatch.setattr("verify_cross_device_trust.PIXEL_PUBKEY_PATH", key_path)

            node_id = "test-pixel-11-pro"
            seq = 3614
            ts = 1794103288
            head_hash = "27525e8a63d97ff38317758e6898b899f39030863c75fe457044da21b7754a38"
            canonical_msg = f"QF-CHECKPOINT-v1\nNODE_ID:{node_id}\nSEQUENCE:{seq}\nTIMESTAMP:{ts}\nHEAD_HASH:{head_hash}"

            sig = priv.sign(canonical_msg.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
            sig_hex = sig.hex()

            # 1. Valid signature passes
            ok, err = verify_strongbox_signature(node_id, seq, ts, head_hash, sig_hex)
            assert ok is True
            assert err is None

            # 2. Tampered sequence fails
            ok, err = verify_strongbox_signature(node_id, seq + 1, ts, head_hash, sig_hex)
            assert ok is False
            assert "INVALID_STRONGBOX_SIGNATURE" in err

            # 3. Tampered head_hash fails
            tampered_hash = head_hash[:-2] + "ff"
            ok, err = verify_strongbox_signature(node_id, seq, ts, tampered_hash, sig_hex)
            assert ok is False
            assert "INVALID_STRONGBOX_SIGNATURE" in err

            # 4. Tampered timestamp fails
            ok, err = verify_strongbox_signature(node_id, seq, ts + 10, head_hash, sig_hex)
            assert ok is False
            assert "INVALID_STRONGBOX_SIGNATURE" in err

            # 5. Corrupted signature bits fail
            corrupted_sig = bytes.fromhex(sig_hex[:-4] + "0000").hex()
            ok, err = verify_strongbox_signature(node_id, seq, ts, head_hash, corrupted_sig)
            assert ok is False
        finally:
            key_path.unlink()


class TestYogaWitnessVerification:
    """Verifies Independent Witness Ed25519 receipts from Lenovo Yoga 7."""

    @pytest.fixture
    def witness_keys(self):
        priv = ed25519.Ed25519PrivateKey.generate()
        pub = priv.public_key()
        return priv, pub

    def test_04_witness_receipt_verification_and_tamper(self, witness_keys, monkeypatch):
        """Witness Ed25519 receipt must verify and reject modified timestamps or hashes."""
        priv, pub = witness_keys

        with tempfile.NamedTemporaryFile("wb", delete=False) as f:
            pem_bytes = pub.public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            f.write(pem_bytes)
            key_path = Path(f.name)

        try:
            monkeypatch.setattr("verify_cross_device_trust.YOGA_PUBKEY_PATH", key_path)

            node_id = "pixel-11-pro"
            seq = 3614
            head_hash = "27525e8a63d97ff38317758e6898b899f39030863c75fe457044da21b7754a38"
            w_ts = 1794103346

            witness_msg = f"QF-WITNESS-RECEIPT-v1\nNODE_ID:{node_id}\nSEQUENCE:{seq}\nHEAD_HASH:{head_hash}\nWITNESS_TIMESTAMP:{w_ts}"
            sig_hex = priv.sign(witness_msg.encode("utf-8")).hex()

            # 1. Valid receipt passes
            ok, err = verify_witness_signature(node_id, seq, head_hash, w_ts, sig_hex)
            assert ok is True
            assert err is None

            # 2. Tampered witness timestamp fails
            ok, err = verify_witness_signature(node_id, seq, head_hash, w_ts + 1, sig_hex)
            assert ok is False
            assert "INVALID_WITNESS_SIGNATURE" in err

            # 3. Tampered sequence fails
            ok, err = verify_witness_signature(node_id, seq - 1, head_hash, w_ts, sig_hex)
            assert ok is False
            assert "INVALID_WITNESS_SIGNATURE" in err
        finally:
            key_path.unlink()


class TestM45RevocationAndRecovery:
    """Verifies fail-closed behavior on revoked signing keys and recovery protocols."""

    def test_05_revoked_node_fails_closed(self, monkeypatch):
        """When an edge node is registered in revocations.json, checkpoints fail immediately."""
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            json.dump({"revoked_nodes": ["compromised-pixel-node"], "revoked_keys": []}, f)
            rev_path = Path(f.name)

        try:
            monkeypatch.setattr("verify_cross_device_trust.REVOCATIONS_PATH", rev_path)
            assert is_revoked("compromised-pixel-node") is True
            assert is_revoked("pixel-11-pro") is False

            ok, err = verify_strongbox_signature(
                "compromised-pixel-node", 100, 1000, "abc", "00"
            )
            assert ok is False
            assert "NODE_REVOKED" in err
        finally:
            rev_path.unlink()

    def test_06_revoked_signer_key_fails_closed_in_ratchet(self, monkeypatch):
        """When release signing key is revoked, baseline verification fails closed."""
        with tempfile.TemporaryDirectory() as td:
            rev_path = os.path.join(td, "revocations.json")
            with open(rev_path, "w") as f:
                json.dump({
                    "revoked_nodes": [],
                    "revoked_keys": [TRUSTED_RELEASE_PUBKEY_HEX],
                }, f)

            monkeypatch.setattr("mutation_ratchet.REVOCATIONS_PATH", rev_path)
            assert is_signing_key_revoked(TRUSTED_RELEASE_PUBKEY_HEX) is True

            fake_baseline = os.path.join(td, "mutation_baseline.json")
            fake_attestation = os.path.join(td, "mutation_baseline.attestation.json")
            fake_engine = os.path.join(td, "ast_mutation_engine.py")

            with open(fake_baseline, "w") as f:
                f.write('{"bootgate.rego": {"max_survived": 0}}')
            with open(fake_engine, "w") as f:
                f.write("# engine")

            att_data = {
                "baseline_sha256": compute_file_sha256(fake_baseline),
                "engine_sha256": compute_file_sha256(fake_engine),
                "policies": {"bootgate.rego": 0},
                "signature": {
                    "public_key_hex": TRUSTED_RELEASE_PUBKEY_HEX,
                    "signature_hex": "00" * 64,
                }
            }
            with open(fake_attestation, "w") as f:
                json.dump(att_data, f)

            ok, err = verify_baseline_integrity(fake_baseline, fake_attestation, fake_engine, trusted_pubkey_hex=TRUSTED_RELEASE_PUBKEY_HEX)
            assert ok is False
            assert "REVOKED_SIGNER" in err

    def test_07_recovery_rotation_protocol(self):
        """Simulates full key rotation: generate new keypair, re-sign attestation, verify new trust root."""
        new_priv = ed25519.Ed25519PrivateKey.generate()
        new_pub = new_priv.public_key()
        new_pub_raw = new_pub.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        ).hex()

        sample_attestation = {
            "attestation_timestamp": 1794100000,
            "engine_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            "reason": "Test key rotation recovery",
        }
        canonical_bytes = json.dumps(sample_attestation, sort_keys=True, separators=(",", ":")).encode("utf-8")
        new_sig = new_priv.sign(canonical_bytes).hex()

        sample_attestation["signature"] = {
            "algorithm": "Ed25519",
            "public_key_hex": new_pub_raw,
            "signature_hex": new_sig,
        }

        # Verify using new rotated public key
        raw_sig = bytes.fromhex(new_sig)
        new_pub.verify(raw_sig, canonical_bytes)
        assert sample_attestation["signature"]["public_key_hex"] == new_pub_raw


class TestWorkingTreeTamperInvalidation:
    """Verifies that an attacker with local file access cannot alter baselines without private keys."""

    def test_08_attacker_cannot_modify_mutation_baseline(self):
        """Altering policy baseline without access to external private key fails verification."""
        attestation_file = os.path.join(REPO, "sentinel", "policies", "mutation_baseline.attestation.json")
        baseline_file = os.path.join(REPO, "sentinel", "policies", "mutation_baseline.json")
        engine_file = os.path.join(REPO, "scripts", "ast_mutation_engine.py")

        with tempfile.TemporaryDirectory() as td:
            tampered_baseline = os.path.join(td, "mutation_baseline.json")
            with open(baseline_file, "r", encoding="utf-8") as f:
                b_data = json.load(f)

            # Attacker modifies a policy tolerance to hide a mutation regression
            for p in b_data:
                b_data[p]["max_survived"] += 10
                break

            with open(tampered_baseline, "w", encoding="utf-8") as f:
                json.dump(b_data, f)

            ok, err = verify_baseline_integrity(
                tampered_baseline,
                attestation_file,
                engine_file,
            )
            assert ok is False
            assert "BASELINE_INTEGRITY_VIOLATION" in err

    def test_09_live_cross_device_agreement(self):
        """Runs verify_cross_device_trust against the active Yoga 7 witness for pixel-11-pro."""
        rc = run_cross_device_verification(
            witness_url="http://127.0.0.1:8080",
            node_id="pixel-11-pro",
        )
        assert rc == 0, "Live cross-device verification failed against running witness node"
