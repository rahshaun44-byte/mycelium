#!/usr/bin/env python3
# scripts/assurance/qf_a7_live_mutation_guard.py
import hashlib
import json
import sys
import subprocess
from pathlib import Path

MANIFEST_PATH = Path("/home/quant/mycelium/docs/assurance/PINNED_RUNTIME_MANIFEST.json")

def sha256_file(filepath: Path) -> str:
    h = hashlib.sha256()
    with filepath.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

def verify_runtime_integrity() -> int:
    if not MANIFEST_PATH.exists():
        print("[!] FATAL: Pinned runtime manifest missing -> FAIL-CLOSED", file=sys.stderr)
        return 1

    manifest = json.loads(MANIFEST_PATH.read_text())
    for rel_path, expected_hash in manifest.get("tracked_files", {}).items():
        target = Path(rel_path)
        if not target.exists():
            print(f"[!] TAMPER BREACH: Missing tracked file {rel_path}", file=sys.stderr)
            return 1
        actual_hash = sha256_file(target)
        if actual_hash != expected_hash:
            print(
                f"[!] TAMPER BREACH DETECTED on {rel_path}: "
                f"expected {expected_hash[:12]}... found {actual_hash[:12]}...",
                file=sys.stderr,
            )
            return 1

    print("[+] QF-A7 Live Mutation Guard: PASS (All runtime digests byte-accurate)")
    return 0

if __name__ == "__main__":
    sys.exit(verify_runtime_integrity())
