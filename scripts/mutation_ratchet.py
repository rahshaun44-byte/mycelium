#!/usr/bin/env python3
"""
Rego mutation ratchet for CI.

Runs scripts/ast_mutation_engine.py on every policy listed in
sentinel/policies/mutation_baseline.json and fails if any policy's surviving-mutant
count rises above its committed baseline, or if the engine faults. A count below
baseline passes and asks for the baseline to be lowered, so gains can be locked in.

Exit codes: 0 = no policy regressed, 1 = regression or engine fault.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from typing import Any, Dict, Optional, Tuple

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLICY_DIR = os.path.join(REPO, "sentinel", "policies")
BASELINE_PATH = os.path.join(POLICY_DIR, "mutation_baseline.json")
ATTESTATION_PATH = os.path.join(POLICY_DIR, "mutation_baseline.attestation.json")
ENGINE = os.path.join(REPO, "scripts", "ast_mutation_engine.py")

TRUSTED_RELEASE_PUBKEY_HEX = "3214719279f7d6e4e5ea5f4575a893f72e25bdc03b7efa50217fa3bf5fcecbdf"
REVOCATIONS_PATH = os.path.expanduser("~/.config/quantumflex/devices/revocations.json")


def compute_file_sha256(filepath: str) -> Optional[str]:
    if not filepath or not os.path.exists(filepath):
        return None
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def get_canonical_attestation_bytes(payload: Dict[str, Any]) -> bytes:
    """Produces canonical sorted, deterministic JSON bytes for signature checking."""
    data = {k: v for k, v in payload.items() if k != "signature"}
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")


def is_signing_key_revoked(pubkey_hex: str) -> bool:
    if not os.path.exists(REVOCATIONS_PATH):
        return False
    try:
        with open(REVOCATIONS_PATH, "r", encoding="utf-8") as f:
            rev_data = json.load(f)
            return (
                pubkey_hex in rev_data.get("revoked_keys", [])
                or pubkey_hex in rev_data.get("revoked_nodes", [])
            )
    except Exception:
        return False


def verify_baseline_integrity(
    baseline_path: str = BASELINE_PATH,
    attestation_path: str = ATTESTATION_PATH,
    engine_path: str = ENGINE,
    trusted_pubkey_hex: str = TRUSTED_RELEASE_PUBKEY_HEX,
) -> Tuple[bool, Optional[str]]:
    """
    Verifies that mutation_baseline.json and ast_mutation_engine.py match
    their cryptographically signed attestation record anchored by hardware/trusted release key.
    """
    if not os.path.exists(baseline_path):
        return False, f"Baseline file missing: {baseline_path}"
    if not os.path.exists(attestation_path):
        return False, f"Baseline attestation missing: {attestation_path}"
    if not os.path.exists(engine_path):
        return False, f"AST mutation engine missing: {engine_path}"

    try:
        with open(attestation_path, "r", encoding="utf-8") as f:
            att = json.load(f)
    except Exception as e:
        return False, f"Corrupted baseline attestation JSON: {e}"

    # 1. Cryptographic Signature Verification (M4.2)
    sig_block = att.get("signature")
    if not sig_block or not isinstance(sig_block, dict):
        return False, "SIGNATURE_MISSING: Baseline attestation lacks required cryptographic signature."

    signer_pub_hex = sig_block.get("public_key_hex")
    sig_hex = sig_block.get("signature_hex")

    if not signer_pub_hex or not sig_hex:
        return False, "SIGNATURE_MALFORMED: Missing public_key_hex or signature_hex in attestation."

    if signer_pub_hex != trusted_pubkey_hex:
        return False, (
            f"UNAUTHORIZED_SIGNER: Attestation signed by untrusted key {signer_pub_hex} "
            f"(expected trusted root {trusted_pubkey_hex})."
        )

    if is_signing_key_revoked(signer_pub_hex):
        return False, f"REVOKED_SIGNER: Signing key {signer_pub_hex} is listed in revocation registry."

    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except ImportError as exc:
        return False, f"CRYPTO_DEPENDENCY_MISSING: Required cryptography library not installed ({exc})."

    try:
        pub_key = ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(signer_pub_hex))
        canonical_bytes = get_canonical_attestation_bytes(att)
        pub_key.verify(bytes.fromhex(sig_hex), canonical_bytes)
    except (InvalidSignature, Exception) as exc:
        return False, f"SIGNATURE_INVALID: Cryptographic verification failed ({exc})."

    # 2. File Hashes Verification
    actual_baseline_hash = compute_file_sha256(baseline_path)
    if actual_baseline_hash != att.get("baseline_sha256"):
        return False, (
            f"BASELINE_INTEGRITY_VIOLATION: mutation_baseline.json digest {actual_baseline_hash} "
            f"does not match authorized attestation {att.get('baseline_sha256')}."
        )

    actual_engine_hash = compute_file_sha256(engine_path)
    if actual_engine_hash != att.get("engine_sha256"):
        return False, (
            f"ENGINE_INTEGRITY_VIOLATION: ast_mutation_engine.py digest {actual_engine_hash} "
            f"does not match authorized attestation {att.get('engine_sha256')}."
        )

    # 3. Policy Map Cross-Check
    try:
        with open(baseline_path, "r", encoding="utf-8") as f:
            baseline_data = json.load(f)
    except Exception as e:
        return False, f"Corrupted mutation_baseline.json: {e}"

    att_policies = att.get("policies", {})
    for policy, entry in baseline_data.items():
        if policy not in att_policies:
            return False, f"POLICY_INJECTION_VIOLATION: {policy} in baseline is not in attestation"
        if entry.get("max_survived") != att_policies[policy]:
            return False, (
                f"BASELINE_TAMPER_VIOLATION: {policy} max_survived={entry.get('max_survived')} "
                f"does not match authorized attestation {att_policies[policy]}"
            )

    return True, None


def evaluate(policy: str, max_survived: int, report: Dict[str, Any]) -> Tuple[bool, str]:
    """Judges one engine report against its baseline. Returns (passed, message)."""
    if report.get("status") == "FAULT":
        return False, f"FAIL {policy}: engine fault: {report.get('fault_reason')}"
    survived = report["stats"]["survived"]
    killed = report["stats"]["killed"]
    if survived > max_survived:
        return False, f"FAIL {policy}: {survived} survivors exceeds baseline {max_survived} ({killed} killed)"
    if survived < max_survived:
        return True, (
            f"PASS {policy}: {survived} survivors, below baseline {max_survived}; "
            f"lower max_survived to {survived} in mutation_baseline.json to lock this in"
        )
    return True, f"PASS {policy}: {survived} survivors (baseline {max_survived}, {killed} killed)"


def run_engine(policy: str) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "report.json")
        subprocess.run(
            [sys.executable, ENGINE, os.path.join(POLICY_DIR, policy), "--json-out", out],
            capture_output=True,
            text=True,
        )
        if not os.path.exists(out):
            return {"status": "FAULT", "fault_reason": "engine wrote no report"}
        with open(out, encoding="utf-8") as f:
            return json.load(f)


def main() -> int:
    if os.environ.get("ALLOW_UNATTESTED_BASELINE") != "1":
        ok, err = verify_baseline_integrity()
        if not ok:
            print(f"CRITICAL_INTEGRITY_FAULT: {err}", file=sys.stderr)
            return 2

    with open(BASELINE_PATH, encoding="utf-8") as f:
        baseline = json.load(f)
    all_ok = True
    for policy, entry in sorted(baseline.items()):
        ok, message = evaluate(policy, entry["max_survived"], run_engine(policy))
        print(message)
        all_ok = all_ok and ok
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
