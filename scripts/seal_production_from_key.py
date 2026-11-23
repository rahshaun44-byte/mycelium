#!/usr/bin/env python3
"""Seal QF-PRODUCTION-01 with the release key from wherever it lives (normally the qfvault USB).

`qf_production_01_ceremony.py --seal` reads the key only from
~/.config/quantumflex/keys/qf_release_ed25519.pem, which no longer exists since the key
moved offline (2026-11-23). This runs the same seal code with an explicit key path:

    ./venv/bin/python3 scripts/seal_production_from_key.py \\
        /run/media/quant/qfvault/yoga-home/.config/quantumflex/keys/qf_release_ed25519.pem

Order: the key must match the pinned public key, then seal, then verify the seal.
Run it only after the provenance manifest is signed and the libexec gate says TRUSTED.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization

PINNED_PUB = Path.home() / ".local/libexec/quantumflex/release_signing_key.pub"


def raw_public(pub) -> bytes:
    return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def main() -> int:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    key_path = Path(sys.argv[1]).expanduser().resolve()
    if not key_path.is_file():
        sys.exit(f"[STOP] key not found: {key_path} (is the qfvault stick unlocked?)")

    priv = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    pinned = serialization.load_pem_public_key(PINNED_PUB.read_bytes())
    if raw_public(priv.public_key()) != raw_public(pinned):
        sys.exit(f"[STOP] {key_path} does not match the pinned key {PINNED_PUB}")
    print("[+] key matches the pinned release key")

    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo))
    spec = importlib.util.spec_from_file_location("qf_ceremony", repo / "scripts" / "qf_production_01_ceremony.py")
    ceremony = importlib.util.module_from_spec(spec)
    sys.modules["qf_ceremony"] = ceremony
    spec.loader.exec_module(ceremony)

    manifest = ceremony.seal_production_manifest(private_key_path=key_path)
    inv = manifest["artifact_inventory"]
    print(f"[+] sealed={manifest.get('sealed')} artifacts={inv['artifact_count']} "
          f"merkle={inv['merkle_root_sha256'][:16]}... -> {ceremony.MANIFEST_PATH}")

    ok, msg = ceremony.verify_existing_seal()
    print(f"[{'+' if ok else '!'}] verify: {msg}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
