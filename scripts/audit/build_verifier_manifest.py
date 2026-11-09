#!/usr/bin/env python3
"""
QuantumFlex Signed Verifier Manifest Builder (Milestone 7 Priority 1.1)

Generates and signs the composite execution manifest M_f:
  M_f = Sign_{K_release}( SHA256( H_source || H_lockfile || H_runtime || H_config || H_env || H_testsuite ) )

Writes the resulting manifest to release/VERIFIER_MANIFEST.json.
"""

from __future__ import annotations

import argparse
import base64
import os
from pathlib import Path
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sentinel.learning.verifier_manifest import (
    build_verifier_manifest,
    sign_verifier_manifest,
    verify_runtime_operator,
    DEFAULT_PUBLIC_KEY_PATH,
)


def load_private_key(key_path: Path) -> ed25519.Ed25519PrivateKey:
    if not key_path.is_file():
        raise FileNotFoundError(
            f"Release private signing authority missing at {key_path}.\n"
            f"Note: The private key must reside OUTSIDE the runtime repository environment.\n"
            f"Provide via --key <path> or QF_RELEASE_KEY_PATH."
        )
    with open(key_path, "rb") as f:
        data = f.read()

    try:
        return serialization.load_pem_private_key(data, password=None)
    except Exception:
        # Fallback to raw 32-byte Ed25519 seed if raw
        if len(data) == 32:
            return ed25519.Ed25519PrivateKey.from_private_bytes(data)
        raise ValueError(f"Unable to parse Ed25519 private key from {key_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="QuantumFlex Verifier Manifest Signer")
    parser.add_argument(
        "--key",
        default=os.environ.get(
            "QF_RELEASE_KEY_PATH",
            str(Path.home() / ".config/quantumflex/keys/qf_release_ed25519.pem")
        ),
        help="Path to external Ed25519 private release key"
    )
    parser.add_argument(
        "--output",
        default=str(REPO_ROOT / "release" / "VERIFIER_MANIFEST.json"),
        help="Destination path for signed manifest JSON"
    )
    parser.add_argument(
        "--pubkey",
        default=str(DEFAULT_PUBLIC_KEY_PATH),
        help="Path to public key pin for self-check"
    )

    args = parser.parse_args()

    priv_path = Path(args.key)
    out_path = Path(args.output)
    pub_path = Path(args.pubkey)

    print(f"[*] Building unsigned verifier manifest from {REPO_ROOT}...")
    manifest = build_verifier_manifest(repo_root=REPO_ROOT)
    print(f"    - H_source:    {manifest.h_source}")
    print(f"    - H_lockfile:  {manifest.h_lockfile}")
    print(f"    - H_runtime:   {manifest.h_runtime}")
    print(f"    - H_config:    {manifest.h_config}")
    print(f"    - H_env:       {manifest.h_env}")
    print(f"    - H_testsuite: {manifest.h_testsuite}")
    print(f"    - Composite:   {manifest.composite_digest}")

    print(f"[*] Loading release signing key from {priv_path}...")
    signing_key = load_private_key(priv_path)

    print(f"[*] Signing composite digest using Ed25519...")
    signed_manifest = sign_verifier_manifest(manifest, signing_key)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(signed_manifest.to_json())
    print(f"[+] Saved signed verifier manifest to: {out_path}")

    # Self-verification check
    print(f"[*] Executing self-verification against pinned pubkey {pub_path}...")
    is_valid, reason, dim_results = verify_runtime_operator(
        signed_manifest,
        repo_root=REPO_ROOT,
        public_key=pub_path
    )

    if not is_valid:
        print(f"[!] SELF-VERIFICATION FAILED: {reason}", file=sys.stderr)
        return 1

    print(f"[✓] Verifier manifest generated and cryptographically verified: {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

