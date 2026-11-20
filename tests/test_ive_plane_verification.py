#!/usr/bin/env python3
"""
Tests for the plane-aware IVE mode (`--verify-plane public|sovereign`), QF-PROD-RESEAL-02 prerequisite.

Plane semantics with the current single-root manifest:
  * artifacts of the requested plane are hashed from disk (must exist and match);
  * artifacts of the other plane contribute their manifest-declared `path:sha256` leaf;
  * the RFC 6962 root is recomputed over all leaves and must equal the sealed root;
  * the Ed25519 seal must verify, so the other plane's declared digests are signature-bound.
Each test uses an isolated repo root, manifest and throwaway key (never the real release key).
"""

import base64
import copy
import hashlib
import json
import re
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import scripts.assurance.qf_independent_verification_engine as ive
import src.admission_receipt as receipt

REPO = Path(__file__).resolve().parents[1]
PUBLIC = {"sentinel/policies/p.rego": b"package p\n", "api_node/main.py": b"print(1)\n"}
SOVEREIGN = {"mcp_layer/qf_bot/bot_server.py": b"BOT = 1\n", "modelfiles/Modelfile.athena": b"FROM x\n"}


def _sign(manifest: dict, priv) -> dict:
    m = copy.deepcopy(manifest)
    m["production_signature"] = "SEALING_IN_PROGRESS"
    m["production_signature"] = base64.b64encode(priv.sign(receipt.canonical_json_bytes(m))).decode()
    return m


def _fp(pub) -> str:
    return hashlib.sha256(pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).hexdigest()


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "artifacts").mkdir(parents=True)
    arts = {}
    for rel, data in {**PUBLIC, **SOVEREIGN}.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        arts[rel] = hashlib.sha256(data).hexdigest()
    priv = Ed25519PrivateKey.generate()
    key_path = tmp_path / "release.pub.pem"
    key_path.write_bytes(priv.public_key().public_bytes(serialization.Encoding.PEM,
                                                         serialization.PublicFormat.SubjectPublicKeyInfo))
    manifest = {
        "sealed": True,
        "artifact_inventory": {
            "artifacts": arts,
            "merkle_root_sha256": ive.RFC6962MerkleTree([f"{r}:{h}".encode() for r, h in arts.items()]).root_hex,
        },
        "public_key_fingerprint_sha256": _fp(priv.public_key()),
    }
    mpath = root / "artifacts" / "qf_production_01_manifest.json"
    monkeypatch.setattr(ive, "ROOT_DIR", root)
    monkeypatch.setattr(ive, "PROD_MANIFEST_PATH", mpath)
    monkeypatch.setattr(receipt, "DEFAULT_PUBLIC_KEY_PATH", key_path)

    def write(m):
        mpath.write_text(json.dumps(m), encoding="utf-8")

    write(_sign(manifest, priv))
    return {"root": root, "priv": priv, "manifest": manifest, "write": write, "key_path": key_path}


def _rm(root: Path, rels):
    for rel in rels:
        (root / rel).unlink()


def test_classify_plane():
    assert ive.classify_plane("mcp_layer/qf_bot/bot_server.py") == "sovereign"
    assert ive.classify_plane("modelfiles/Modelfile.athena") == "sovereign"
    assert ive.classify_plane("models/Modelfile.athena") == "sovereign"
    assert ive.classify_plane("mcp_layer/providers/x.py") == "public"
    assert ive.classify_plane("sentinel/Modelfile.amara") == "public"


def test_public_plane_passes_without_sovereign_files(env):
    _rm(env["root"], SOVEREIGN)  # simulates a clean CI checkout
    assert ive.verify_production_plane("public") is True


def test_sovereign_plane_passes_without_public_files(env):
    _rm(env["root"], PUBLIC)
    assert ive.verify_production_plane("sovereign") is True


def test_public_plane_detects_public_tamper(env):
    (env["root"] / "api_node/main.py").write_bytes(b"print(2)\n")
    assert ive.verify_production_plane("public") is False


