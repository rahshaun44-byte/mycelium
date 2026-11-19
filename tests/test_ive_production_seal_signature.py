#!/usr/bin/env python3
"""
Regression tests: `--verify-all-production` must verify the Ed25519 production seal,
not only artifact digests and the Merkle root (found 2026-11-19, QF-PROD-RESEAL-02 prerequisite).

Each test builds an isolated repo root, manifest and throwaway Ed25519 key in tmp_path and
monkeypatches the IVE module paths, so the real release key and artifacts are never used.
"""

import base64
import copy
import hashlib
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import scripts.assurance.qf_independent_verification_engine as ive
import src.admission_receipt as receipt


def _fingerprint(pub) -> str:
    raw = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return hashlib.sha256(raw).hexdigest()


def _seal(manifest: dict, priv) -> dict:
    """Signs exactly as the production ceremony does: signature slot set to SEALING_IN_PROGRESS."""
    m = copy.deepcopy(manifest)
    m["production_signature"] = "SEALING_IN_PROGRESS"
    sig = priv.sign(receipt.canonical_json_bytes(m))
    m["production_signature"] = base64.b64encode(sig).decode()
    return m


@pytest.fixture
def sealed_env(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "artifacts").mkdir(parents=True)
    files = {"a/one.txt": b"alpha\n", "b/two.txt": b"bravo\n"}
    arts = {}
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        arts[rel] = hashlib.sha256(data).hexdigest()
    leaves = [f"{r}:{h}".encode() for r, h in arts.items()]
    merkle_root = ive.RFC6962MerkleTree(leaves).root_hex

    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    key_path = tmp_path / "release.pub.pem"
    key_path.write_bytes(pub.public_bytes(serialization.Encoding.PEM,
                                          serialization.PublicFormat.SubjectPublicKeyInfo))
    manifest = {
        "sealed": True,
        "artifact_inventory": {"artifacts": arts, "merkle_root_sha256": merkle_root},
        "public_key_fingerprint_sha256": _fingerprint(pub),
        "production_signature": "PENDING",
    }
    manifest_path = root / "artifacts" / "qf_production_01_manifest.json"

    monkeypatch.setattr(ive, "ROOT_DIR", root)
    monkeypatch.setattr(ive, "PROD_MANIFEST_PATH", manifest_path)
    monkeypatch.setattr(receipt, "DEFAULT_PUBLIC_KEY_PATH", key_path)

    def write(m):
        manifest_path.write_text(json.dumps(m), encoding="utf-8")

    return {"manifest": manifest, "priv": priv, "key_path": key_path, "write": write, "root": root}


def test_valid_seal_passes(sealed_env):
    sealed_env["write"](_seal(sealed_env["manifest"], sealed_env["priv"]))
    assert ive.verify_all_production_artifacts() is True


def test_forged_signature_fails(sealed_env):
    m = _seal(sealed_env["manifest"], sealed_env["priv"])
    sig = bytearray(base64.b64decode(m["production_signature"]))
    sig[0] ^= 0x01
    m["production_signature"] = base64.b64encode(bytes(sig)).decode()
    sealed_env["write"](m)
    assert ive.verify_all_production_artifacts() is False


def test_signature_by_other_key_fails(sealed_env):
    m = _seal(sealed_env["manifest"], Ed25519PrivateKey.generate())
    sealed_env["write"](m)
    assert ive.verify_all_production_artifacts() is False


@pytest.mark.parametrize("placeholder", ["PENDING", "SEALING_IN_PROGRESS", "", None])
def test_missing_or_placeholder_signature_fails(sealed_env, placeholder):
    m = copy.deepcopy(sealed_env["manifest"])
    if placeholder is None:
        m.pop("production_signature")
    else:
        m["production_signature"] = placeholder
    sealed_env["write"](m)
    assert ive.verify_all_production_artifacts() is False


def test_unsealed_manifest_fails(sealed_env):
    m = _seal(sealed_env["manifest"], sealed_env["priv"])
    m["sealed"] = False
    sealed_env["write"](m)
    assert ive.verify_all_production_artifacts() is False


def test_missing_public_key_fails_closed(sealed_env):
    sealed_env["write"](_seal(sealed_env["manifest"], sealed_env["priv"]))
    sealed_env["key_path"].unlink()
    assert ive.verify_all_production_artifacts() is False


def test_key_fingerprint_substitution_fails(sealed_env):
    m = copy.deepcopy(sealed_env["manifest"])
    m["public_key_fingerprint_sha256"] = "0" * 64
    sealed_env["write"](_seal(m, sealed_env["priv"]))
    assert ive.verify_all_production_artifacts() is False


def test_missing_fingerprint_fails(sealed_env):
    m = copy.deepcopy(sealed_env["manifest"])
    m.pop("public_key_fingerprint_sha256")
    sealed_env["write"](_seal(m, sealed_env["priv"]))
    assert ive.verify_all_production_artifacts() is False


def test_manifest_edited_after_sealing_fails(sealed_env):
    m = _seal(sealed_env["manifest"], sealed_env["priv"])
    m["sealed_at_utc"] = "2099-01-01T00:00:00Z"  # digests/root untouched; seal must catch it
    sealed_env["write"](m)
    assert ive.verify_all_production_artifacts() is False


def test_seal_check_importable_when_run_as_script():
    """Run as a CLI, sys.path[0] is scripts/assurance and the repo root is absent; the seal
    check must still import `src` and fail closed, not crash with ModuleNotFoundError."""
    import subprocess
    import sys
    from pathlib import Path

    import os

    script_dir = Path(ive.__file__).resolve().parent
    repo_root = str(script_dir.parents[1])
    code = (
        "import sys; "
        f"sys.path = [{str(script_dir)!r}] + [p for p in sys.path if p not in ('', '.', {repo_root!r})]; "
        "import qf_independent_verification_engine as m; "
        "ok, msg = m.verify_manifest_seal({}, 'AAAA', None, require_fingerprint=False); "
        "assert ok is False, msg; "
        "assert 'Ed25519' in msg or 'public key' in msg, msg; print('OK')"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-c", code], cwd=script_dir, capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "OK" in r.stdout, (r.stdout + r.stderr)[-800:]


def test_artifact_tamper_still_fails(sealed_env):
    sealed_env["write"](_seal(sealed_env["manifest"], sealed_env["priv"]))
    (sealed_env["root"] / "a/one.txt").write_bytes(b"tampered\n")
    assert ive.verify_all_production_artifacts() is False
