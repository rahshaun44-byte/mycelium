#!/usr/bin/env python3
"""
Unit tests for the QuantumFlex Independent Verification Engine (IVE)
and RFC 6962 standalone Merkle inclusion proofs.
"""

import json
import subprocess
from pathlib import Path
import pytest

from scripts.assurance.qf_independent_verification_engine import (
    RFC6962MerkleTree,
    rfc6962_hash_leaf,
    rfc6962_hash_nodes,
    run_self_test,
    verify_rfc6962_inclusion_proof,
    verify_all_production_artifacts,
    generate_proof_bundle,
    verify_proof_bundle,
    ROOT_DIR,
)


def test_rfc6962_domain_separation():
    """Verify distinct leaf (0x00) and internal node (0x01) hashing prefixes."""
    data = b"sample_payload"
    leaf_hash = rfc6962_hash_leaf(data)
    # Ensure leaf hash starts with prefix byte 0x00 before payload
    import hashlib
    assert leaf_hash == hashlib.sha256(b"\x00" + data).digest()

    left = b"A" * 32
    right = b"B" * 32
    node_hash = rfc6962_hash_nodes(left, right)
    assert node_hash == hashlib.sha256(b"\x01" + left + right).digest()


def test_rfc6962_self_test_vectors():
    """Verify built-in RFC 6962 reference test vectors pass."""
    assert run_self_test() is True


def test_verify_all_production_artifacts():
    """Verify all 23 production artifacts reproduce the signed production Merkle root."""
    assert verify_all_production_artifacts() is True


def test_inclusion_proof_generation_and_verification(tmp_path):
    """Generate an inclusion proof bundle and verify it using both Python and shell verifiers."""
    target_rel = "artifacts/qf_admission_receipt_v1.json"
    proof_path = tmp_path / "test_admission.qfproof.json"

    generated_path = generate_proof_bundle(target_rel, out_path=proof_path)
    assert generated_path.is_file()

    # 1. Verify via Python IVE
    assert verify_proof_bundle(generated_path) is True

    # 2. Verify via standalone POSIX shell script
    verifier_sh = ROOT_DIR / "tools" / "standalone_merkle_verifier.sh"
    target_file = ROOT_DIR / target_rel

    res = subprocess.run(
        [str(verifier_sh), str(target_file), str(generated_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "AUDIT SUCCESS: Inclusion proof cryptographically verified!" in res.stdout
    with open(generated_path, "r", encoding="utf-8") as f:
        expected_root = json.load(f)["merkle_verification"]["merkle_root"]
    assert expected_root in res.stdout


def test_inclusion_proof_tamper_detection(tmp_path):
    """Verify that any modification to leaf data or proof bundle triggers verification failure."""
    target_rel = "artifacts/qf_admission_receipt_v1.json"
    proof_path = tmp_path / "tamper_test.qfproof.json"
    generate_proof_bundle(target_rel, out_path=proof_path)

    with open(proof_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # 1. Tamper with the artifact SHA-256 in proof
    tampered_data = json.loads(json.dumps(data))
    tampered_data["target_artifact"]["sha256"] = "0" * 64
    tampered_proof_1 = tmp_path / "tampered_sha.qfproof.json"
    with open(tampered_proof_1, "w", encoding="utf-8") as f:
        json.dump(tampered_data, f)
    assert verify_proof_bundle(tampered_proof_1) is False

    # 2. Tamper with Merkle root in bundle
    tampered_data2 = json.loads(json.dumps(data))
    tampered_data2["merkle_verification"]["merkle_root"] = "f" * 64
    tampered_proof_2 = tmp_path / "tampered_root.qfproof.json"
    with open(tampered_proof_2, "w", encoding="utf-8") as f:
        json.dump(tampered_data2, f)
    assert verify_proof_bundle(tampered_proof_2) is False

    # 3. Tamper with an intermediate sibling hash in audit path
    tampered_data3 = json.loads(json.dumps(data))
    tampered_data3["merkle_verification"]["audit_path"][0]["hash"] = "a" * 64
    tampered_proof_3 = tmp_path / "tampered_path.qfproof.json"
    with open(tampered_proof_3, "w", encoding="utf-8") as f:
        json.dump(tampered_data3, f)
    assert verify_proof_bundle(tampered_proof_3) is False

    # 4. Invert sibling position on Step 1 (where sibling is distinct from node)
    tampered_data4 = json.loads(json.dumps(data))
    orig_pos = tampered_data4["merkle_verification"]["audit_path"][1]["position"]
    tampered_data4["merkle_verification"]["audit_path"][1]["position"] = "left" if orig_pos == "right" else "right"
    tampered_proof_4 = tmp_path / "tampered_pos.qfproof.json"
    with open(tampered_proof_4, "w", encoding="utf-8") as f:
        json.dump(tampered_data4, f)
    assert verify_proof_bundle(tampered_proof_4) is False

    # 5. Missing artifact file
    assert verify_proof_bundle(proof_path, artifact_path=tmp_path / "nonexistent.json") is False


def test_standalone_shell_verifier_negative_cases(tmp_path):
    """Verify that tools/standalone_merkle_verifier.sh rejects all tampered inputs."""
    target_rel = "artifacts/qf_admission_receipt_v1.json"
    proof_path = tmp_path / "shell_negative.qfproof.json"
    generate_proof_bundle(target_rel, out_path=proof_path)

    verifier_sh = ROOT_DIR / "tools" / "standalone_merkle_verifier.sh"
    target_file = ROOT_DIR / target_rel

    # Case A: Missing artifact file
    res_missing_art = subprocess.run(
        [str(verifier_sh), str(tmp_path / "missing.json"), str(proof_path)],
        capture_output=True,
        text=True,
    )
    assert res_missing_art.returncode != 0
    assert "Error: Artifact file" in res_missing_art.stderr

    # Case B: Missing proof file
    res_missing_proof = subprocess.run(
        [str(verifier_sh), str(target_file), str(tmp_path / "missing_proof.json")],
        capture_output=True,
        text=True,
    )
    assert res_missing_proof.returncode != 0
    assert "Error: Proof bundle" in res_missing_proof.stderr

    # Case C: Modified artifact content
    tampered_art_file = tmp_path / "corrupted_artifact.json"
    raw_art = target_file.read_bytes()
    tampered_art_file.write_bytes(raw_art + b"\n/* malicious payload */")

    res_tampered_art = subprocess.run(
        [str(verifier_sh), str(tampered_art_file), str(proof_path)],
        capture_output=True,
        text=True,
    )
    assert res_tampered_art.returncode != 0
    assert "SHA-256 MISMATCH" in res_tampered_art.stdout

    # Case D: Corrupted Merkle root in bundle
    with open(proof_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    data["merkle_verification"]["merkle_root"] = "e" * 64
    bad_root_bundle = tmp_path / "bad_root.qfproof.json"
    with open(bad_root_bundle, "w", encoding="utf-8") as f:
        json.dump(data, f)

    res_bad_root = subprocess.run(
        [str(verifier_sh), str(target_file), str(bad_root_bundle)],
        capture_output=True,
        text=True,
    )
    assert res_bad_root.returncode != 0
    assert "ROOT MISMATCH" in res_bad_root.stdout
