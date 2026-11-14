#!/usr/bin/env python3
"""
scripts/assurance/qf_a8_live_mutation_guard.py
QuantumFlex QF-A8: Adversarially-Harden Runtime Mutation Guard.

Enforces:
1. Pinned manifest integrity via Ed25519 digital signature validation against
   pinned release_signing_key.pub before trusting any hash baseline.
2. Byte-level SHA-256 verification.
3. File permission mode and size validation.
4. Symlink replacement detection (anti-symlink TOCTOU).
5. Missing file detection (fail-closed).
6. Persistent append-only alert logging to ~/.local/state/quantum-flex-mycelium/mutation_alerts.jsonl.
7. Non-destructive fail-closed operation (never silently regenerates baseline).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import ed25519

DEFAULT_MANIFEST_PATH = Path("/home/quant/mycelium/docs/assurance/PINNED_RUNTIME_MANIFEST.json")
DEFAULT_SIG_PATH = Path("/home/quant/mycelium/docs/assurance/PINNED_RUNTIME_MANIFEST.sig")
DEFAULT_KEY_PATH = Path("/home/quant/.local/libexec/quantumflex/release_signing_key.pub")
ALERT_LOG_PATH = Path(os.path.expanduser("~/.local/state/quantum-flex-mycelium/mutation_alerts.jsonl"))


def sha256_file(filepath: Path) -> str:
    h = hashlib.sha256()
    with filepath.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_ed25519_pubkey(key_path: Path) -> ed25519.Ed25519PublicKey:
    data = key_path.read_bytes()
    if b"BEGIN PUBLIC KEY" in data:
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        key = load_pem_public_key(data)
        if not isinstance(key, ed25519.Ed25519PublicKey):
            raise ValueError(f"Key in {key_path} is not an Ed25519 public key")
        return key
    elif len(data) == 32:
        return ed25519.Ed25519PublicKey.from_public_bytes(data)
    else:
        raise ValueError(f"Unrecognized public key format in {key_path}")


def verify_manifest_signature(manifest_path: Path, sig_path: Path, key_path: Path) -> bool:
    if not manifest_path.exists():
        print(f"[!] FATAL: Manifest missing: {manifest_path}", file=sys.stderr)
        return False
    if not sig_path.exists():
        print(f"[!] FATAL: Manifest signature missing: {sig_path} -> FAIL-CLOSED", file=sys.stderr)
        return False
    if not key_path.exists():
        print(f"[!] FATAL: Trust anchor public key missing: {key_path} -> FAIL-CLOSED", file=sys.stderr)
        return False

    try:
        pubkey = load_ed25519_pubkey(key_path)
        manifest_bytes = manifest_path.read_bytes()
        sig_raw = sig_path.read_text(encoding="utf-8")
        
        sig_bytes = None
        for line in sig_raw.splitlines():
            if line.startswith("SIGNATURE_B64="):
                sig_bytes = base64.b64decode(line.split("=", 1)[1].strip())
                break
        if not sig_bytes:
            # Fallback to direct raw base64 or raw bytes
            try:
                sig_bytes = base64.b64decode(sig_raw.strip())
            except Exception:
                sig_bytes = sig_path.read_bytes()

        if len(sig_bytes) != 64:
            print(f"[!] Signature length invalid ({len(sig_bytes)} bytes)", file=sys.stderr)
            return False

        pubkey.verify(sig_bytes, manifest_bytes)
        return True
    except Exception as exc:
        print(f"[!] Manifest signature verification failed: {exc}", file=sys.stderr)
        return False


def log_alert(alert_type: str, path: str, expected: str | int | None, actual: str | int | None, details: str):
    ALERT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    alert = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "alert_type": alert_type,
        "target_path": str(path),
        "expected": expected,
        "actual": actual,
        "details": details,
    }
    with ALERT_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(alert) + "\n")


def verify_runtime_guard(
    manifest_path: Path = DEFAULT_MANIFEST_PATH,
    sig_path: Path = DEFAULT_SIG_PATH,
    key_path: Path = DEFAULT_KEY_PATH,
    enforce_signature: bool = True,
) -> int:
    # 1. Pinned manifest cryptographic validation
    if enforce_signature:
        if not verify_manifest_signature(manifest_path, sig_path, key_path):
            log_alert("MANIFEST_SIGNATURE_INVALID", str(manifest_path), "VALID_ED25519", "INVALID", "Fail-closed manifest rejection")
            print("[!] TAMPER BREACH: Pinned manifest signature invalid -> FAIL-CLOSED", file=sys.stderr)
            return 1
    elif not manifest_path.exists():
        print(f"[!] Manifest missing: {manifest_path}", file=sys.stderr)
        return 1

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        log_alert("MANIFEST_CORRUPT", str(manifest_path), "VALID_JSON", str(exc), "Manifest failed JSON parse")
        print(f"[!] TAMPER BREACH: Corrupt manifest: {exc}", file=sys.stderr)
        return 1

    tracked = manifest.get("tracked_files", {})
    if not tracked:
        log_alert("MANIFEST_EMPTY", str(manifest_path), ">0 files", "0 files", "Manifest contains zero tracked files")
        print("[!] TAMPER BREACH: Empty tracked files list -> FAIL-CLOSED", file=sys.stderr)
        return 1

    breaches = 0
    for target_str, spec in tracked.items():
        target = Path(target_str)
        
        # Unpack spec: string (hash only) or dict (hash, mode, size)
        if isinstance(spec, str):
            expected_hash = spec
            expected_mode = None
            expected_size = None
        elif isinstance(spec, dict):
            expected_hash = spec.get("sha256")
            expected_mode = spec.get("mode")
            expected_size = spec.get("size")
        else:
            breaches += 1
            log_alert("SPEC_INVALID", target_str, "str or dict", type(spec).__name__, "Invalid track spec")
            continue

        # Check existence
        if not target.exists():
            breaches += 1
            log_alert("FILE_MISSING", target_str, expected_hash, "FILE_NOT_FOUND", "Tracked target does not exist")
            print(f"[!] TAMPER BREACH: Missing file {target_str}", file=sys.stderr)
            continue

        # Check for symlink substitution
        if target.is_symlink():
            breaches += 1
            log_alert("SYMLINK_DISALLOWED", target_str, "REGULAR_FILE", "SYMLINK", "Tracked file was replaced with symlink")
            print(f"[!] TAMPER BREACH: Symlink detected for {target_str}", file=sys.stderr)
            continue

        st = target.stat()

        # Check size if specified
        if expected_size is not None and st.st_size != expected_size:
            breaches += 1
            log_alert("SIZE_MISMATCH", target_str, expected_size, st.st_size, "File size mismatch")
            print(f"[!] TAMPER BREACH: Size mismatch on {target_str}: expected {expected_size}, got {st.st_size}", file=sys.stderr)
            continue

        # Check mode if specified (permissions)
        if expected_mode is not None:
            actual_mode = oct(stat.S_IMODE(st.st_mode))
            if actual_mode != expected_mode:
                breaches += 1
                log_alert("MODE_MISMATCH", target_str, expected_mode, actual_mode, "Permission mode mismatch")
                print(f"[!] TAMPER BREACH: Mode mismatch on {target_str}: expected {expected_mode}, got {actual_mode}", file=sys.stderr)
                continue

        # Check SHA-256 hash
        actual_hash = sha256_file(target)
        if actual_hash != expected_hash:
            breaches += 1
            log_alert("HASH_MISMATCH", target_str, expected_hash, actual_hash, "Byte hash drift detected")
            print(f"[!] TAMPER BREACH: Hash mismatch on {target_str}: expected {expected_hash[:12]}..., got {actual_hash[:12]}...", file=sys.stderr)
            continue

    if breaches > 0:
        print(f"[!] QF-A8 Runtime Guard FAILED: {breaches} breach(es) detected -> FAIL-CLOSED", file=sys.stderr)
        return 1

    print(f"[+] QF-A8 Runtime Guard: PASS ({len(tracked)} runtime targets verified byte-accurate & tamper-free)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="QuantumFlex QF-A8 Live Runtime Mutation Guard")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH, help="Path to PINNED_RUNTIME_MANIFEST.json")
    parser.add_argument("--sig", type=Path, default=DEFAULT_SIG_PATH, help="Path to PINNED_RUNTIME_MANIFEST.sig")
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY_PATH, help="Path to release_signing_key.pub")
    parser.add_argument("--no-sig-verify", action="store_true", help="Bypass signature verification (test harness only)")
    args = parser.parse_args()

    return verify_runtime_guard(
        manifest_path=args.manifest,
        sig_path=args.sig,
        key_path=args.key,
        enforce_signature=not args.no_sig_verify,
    )


if __name__ == "__main__":
    sys.exit(main())
