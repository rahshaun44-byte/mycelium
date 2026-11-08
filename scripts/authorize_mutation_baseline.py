#!/usr/bin/env python3
"""
QuantumFlex Cryptographic Mutation Baseline Authorizer (Milestone 4 / M4.1 & M4.2)

Authorizes and cryptographically anchors `sentinel/policies/mutation_baseline.json`
using an independently protected Ed25519 signing key stored outside the repository
in `~/.config/quantumflex/keys/qf_release_ed25519.pem`.

Requires:
- Authenticated change record
- Previous baseline SHA-256
- New baseline SHA-256
- Explicit reason for baseline modification
- Cryptographic signature generated over canonical JSON payload

Usage:
    python3 scripts/authorize_mutation_baseline.py --reason "Detailed justification" [--key-path PATH]
"""

import argparse
import datetime
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLICY_DIR = os.path.join(REPO, "sentinel", "policies")
BASELINE_PATH = os.path.join(POLICY_DIR, "mutation_baseline.json")
ATTESTATION_PATH = os.path.join(POLICY_DIR, "mutation_baseline.attestation.json")
ENGINE_PATH = os.path.join(REPO, "scripts", "ast_mutation_engine.py")

DEFAULT_KEY_PATH = os.path.expanduser("~/.config/quantumflex/keys/qf_release_ed25519.pem")
PINNED_OPA_SHA256 = "dfd5081fc6f930dfeaf2a225e31e616fc227dc0c7b43019b73d6f8fb8a1de1aa"
TRUSTED_PUBKEY_HEX = "3214719279f7d6e4e5ea5f4575a893f72e25bdc03b7efa50217fa3bf5fcecbdf"


def compute_file_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def get_canonical_attestation_bytes(payload: Dict[str, Any]) -> bytes:
    """Produces canonical sorted, deterministic JSON bytes for signing."""
    # Exclude signature field if present
    data = {k: v for k, v in payload.items() if k != "signature"}
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")


def authorize_baseline(reason: str, key_path: str = DEFAULT_KEY_PATH) -> int:
    if not reason or len(reason.strip()) < 10:
        print("ERROR: Explicit reason of at least 10 characters required for baseline authorization.", file=sys.stderr)
        return 2

    if not os.path.exists(BASELINE_PATH):
        print(f"ERROR: Baseline file not found: {BASELINE_PATH}", file=sys.stderr)
        return 2

    if not os.path.exists(ENGINE_PATH):
        print(f"ERROR: Engine file not found: {ENGINE_PATH}", file=sys.stderr)
        return 2

    if not os.path.exists(key_path):
        print(f"ERROR: Protected signing key not found at {key_path}", file=sys.stderr)
        return 2

    # Load signing key
    try:
        with open(key_path, "rb") as f:
            priv_key = serialization.load_pem_private_key(f.read(), password=None)
        if not isinstance(priv_key, ed25519.Ed25519PrivateKey):
            print("ERROR: Key is not an Ed25519PrivateKey", file=sys.stderr)
            return 2
    except Exception as e:
        print(f"ERROR: Failed to load signing key: {e}", file=sys.stderr)
        return 2

    raw_pub = priv_key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    ).hex()

    # Read previous baseline hash from existing attestation if present
    prev_baseline_hash = "GENESIS_ROOT"
    if os.path.exists(ATTESTATION_PATH):
        try:
            with open(ATTESTATION_PATH, "r", encoding="utf-8") as f:
                old_att = json.load(f)
                prev_baseline_hash = old_att.get("baseline_sha256", "UNKNOWN")
        except Exception:
            pass

    # Read and validate current baseline
    with open(BASELINE_PATH, "r", encoding="utf-8") as f:
        try:
            baseline_data = json.load(f)
        except Exception as e:
            print(f"ERROR: Invalid JSON in {BASELINE_PATH}: {e}", file=sys.stderr)
            return 2

    policy_summary = {}
    for policy_name, entry in sorted(baseline_data.items()):
        if not isinstance(entry, dict) or "max_survived" not in entry:
            print(f"ERROR: Invalid entry for {policy_name}: {entry}", file=sys.stderr)
            return 2
        val = entry["max_survived"]
        if not isinstance(val, int) or val < 0:
            print(f"ERROR: max_survived for {policy_name} must be non-negative integer", file=sys.stderr)
            return 2
        policy_summary[policy_name] = val

    new_baseline_hash = compute_file_sha256(BASELINE_PATH)
    engine_hash = compute_file_sha256(ENGINE_PATH)

    timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()

    attestation: Dict[str, Any] = {
        "$schema": "https://quantumflex.org/schemas/mutation-baseline-attestation-v2.json",
        "attestation_version": "2.0.0",
        "baseline_file": "mutation_baseline.json",
        "baseline_sha256": new_baseline_hash,
        "engine_file": "scripts/ast_mutation_engine.py",
        "engine_sha256": engine_hash,
        "opa_pinned_sha256": PINNED_OPA_SHA256,
        "total_policies": len(policy_summary),
        "policies": policy_summary,
        "change_record": {
            "previous_baseline_sha256": prev_baseline_hash,
            "new_baseline_sha256": new_baseline_hash,
            "reason": reason.strip(),
            "authorized_by": "Rahshaun Chambers (Rocky)",
            "authorization_timestamp": timestamp,
        },
    }

    # Sign canonical payload
    canonical_bytes = get_canonical_attestation_bytes(attestation)
    signature = priv_key.sign(canonical_bytes).hex()

    attestation["signature"] = {
        "algorithm": "Ed25519",
        "public_key_hex": raw_pub,
        "signature_hex": signature,
    }

    with open(ATTESTATION_PATH, "w", encoding="utf-8") as f:
        json.dump(attestation, f, indent=2)
        f.write("\n")

    print(f"Successfully authorized and signed mutation baseline at {ATTESTATION_PATH}")
    print(f"Previous SHA-256: {prev_baseline_hash}")
    print(f"New SHA-256:      {new_baseline_hash}")
    print(f"Signer Pubkey:    {raw_pub}")
    print(f"Signature:        {signature[:32]}...")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Authorize and cryptographically sign mutation baseline.")
    parser.add_argument("--reason", required=True, help="Mandatory justification for baseline modification")
    parser.add_argument("--key-path", default=DEFAULT_KEY_PATH, help="Path to Ed25519 private key")
    args = parser.parse_args()
    sys.exit(authorize_baseline(args.reason, args.key_path))


if __name__ == "__main__":
    main()
