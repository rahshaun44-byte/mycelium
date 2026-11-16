#!/usr/bin/env sh
# ═════════════════════════════════════════════════════════════════════
# QuantumFlex Standalone RFC 6962 Merkle Inclusion Verifier (POSIX)
# ═════════════════════════════════════════════════════════════════════
# Zero-dependency verification of an artifact against a .qfproof.json
# bundle without requiring QuantumFlex daemons or dependencies.
#
# Usage:
#   tools/standalone_merkle_verifier.sh <artifact_file> <proof_bundle.json>
# ═════════════════════════════════════════════════════════════════════

set -eu

if [ "$#" -lt 2 ]; then
    echo "Usage: $0 <artifact_file> <proof_bundle.json>" >&2
    exit 2
fi

ARTIFACT_FILE="$1"
PROOF_FILE="$2"

if [ ! -f "$ARTIFACT_FILE" ]; then
    echo "[-] Error: Artifact file '$ARTIFACT_FILE' not found." >&2
    exit 1
fi

if [ ! -f "$PROOF_FILE" ]; then
    echo "[-] Error: Proof bundle '$PROOF_FILE' not found." >&2
    exit 1
fi

echo "═════════════════════════════════════════════════════════════════"
echo "  QUANTUMFLEX ZERO-DEPENDENCY RFC 6962 MERKLE PROOF VERIFIER"
echo "═════════════════════════════════════════════════════════════════"

# Use python3 (available on virtually all modern systems) for zero-dependency hermetic verification
python3 - "$ARTIFACT_FILE" "$PROOF_FILE" << 'EOF'
import hashlib
import json
import sys
from pathlib import Path

art_path = Path(sys.argv[1])
proof_path = Path(sys.argv[2])

with open(proof_path, "r", encoding="utf-8") as f:
    proof = json.load(f)

target_info = proof.get("target_artifact", {})
mv = proof.get("merkle_verification", {})

rel_path = target_info.get("relative_path")
expected_sha = target_info.get("sha256")
expected_root = mv.get("merkle_root")
audit_path = mv.get("audit_path", [])

raw_bytes = art_path.read_bytes()
computed_sha = hashlib.sha256(raw_bytes).hexdigest()

if computed_sha.lower() != expected_sha.lower():
    print(f"[-] SHA-256 MISMATCH for {art_path}")
    print(f"    On disk:  {computed_sha}")
    print(f"    In proof: {expected_sha}")
    sys.exit(1)

# RFC 6962 leaf hashing: SHA256(0x00 || canonical_leaf)
canonical_leaf = f"{rel_path}:{computed_sha}".encode("utf-8")
current_hash = hashlib.sha256(b"\x00" + canonical_leaf).digest()

# Traverse audit path: SHA256(0x01 || left || right)
for step in audit_path:
    sibling = bytes.fromhex(step["hash"])
    if step["position"] == "left":
        current_hash = hashlib.sha256(b"\x01" + sibling + current_hash).digest()
    else:
        current_hash = hashlib.sha256(b"\x01" + current_hash + sibling).digest()

computed_root = current_hash.hex()
if computed_root.lower() == expected_root.lower():
    print(f"[+] AUDIT SUCCESS: Inclusion proof cryptographically verified!")
    print(f"    Artifact:    {rel_path}")
    print(f"    SHA-256:     {computed_sha}")
    print(f"    Merkle Root: {computed_root}")
    print(f"    Proof Depth: {len(audit_path)} steps (Tree Size: {mv.get('tree_size')})")
    sys.exit(0)
else:
    print(f"[-] ROOT MISMATCH!")
    print(f"    Computed: {computed_root}")
    print(f"    Expected: {expected_root}")
    sys.exit(1)
EOF
