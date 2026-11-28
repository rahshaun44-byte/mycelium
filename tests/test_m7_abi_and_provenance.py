#!/usr/bin/env python3
"""
Milestone M7 (Priorities 3 & 4): C11/ctypes ABI Layout & Ed25519 Provenance Audit Suite.
Verifies:
  1. Byte-for-byte sizeof() and offsetof() parity between KaRaMeL C11 structs
     in QuantumFlex_Core_v2.h and Python ctypes.Structure definitions in
     pqc-immune-daemon/verified_core_bridge.py.
  2. Ed25519-signed manifest authenticity against an external public trust
     anchor (closing the dual-file replacement threat on unsigned SHA-256 pins).
  3. O_NOFOLLOW symlink rejection and Python-side enum bounds validation
     (preventing out-of-range enum tags from triggering KRML_HOST_EXIT(253)).
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import pytest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

REPO_ROOT = Path(__file__).resolve().parent.parent
DAEMON_DIR = REPO_ROOT / "pqc-immune-daemon"
if str(DAEMON_DIR) not in sys.path:
    sys.path.insert(0, str(DAEMON_DIR))

from verified_core_bridge import (  # type: ignore
    CAuthAttestationInput,
    CCryptoAssetDescriptor,
    CFrameVerdict,
    CPolicyCriteria,
    CTransitionResult,
    CWireFrameMeta,
    CWireStreamResult,
    CWireStreamState,
    DEFAULT_SO_PATH,
    VerifiedCoreIntegrityError,
    VerifiedCoreV2Bridge,
)


def _compile_and_run_abi_probe() -> dict:
    home = Path.home()
    krml_bin = shutil.which("krml") or str(home / ".local/bin/krml")
    krml_inc = subprocess.run(
        [krml_bin, "-locate-include"], capture_output=True, text=True
    ).stdout.strip() or str(home / ".local/fstar/fstar/include/krml")
    krml_lib = subprocess.run(
        [krml_bin, "-locate-krmllib"], capture_output=True, text=True
    ).stdout.strip() or str(home / ".local/fstar/fstar/lib/krml")

    out_bin = REPO_ROOT / "build_check" / "check_abi_v2"
    out_bin.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        "gcc",
        "-std=c11",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-pedantic",
        f"-I{REPO_ROOT / 'src' / 'core' / 'generated_v2'}",
        "-isystem",
        krml_inc,
        "-isystem",
        f"{krml_lib}/dist/minimal",
        "-D_DEFAULT_SOURCE",
        "-D_GNU_SOURCE",
        str(REPO_ROOT / "tools" / "check_abi_v2.c"),
        "-o",
        str(out_bin),
    ]
    comp = subprocess.run(cmd, capture_output=True, text=True)
    assert comp.returncode == 0, f"ABI probe compile failed:\n{comp.stderr}"

    run = subprocess.run([str(out_bin)], capture_output=True, text=True)
    assert run.returncode == 0, f"ABI probe execution failed:\n{run.stderr}"
    return json.loads(run.stdout)


def test_m7_c11_vs_python_ctypes_abi_layout_parity():
    """Priority 3: Assert exact sizeof() and field offsetof() match across all 8 FFI structs."""
    c_abi = _compile_and_run_abi_probe()

    py_structs = {
        "transition_result": CTransitionResult,
        "auth_attestation_input": CAuthAttestationInput,
        "crypto_asset_descriptor": CCryptoAssetDescriptor,
        "policy_criteria": CPolicyCriteria,
        "wire_frame_meta": CWireFrameMeta,
        "frame_verdict": CFrameVerdict,
        "wire_stream_state": CWireStreamState,
        "wire_stream_result": CWireStreamResult,
    }

    for name, cls in py_structs.items():
        c_info = c_abi[name]
        py_size = ctypes.sizeof(cls)
        assert py_size == c_info["size"], (
            f"ABI SIZE MISMATCH for {name}: ctypes={py_size} != C11={c_info['size']}"
        )
        for field_name, c_offset in c_info["fields"].items():
            py_offset = getattr(cls, field_name).offset
            assert py_offset == c_offset, (
                f"ABI OFFSET MISMATCH for {name}.{field_name}: ctypes={py_offset} != C11={c_offset}"
            )


def _create_signed_bundle(tmp: Path, so_path: Path, priv_key: Ed25519PrivateKey, pub_pem_path: Path):
    so_sha = hashlib.sha256(so_path.read_bytes()).hexdigest()
    manifest_obj = {
        "schema": "quantumflex.core_v2.manifest.v1",
        "artifacts": {
            so_path.name: {
                "sha256": so_sha,
                "size_bytes": so_path.stat().st_size,
            }
        },
    }
    manifest_bytes = json.dumps(manifest_obj, sort_keys=True, indent=2).encode("utf-8")
    manifest_path = tmp / "core_v2_manifest.json"
    manifest_path.write_bytes(manifest_bytes)

    sig_bytes = priv_key.sign(manifest_bytes)
    sig_path = tmp / "core_v2_manifest.json.sig"
    sig_path.write_bytes(sig_bytes)

    pub_pem_path.write_bytes(
        priv_key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    )
    return manifest_path, sig_path


def test_m7_ed25519_signed_manifest_adversarial_matrix():
    """Priority 4: Verify Ed25519 trust anchor blocks dual-file replacement & rogue signers."""
    assert DEFAULT_SO_PATH.is_file(), f"Missing {DEFAULT_SO_PATH}; run verify_formal_core_v2.sh"

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        trust_anchor = tmp / "trust_anchor.pub"
        trusted_priv = Ed25519PrivateKey.generate()
        manifest_path, sig_path = _create_signed_bundle(tmp, DEFAULT_SO_PATH, trusted_priv, trust_anchor)

        # Case 1: Clean signed manifest + authentic .so -> PASS
        bridge = VerifiedCoreV2Bridge(
            so_path=DEFAULT_SO_PATH,
            manifest_path=manifest_path,
            signature_path=sig_path,
            trust_anchor_pub_path=trust_anchor,
            require_signed_manifest=True,
        )
        assert bridge.authenticity_mode == "ED25519_SIGNED_MANIFEST"
        assert len(bridge.verified_sha256) == 64

        # Case 2: Dual-file replacement (attacker replaces BOTH .so AND manifest with matching SHA-256)
        forged_so = tmp / "forged.so"
        forged_so.write_bytes(b"ELF_FORGED_PAYLOAD")
        forged_sha = hashlib.sha256(forged_so.read_bytes()).hexdigest()
        forged_manifest = tmp / "forged_manifest.json"
        forged_manifest.write_text(
            json.dumps({"artifacts": {forged_so.name: {"sha256": forged_sha}}}),
            encoding="utf-8",
        )
        with pytest.raises(VerifiedCoreIntegrityError) as exc:
            VerifiedCoreV2Bridge(
                so_path=forged_so,
                manifest_path=forged_manifest,
                signature_path=sig_path,
                trust_anchor_pub_path=trust_anchor,
                require_signed_manifest=True,
            )
        assert "FAIL_CLOSED_SIGNATURE_INVALID" in str(exc.value)

        # Case 3: Rogue Ed25519 key (attacker re-signs forged manifest with rogue key)
        rogue_priv = Ed25519PrivateKey.generate()
        rogue_sig = tmp / "rogue.sig"
        rogue_sig.write_bytes(rogue_priv.sign(forged_manifest.read_bytes()))
        with pytest.raises(VerifiedCoreIntegrityError) as exc:
            VerifiedCoreV2Bridge(
                so_path=forged_so,
                manifest_path=forged_manifest,
                signature_path=rogue_sig,
                trust_anchor_pub_path=trust_anchor,
                require_signed_manifest=True,
            )
        assert "FAIL_CLOSED_SIGNATURE_INVALID" in str(exc.value)

        # Case 4: Missing trust anchor when signed manifest is required
        with pytest.raises(VerifiedCoreIntegrityError) as exc:
            VerifiedCoreV2Bridge(
                so_path=DEFAULT_SO_PATH,
                manifest_path=manifest_path,
                signature_path=sig_path,
                trust_anchor_pub_path=tmp / "nonexistent.pub",
                require_signed_manifest=True,
            )
        assert "FAIL_CLOSED_MISSING_TRUST_ANCHOR" in str(exc.value)

        # Case 5: Symlink substitution blocked by O_NOFOLLOW
        symlink_so = tmp / "libquantumflex_core_v2.so"
        os.symlink(DEFAULT_SO_PATH, symlink_so)
        with pytest.raises(VerifiedCoreIntegrityError) as exc:
            VerifiedCoreV2Bridge(
                so_path=symlink_so,
                manifest_path=manifest_path,
                signature_path=sig_path,
                trust_anchor_pub_path=trust_anchor,
                require_signed_manifest=True,
            )
        assert "FAIL_CLOSED_OPEN_ERROR" in str(exc.value)


def test_m7_enum_bounds_validation_prevents_krml_abort():
    """Finding M7-3: Out-of-range enum tags raise ValueError instead of KRML_HOST_EXIT(253)."""
    bridge = VerifiedCoreV2Bridge()

    with pytest.raises(ValueError, match="Invalid engine_state"):
        bridge.step_fsm(99, 0, 0, 0)
    with pytest.raises(ValueError, match="Invalid policy_verdict"):
        bridge.step_fsm(1, 42, 0, 0)
    with pytest.raises(ValueError, match="Invalid auth_credential"):
        bridge.step_fsm(1, 0, 7, 0)
    with pytest.raises(ValueError, match="retries out of uint16_t range"):
        bridge.step_fsm(1, 0, 0, 70000)
    with pytest.raises(ValueError, match="Invalid min_required_level"):
        bridge.eval_crypto_asset(9, False, 1, 2, False)
    with pytest.raises(ValueError, match="Invalid security_level"):
        bridge.eval_crypto_asset(2, False, 1, 9, False)
