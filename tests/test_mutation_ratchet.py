"""
Tests for scripts/mutation_ratchet.py: the CI gate that fails when any Rego policy's
surviving-mutant count rises above its committed baseline.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

SCRIPT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts", "mutation_ratchet.py"))
REPO = os.path.dirname(os.path.dirname(SCRIPT))


def _load():
    spec = importlib.util.spec_from_file_location("mutation_ratchet_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ratchet = _load()


def _report(status, survived, killed=10):
    return {"status": status, "fault_reason": "boom" if status == "FAULT" else None,
            "stats": {"survived": survived, "killed": killed}}


def test_equal_to_baseline_passes():
    ok, message = ratchet.evaluate("p.rego", 20, _report("SURVIVED", 20))
    assert ok and "20" in message


def test_regression_fails():
    ok, message = ratchet.evaluate("p.rego", 20, _report("SURVIVED", 21))
    assert not ok and "21" in message and "20" in message


def test_improvement_passes_and_asks_to_lower_baseline():
    ok, message = ratchet.evaluate("p.rego", 20, _report("SURVIVED", 15))
    assert ok and "lower" in message


def test_zero_baseline_fully_killed_passes():
    ok, _ = ratchet.evaluate("p.rego", 0, _report("PASSED", 0))
    assert ok


def test_engine_fault_fails_regardless_of_counts():
    ok, message = ratchet.evaluate("p.rego", 99, _report("FAULT", 0))
    assert not ok and "boom" in message


@pytest.mark.skipif(shutil.which("opa") is None, reason="opa binary not installed")
def test_committed_baseline_holds_for_repository():
    res = subprocess.run([sys.executable, SCRIPT], cwd=REPO, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


def test_baseline_covers_every_production_policy():
    with open(os.path.join(REPO, "sentinel", "policies", "mutation_baseline.json")) as f:
        baseline = json.load(f)
    policies = {
        name for name in os.listdir(os.path.join(REPO, "sentinel", "policies"))
        if name.endswith(".rego") and not name.endswith("_test.rego")
        and os.path.exists(os.path.join(REPO, "sentinel", "policies", name[:-5] + "_test.rego"))
    }
    assert policies <= set(baseline), f"policies with tests but no baseline: {sorted(policies - set(baseline))}"


def _create_signed_attestation(payload: dict, priv_key=None):
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from cryptography.hazmat.primitives import serialization
    if priv_key is None:
        priv_key = ed25519.Ed25519PrivateKey.generate()
    pub_hex = priv_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    canonical = ratchet.get_canonical_attestation_bytes(payload)
    sig_hex = priv_key.sign(canonical).hex()
    payload["signature"] = {
        "algorithm": "Ed25519",
        "public_key_hex": pub_hex,
        "signature_hex": sig_hex
    }
    return payload, pub_hex


def test_missing_signature_fails_closed():
    """Attestation lacking cryptographic signature fails closed."""
    with tempfile.TemporaryDirectory() as td:
        fake_baseline = os.path.join(td, "mutation_baseline.json")
        fake_attestation = os.path.join(td, "mutation_baseline.attestation.json")
        fake_engine = os.path.join(td, "ast_mutation_engine.py")

        with open(fake_baseline, "w") as f:
            f.write('{"bootgate.rego": {"max_survived": 0}}')
        with open(fake_engine, "w") as f:
            f.write("# dummy")
        with open(fake_attestation, "w") as f:
            f.write('{"baseline_sha256": "0000", "engine_sha256": "1111"}')

        ok, err = ratchet.verify_baseline_integrity(fake_baseline, fake_attestation, fake_engine)
        assert ok is False
        assert "SIGNATURE_MISSING" in err


def test_untrusted_signer_key_fails_closed():
    """Attestation signed by untrusted key fails closed."""
    with tempfile.TemporaryDirectory() as td:
        fake_baseline = os.path.join(td, "mutation_baseline.json")
        fake_attestation = os.path.join(td, "mutation_baseline.attestation.json")
        fake_engine = os.path.join(td, "ast_mutation_engine.py")

        with open(fake_baseline, "w") as f:
            f.write('{"bootgate.rego": {"max_survived": 0}}')
        with open(fake_engine, "w") as f:
            f.write("# dummy")

        att_data, untrusted_pub = _create_signed_attestation({
            "baseline_sha256": "0000",
            "engine_sha256": "1111",
            "policies": {"bootgate.rego": 0}
        })
        with open(fake_attestation, "w") as f:
            json.dump(att_data, f)

        ok, err = ratchet.verify_baseline_integrity(fake_baseline, fake_attestation, fake_engine, trusted_pubkey_hex="0"*64)
        assert ok is False
        assert "UNAUTHORIZED_SIGNER" in err


def test_tampered_baseline_hash_fails_closed():
    """Modifying mutation_baseline.json with valid signature on old hash fails integrity verification."""
    from cryptography.hazmat.primitives.asymmetric import ed25519
    key = ed25519.Ed25519PrivateKey.generate()
    with tempfile.TemporaryDirectory() as td:
        fake_baseline = os.path.join(td, "mutation_baseline.json")
        fake_attestation = os.path.join(td, "mutation_baseline.attestation.json")
        fake_engine = os.path.join(td, "ast_mutation_engine.py")

        with open(fake_baseline, "w") as f:
            f.write('{"bootgate.rego": {"max_survived": 10}}')
        with open(fake_engine, "w") as f:
            f.write("# dummy")
        e_hash = ratchet.compute_file_sha256(fake_engine)

        att_data, pub_hex = _create_signed_attestation({
            "baseline_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
            "engine_sha256": e_hash,
            "policies": {"bootgate.rego": 10}
        }, priv_key=key)

        with open(fake_attestation, "w") as f:
            json.dump(att_data, f)

        ok, err = ratchet.verify_baseline_integrity(fake_baseline, fake_attestation, fake_engine, trusted_pubkey_hex=pub_hex)
        assert ok is False
        assert "BASELINE_INTEGRITY_VIOLATION" in err


def test_tampered_engine_hash_fails_closed():
    """Modifying the AST mutation engine binary/script causes the ratchet to fail closed."""
    from cryptography.hazmat.primitives.asymmetric import ed25519
    key = ed25519.Ed25519PrivateKey.generate()
    with tempfile.TemporaryDirectory() as td:
        fake_baseline = os.path.join(td, "mutation_baseline.json")
        fake_attestation = os.path.join(td, "mutation_baseline.attestation.json")
        fake_engine = os.path.join(td, "ast_mutation_engine.py")

        with open(fake_baseline, "w") as f:
            f.write('{"bootgate.rego": {"max_survived": 0}}')
        b_hash = ratchet.compute_file_sha256(fake_baseline)

        with open(fake_engine, "w") as f:
            f.write("# tampered engine")

        att_data, pub_hex = _create_signed_attestation({
            "baseline_sha256": b_hash,
            "engine_sha256": "expected_engine_hash_that_differs",
            "policies": {"bootgate.rego": 0}
        }, priv_key=key)

        with open(fake_attestation, "w") as f:
            json.dump(att_data, f)

        ok, err = ratchet.verify_baseline_integrity(fake_baseline, fake_attestation, fake_engine, trusted_pubkey_hex=pub_hex)
        assert ok is False
        assert "ENGINE_INTEGRITY_VIOLATION" in err


def test_policy_tamper_count_fails_closed():
    """Relaxing baseline max_survived inside baseline fails closed against attestation."""
    from cryptography.hazmat.primitives.asymmetric import ed25519
    key = ed25519.Ed25519PrivateKey.generate()
    with tempfile.TemporaryDirectory() as td:
        fake_baseline = os.path.join(td, "mutation_baseline.json")
        fake_attestation = os.path.join(td, "mutation_baseline.attestation.json")
        fake_engine = os.path.join(td, "ast_mutation_engine.py")

        with open(fake_baseline, "w") as f:
            f.write('{"bootgate.rego": {"max_survived": 5}}')
        b_hash = ratchet.compute_file_sha256(fake_baseline)
        with open(fake_engine, "w") as f:
            f.write("# engine")
        e_hash = ratchet.compute_file_sha256(fake_engine)

        att_data, pub_hex = _create_signed_attestation({
            "baseline_sha256": b_hash,
            "engine_sha256": e_hash,
            "policies": {"bootgate.rego": 0}  # Attestation says 0, file has 5!
        }, priv_key=key)

        with open(fake_attestation, "w") as f:
            json.dump(att_data, f)

        ok, err = ratchet.verify_baseline_integrity(fake_baseline, fake_attestation, fake_engine, trusted_pubkey_hex=pub_hex)
        assert ok is False
        assert "BASELINE_TAMPER_VIOLATION" in err
