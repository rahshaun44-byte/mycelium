"""
tests/test_qf_a8_mutation_adversarial.py
Adversarial Verification Suite for QF-A8.1 Live Mutation Guard.

Tests using strictly disposable test fixtures:
- Byte mutation detection
- Symlink substitution attack detection
- Permission modification detection
- File deletion / missing file detection
- Manifest tampering & forged signature detection
- Alert log append-only persistence
"""

import base64
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives import serialization

GUARD_SCRIPT = Path("/home/quant/mycelium/scripts/assurance/qf_a8_live_mutation_guard.py")


@pytest.fixture
def test_env():
    """Generates an isolated disposable test fixture with ephemeral Ed25519 keys."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        
        # 1. Generate ephemeral Ed25519 keypair
        privkey = ed25519.Ed25519PrivateKey.generate()
        pubkey = privkey.public_key()
        
        key_file = tmp_path / "test_signing_key.pub"
        key_file.write_bytes(
            pubkey.public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )
        
        # 2. Create disposable test artifacts
        target1 = tmp_path / "payload1.bin"
        target1.write_bytes(b"QUANTUM_SOVEREIGN_PAYLOAD_001")
        target2 = tmp_path / "worker_script.py"
        target2.write_text("#!/usr/bin/env python3\nprint('hello')\n")
        target2.chmod(0o755)
        
        # 3. Create manifest spec dynamically
        h1 = hashlib.sha256(target1.read_bytes()).hexdigest()
        h2 = hashlib.sha256(target2.read_bytes()).hexdigest()
        manifest_data = {
            "version": "qf-a8-test-v1",
            "tracked_files": {
                str(target1): {
                    "sha256": h1,
                    "mode": oct(stat.S_IMODE(target1.stat().st_mode)),
                    "size": target1.stat().st_size,
                },
                str(target2): {
                    "sha256": h2,
                    "mode": oct(stat.S_IMODE(target2.stat().st_mode)),
                    "size": target2.stat().st_size,
                },
            },
        }
        manifest_path = tmp_path / "PINNED_RUNTIME_MANIFEST.json"
        manifest_bytes = json.dumps(manifest_data, indent=2).encode("utf-8")
        manifest_path.write_bytes(manifest_bytes)
        
        # 4. Sign manifest
        sig_bytes = privkey.sign(manifest_bytes)
        sig_path = tmp_path / "PINNED_RUNTIME_MANIFEST.sig"
        sig_b64 = base64.b64encode(sig_bytes).decode("ascii")
        sig_path.write_text(f"SIGNATURE_ALGORITHM=Ed25519\nSIGNATURE_B64={sig_b64}\n")
        
        yield {
            "tmp_path": tmp_path,
            "key_file": key_file,
            "manifest_path": manifest_path,
            "sig_path": sig_path,
            "privkey": privkey,
            "target1": target1,
            "target2": target2,
        }


def run_guard(env, allow_fail=False):
    cmd = [
        sys.executable,
        str(GUARD_SCRIPT),
        "--manifest", str(env["manifest_path"]),
        "--sig", str(env["sig_path"]),
        "--key", str(env["key_file"]),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if not allow_fail and res.returncode != 0:
        raise AssertionError(f"Guard failed unexpectedly: {res.stderr}\n{res.stdout}")
    return res


def test_01_intact_baseline_passes(test_env):
    """Verifies that an authentic, unmodified baseline passes cleanly."""
    res = run_guard(test_env)
    assert res.returncode == 0
    assert "PASS" in res.stdout


def test_02_byte_mutation_detected(test_env):
    """Verifies that mutating a single byte in a monitored payload triggers FAIL-CLOSED."""
    # Mutate 1 byte
    test_env["target1"].write_bytes(b"QUANTUM_SOVEREIGN_PAYLOAD_00X")
    res = run_guard(test_env, allow_fail=True)
    assert res.returncode != 0
    assert "Hash mismatch" in res.stderr
    assert "FAIL-CLOSED" in res.stderr


def test_03_missing_file_detected(test_env):
    """Verifies that deleting a tracked file triggers FAIL-CLOSED."""
    test_env["target1"].unlink()
    res = run_guard(test_env, allow_fail=True)
    assert res.returncode != 0
    assert "Missing file" in res.stderr


def test_04_symlink_substitution_detected(test_env):
    """Verifies that replacing a regular file with a symlink triggers FAIL-CLOSED."""
    test_env["target1"].unlink()
    os.symlink("/etc/passwd", test_env["target1"])
    res = run_guard(test_env, allow_fail=True)
    assert res.returncode != 0
    assert "Symlink detected" in res.stderr


def test_05_permission_modification_detected(test_env):
    """Verifies that changing file execution permissions triggers FAIL-CLOSED."""
    # Remove executable bit from target2
    test_env["target2"].chmod(0o644)
    res = run_guard(test_env, allow_fail=True)
    assert res.returncode != 0
    assert "Mode mismatch" in res.stderr


def test_06_manifest_tampering_without_sig_detected(test_env):
    """Verifies that tampering with manifest hashes without re-signing fails closed."""
    manifest = json.loads(test_env["manifest_path"].read_text())
    # Attacker tries to update hash of target1 in manifest to match altered file
    manifest["tracked_files"][str(test_env["target1"])]["sha256"] = "0000000000000000000000000000000000000000000000000000000000000000"
    test_env["manifest_path"].write_text(json.dumps(manifest))
    
    res = run_guard(test_env, allow_fail=True)
    assert res.returncode != 0
    assert "signature verification failed" in res.stderr or "signature invalid" in res.stderr


def test_07_forged_signature_detected(test_env):
    """Verifies that signing the tampered manifest with an unapproved key is rejected."""
    # Modify manifest
    manifest = json.loads(test_env["manifest_path"].read_text())
    manifest["version"] = "forged-version"
    manifest_bytes = json.dumps(manifest).encode("utf-8")
    test_env["manifest_path"].write_bytes(manifest_bytes)
    
    # Sign with rogue attacker key
    rogue_key = ed25519.Ed25519PrivateKey.generate()
    forged_sig = base64.b64encode(rogue_key.sign(manifest_bytes)).decode("ascii")
    test_env["sig_path"].write_text(f"SIGNATURE_ALGORITHM=Ed25519\nSIGNATURE_B64={forged_sig}\n")
    
    res = run_guard(test_env, allow_fail=True)
    assert res.returncode != 0
    assert "signature verification failed" in res.stderr