def test_public_plane_requires_public_files(env):
    _rm(env["root"], ["api_node/main.py"])
    assert ive.verify_production_plane("public") is False


def test_sovereign_plane_requires_sovereign_files(env):
    _rm(env["root"], ["mcp_layer/qf_bot/bot_server.py"])
    assert ive.verify_production_plane("sovereign") is False


def test_public_plane_rejects_forged_seal(env):
    _rm(env["root"], SOVEREIGN)
    env["write"](_sign(env["manifest"], Ed25519PrivateKey.generate()))
    assert ive.verify_production_plane("public") is False


def test_public_plane_rejects_altered_declared_sovereign_digest(env):
    """Re-signed manifest whose other-plane digest no longer matches the sealed root must fail."""
    _rm(env["root"], SOVEREIGN)
    m = copy.deepcopy(env["manifest"])
    m["artifact_inventory"]["artifacts"]["mcp_layer/qf_bot/bot_server.py"] = "0" * 64
    env["write"](_sign(m, env["priv"]))
    assert ive.verify_production_plane("public") is False


def test_unknown_plane_rejected(env):
    assert ive.verify_production_plane("everything") is False


def test_public_key_override(env, tmp_path, monkeypatch):
    moved = tmp_path / "elsewhere.pem"
    env["key_path"].rename(moved)
    _rm(env["root"], SOVEREIGN)
    assert ive.verify_production_plane("public") is False  # default key path now missing: fail closed
    assert ive.verify_production_plane("public", public_key_path=moved) is True


def test_cli_verify_plane(env, monkeypatch):
    _rm(env["root"], SOVEREIGN)
    assert ive.main(["--verify-plane", "public"]) == 0
    assert ive.main(["--verify-plane", "sovereign"]) == 1


def test_expected_fingerprint_match_passes(env):
    _rm(env["root"], SOVEREIGN)
    fp = env["manifest"]["public_key_fingerprint_sha256"]
    assert ive.verify_production_plane("public", expected_fingerprint=fp) is True
    assert ive.verify_production_plane("public", expected_fingerprint=fp.upper()) is True


def test_key_and_manifest_swap_caught_only_by_pinned_fingerprint(env):
    """Attacker replaces the in-repo key AND re-signs the manifest with their own key (manifest
    fingerprint updated to match). Self-consistent, so it passes without a pin; the pin must stop it."""
    _rm(env["root"], SOVEREIGN)
    pinned = env["manifest"]["public_key_fingerprint_sha256"]
    attacker = Ed25519PrivateKey.generate()
    env["key_path"].write_bytes(attacker.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    m = copy.deepcopy(env["manifest"])
    m["public_key_fingerprint_sha256"] = _fp(attacker.public_key())
    env["write"](_sign(m, attacker))
    assert ive.verify_production_plane("public") is True  # documents the gap the pin closes
    assert ive.verify_production_plane("public", expected_fingerprint=pinned) is False


@pytest.mark.parametrize("bad", ["", "abc", "z" * 64, "0" * 63])
def test_malformed_expected_fingerprint_rejected(env, bad):
    _rm(env["root"], SOVEREIGN)
    assert ive.verify_production_plane("public", expected_fingerprint=bad) is False


def test_cli_expect_key_fingerprint(env):
    _rm(env["root"], SOVEREIGN)
    fp = env["manifest"]["public_key_fingerprint_sha256"]
    assert ive.main(["--verify-plane", "public", "--expect-key-fingerprint", fp]) == 0
    assert ive.main(["--verify-plane", "public", "--expect-key-fingerprint", "0" * 64]) == 1


def test_sovereign_prefixes_match_isolation_guard():
    """Plane membership must stay in sync with scripts/check_private_paths_untracked.sh."""
    text = (REPO / "scripts" / "check_private_paths_untracked.sh").read_text()
    block = re.search(r"PRIVATE_PATHS=\((.*?)\)", text, re.S).group(1)
    guard = tuple(re.findall(r'"([^"]+)"', block))
    assert tuple(ive.SOVEREIGN_PATH_PREFIXES) == guard
