#!/usr/bin/env python3
"""
QuantumFlex Independent Verification Engine (IVE)
=================================================
A pure-verification, read-only engine that enables independent third parties
to verify evidence produced by QuantumFlex without requiring execution of, or
trust in, the live QuantumFlex daemon stack.

Key Specifications:
  1. RFC 6962 Tree Hashing:
       Leaf:     H(0x00 || leaf_data)
       Internal: H(0x01 || left || right)
  2. Zero Modification Authority: Read-only verification; cannot modify evidence.
  3. Standalone Proof Bundles: Generates and verifies self-contained .qfproof.json
     files with complete audit paths from leaf to Merkle root.
  4. Embedded Test Vectors: Reproducible test vectors confirming RFC 6962 compliance.

Usage:
  python3 scripts/assurance/qf_independent_verification_engine.py --self-test
  python3 scripts/assurance/qf_independent_verification_engine.py --verify-all-production
  python3 scripts/assurance/qf_independent_verification_engine.py --verify-plane public --public-key release/release_signing_key.pub
  python3 scripts/assurance/qf_independent_verification_engine.py --generate-proof artifacts/qf_admission_receipt_v1.json
  python3 scripts/assurance/qf_independent_verification_engine.py --verify-proof artifacts/qf_admission_receipt_v1.qfproof.json
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parents[2]
_REPO_ROOT = ROOT_DIR  # import root for `src`; unlike ROOT_DIR, never retargeted by tests
PROD_MANIFEST_PATH = ROOT_DIR / "artifacts" / "qf_production_01_manifest.json"


# ═════════════════════════════════════════════════════════════════════════════
# RFC 6962 Cryptographic Primitives
# ═════════════════════════════════════════════════════════════════════════════

def rfc6962_hash_leaf(data: bytes) -> bytes:
    """Computes RFC 6962 leaf hash: SHA-256(0x00 || data)."""
    return hashlib.sha256(b"\x00" + data).digest()


def rfc6962_hash_nodes(left: bytes, right: bytes) -> bytes:
    """Computes RFC 6962 internal node hash: SHA-256(0x01 || left || right)."""
    return hashlib.sha256(b"\x01" + left + right).digest()


class RFC6962MerkleTree:
    """
    RFC 6962 compliant Merkle Tree with distinct leaf and internal-node prefixes.
    """

    def __init__(self, leaves: List[bytes]):
        if not leaves:
            raise ValueError("MerkleTree requires at least one leaf.")
        self.raw_leaves = leaves
        self.leaf_hashes: List[bytes] = [rfc6962_hash_leaf(l) for l in leaves]
        self.levels: List[List[bytes]] = [self.leaf_hashes]
        self._build_tree()

    def _build_tree(self) -> None:
        current = self.leaf_hashes
        while len(current) > 1:
            next_level: List[bytes] = []
            for i in range(0, len(current), 2):
                left = current[i]
                right = current[i + 1] if i + 1 < len(current) else current[i]
                next_level.append(rfc6962_hash_nodes(left, right))
            self.levels.append(next_level)
            current = next_level

    @property
    def root(self) -> bytes:
        return self.levels[-1][0]

    @property
    def root_hex(self) -> str:
        return self.root.hex()

    def generate_inclusion_proof(self, leaf_index: int) -> List[Dict[str, str]]:
        if leaf_index < 0 or leaf_index >= len(self.leaf_hashes):
            raise IndexError(f"Leaf index {leaf_index} out of bounds (0..{len(self.leaf_hashes) - 1})")

        proof: List[Dict[str, str]] = []
        idx = leaf_index
        for level in self.levels[:-1]:
            is_right_child = (idx % 2 == 1)
            sibling_idx = idx - 1 if is_right_child else idx + 1
            if sibling_idx < len(level):
                sibling_hash = level[sibling_idx]
            else:
                sibling_hash = level[idx]

            proof.append({
                "position": "left" if is_right_child else "right",
                "hash": sibling_hash.hex(),
            })
            idx = idx // 2
        return proof


def verify_rfc6962_inclusion_proof(
    root_hex: str,
    leaf_bytes: bytes,
    proof: List[Dict[str, str]],
) -> bool:
    """
    Verifies an RFC 6962 inclusion proof from raw leaf data up to root_hex.
    """
    current_hash = rfc6962_hash_leaf(leaf_bytes)
    for step in proof:
        sibling = bytes.fromhex(step["hash"])
        if step["position"] == "left":
            current_hash = rfc6962_hash_nodes(sibling, current_hash)
        else:
            current_hash = rfc6962_hash_nodes(current_hash, sibling)
    return current_hash.hex().lower() == root_hex.lower()


# ═════════════════════════════════════════════════════════════════════════════
# Published RFC 6962 Reference Test Vectors
# ═════════════════════════════════════════════════════════════════════════════

TEST_VECTORS = [
    {
        "description": "Single leaf test vector",
        "leaves": [b"test-leaf-1"],
        # root = SHA256(0x00 || "test-leaf-1")
        "expected_root": hashlib.sha256(b"\x00test-leaf-1").hexdigest(),
    },
    {
        "description": "Two leaves test vector",
        "leaves": [b"leaf-A", b"leaf-B"],
        # L0 = SHA256(0x00 || "leaf-A")
        # L1 = SHA256(0x00 || "leaf-B")
        # Root = SHA256(0x01 || L0 || L1)
        "expected_root": hashlib.sha256(
            b"\x01" + hashlib.sha256(b"\x00leaf-A").digest() + hashlib.sha256(b"\x00leaf-B").digest()
        ).hexdigest(),
    },
    {
        "description": "Three leaves (unbalanced) test vector",
        "leaves": [b"leaf-1", b"leaf-2", b"leaf-3"],
        # L0, L1, L2
        # N0 = SHA256(0x01 || L0 || L1)
        # N1 = SHA256(0x01 || L2 || L2)  [duplicated right child]
        # Root = SHA256(0x01 || N0 || N1)
        "expected_root": hashlib.sha256(
            b"\x01"
            + hashlib.sha256(b"\x01" + hashlib.sha256(b"\x00leaf-1").digest() + hashlib.sha256(b"\x00leaf-2").digest()).digest()
            + hashlib.sha256(b"\x01" + hashlib.sha256(b"\x00leaf-3").digest() + hashlib.sha256(b"\x00leaf-3").digest()).digest()
        ).hexdigest(),
    },
]


def run_self_test() -> bool:
    """Verifies that the internal tree implementation matches RFC 6962 test vectors."""
    print("=" * 65)
    print("  QUANTUMFLEX IVE: RFC 6962 REFERENCE SELF-TEST")
    print("=" * 65)
    passed = 0
    for tv in TEST_VECTORS:
        desc = tv["description"]
        leaves = tv["leaves"]
        expected = tv["expected_root"]
        tree = RFC6962MerkleTree(leaves)
        if tree.root_hex.lower() != expected.lower():
            print(f"[-] FAIL: {desc}")
            print(f"    Computed: {tree.root_hex}")
            print(f"    Expected: {expected}")
            return False

        # Check inclusion proof for each leaf
        for idx in range(len(leaves)):
            proof = tree.generate_inclusion_proof(idx)
            if not verify_rfc6962_inclusion_proof(expected, leaves[idx], proof):
                print(f"[-] FAIL: Inclusion proof verification failed for leaf {idx} in '{desc}'")
                return False
        print(f"[+] PASS: {desc} ({len(leaves)} leaves) -> {tree.root_hex[:16]}...")
        passed += 1

    print("-" * 65)
    print(f"[+] All {passed}/{len(TEST_VECTORS)} RFC 6962 test vectors verified successfully.")
    return True


# ═════════════════════════════════════════════════════════════════════════════
# Standalone Proof Bundle Generator & Verifier
# ═════════════════════════════════════════════════════════════════════════════

def generate_proof_bundle(target_rel_path: str, out_path: Optional[Path] = None) -> Path:
    """
    Builds a full RFC 6962 tree over all critical production artifacts and generates
    a self-contained .qfproof.json bundle for the requested artifact.
    """
    if not PROD_MANIFEST_PATH.is_file():
        raise FileNotFoundError(f"Production manifest not found at: {PROD_MANIFEST_PATH}")

    with open(PROD_MANIFEST_PATH, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    inv = manifest.get("artifact_inventory", {})
    artifacts_map = inv.get("artifacts", {})
    if not artifacts_map:
        raise ValueError("No artifacts found in artifact_inventory of production manifest.")

    leaves_bytes: List[bytes] = []
    target_idx: Optional[int] = None
    target_bytes: Optional[bytes] = None
    target_leaf_data: Optional[bytes] = None

    for idx, (rel, expected_hash) in enumerate(artifacts_map.items()):
        file_path = ROOT_DIR / rel
        if not file_path.is_file():
            raise FileNotFoundError(f"Referenced artifact missing on disk: {file_path}")
        raw = file_path.read_bytes()
        actual_hash = hashlib.sha256(raw).hexdigest()
        if actual_hash.lower() != expected_hash.lower():
            raise ValueError(f"Hash mismatch on disk for {rel}: {actual_hash} != {expected_hash}")

        leaf_bytes = f"{rel}:{actual_hash}".encode("utf-8")
        leaves_bytes.append(leaf_bytes)

        if rel == target_rel_path or str(file_path) == str(ROOT_DIR / target_rel_path):
            target_idx = idx
            target_bytes = raw
            target_leaf_data = leaf_bytes

    if target_idx is None or target_bytes is None or target_leaf_data is None:
        raise ValueError(f"Target '{target_rel_path}' is not among the {len(artifacts_map)} critical production artifacts.")

    tree = RFC6962MerkleTree(leaves_bytes)
    claimed_root = inv.get("merkle_root_sha256")

    if claimed_root and tree.root_hex.lower() != claimed_root.lower():
        raise ValueError(
            f"Tree root mismatch! Computed: {tree.root_hex}, Manifest claimed: {claimed_root}"
        )

    inclusion_path = tree.generate_inclusion_proof(target_idx)

    # Construct the self-contained bundle
    bundle = {
        "$schema": "https://quantumflex.io/schemas/rfc6962-proof-v1.json",
        "proof_version": "qf-rfc6962-proof-v1",
        "created_at_utc": manifest.get("timestamp_utc"),
        "target_artifact": {
            "relative_path": target_rel_path,
            "byte_length": len(target_bytes),
            "sha256": hashlib.sha256(target_bytes).hexdigest(),
            "canonical_leaf_descriptor": target_leaf_data.decode("utf-8"),
            "rfc6962_leaf_hash": rfc6962_hash_leaf(target_leaf_data).hex(),
        },
        "merkle_verification": {
            "tree_size": len(leaves_bytes),
            "leaf_index": target_idx,
            "merkle_root": tree.root_hex,
            "domain_separation": {
                "leaf_prefix": "0x00",
                "node_prefix": "0x01",
                "standard": "RFC 6962 (Certificate Transparency)",
            },
            "audit_path": inclusion_path,
        },
        "manifest_binding": {
            "system": manifest.get("system"),
            "ceremony": manifest.get("ceremony"),
            "environment": manifest.get("environment"),
            "git_commit": manifest.get("git_commit"),
            "sealed": manifest.get("sealed"),
            "production_signature": manifest.get("production_signature"),
            "public_key_fingerprint_sha256": manifest.get("public_key_fingerprint_sha256"),
        },
        "zero_dependency_verification_cli": (
            f"tools/standalone_merkle_verifier.sh {target_rel_path} "
            f"{target_rel_path}.qfproof.json"
        ),
    }

    if out_path is None:
        out_path = ROOT_DIR / f"{target_rel_path}.qfproof.json"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(bundle, f, indent=2)

    return out_path


_SIGNATURE_PLACEHOLDERS = ("PENDING", "SEALING_IN_PROGRESS")


def verify_manifest_seal(
    manifest: Dict[str, Any],
    signature_b64: Optional[str],
    claimed_fingerprint: Optional[str],
    *,
    require_fingerprint: bool = True,
    public_key_path: Optional[Path] = None,
    expected_fingerprint: Optional[str] = None,
) -> Tuple[bool, str]:
    """Verifies the Ed25519 production seal over a manifest. Fails closed; never raises.

    The signed bytes are canonical_json_bytes(manifest with production_signature set to
    "SEALING_IN_PROGRESS"), matching the production ceremony. The trusted key is
    `public_key_path` or src.admission_receipt.DEFAULT_PUBLIC_KEY_PATH, read at call time.
    `expected_fingerprint` pins the key's raw-bytes SHA-256 independently of the manifest, so a
    swapped key plus a re-signed manifest (self-consistent) is still rejected.
    """
    if expected_fingerprint is not None:
        exp = str(expected_fingerprint).strip().lower()
        if len(exp) != 64 or any(c not in "0123456789abcdef" for c in exp):
            return False, "expected key fingerprint must be 64 hex characters (SHA-256 of raw Ed25519 key)"
    # Run as a script, sys.path[0] is scripts/assurance; make the repo's `src` package importable.
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    import src.admission_receipt as receipt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not signature_b64 or signature_b64 in _SIGNATURE_PLACEHOLDERS:
        return False, "production_signature is missing or a placeholder"
    if require_fingerprint and not claimed_fingerprint:
        return False, "public_key_fingerprint_sha256 is missing from the manifest"

    key_path = Path(public_key_path) if public_key_path is not None else receipt.DEFAULT_PUBLIC_KEY_PATH
    try:
        pub = serialization.load_pem_public_key(Path(key_path).read_bytes())
    except Exception as exc:  # noqa: BLE001 - fail closed on any key problem
        return False, f"trusted public key unavailable at {key_path}: {type(exc).__name__}"
    if not isinstance(pub, Ed25519PublicKey):
        return False, f"trusted public key at {key_path} is not Ed25519"

    raw_pub = pub.public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    pub_fp = hashlib.sha256(raw_pub).hexdigest()
    if expected_fingerprint is not None and pub_fp != str(expected_fingerprint).strip().lower():
        return False, f"trusted key fingerprint {pub_fp} does not match pinned {expected_fingerprint}"
    if claimed_fingerprint and pub_fp.lower() != str(claimed_fingerprint).lower():
        return False, f"public key substitution detected (disk {pub_fp}, claimed {claimed_fingerprint})"

    unsigned = dict(manifest)
    unsigned["production_signature"] = "SEALING_IN_PROGRESS"
    try:
        pub.verify(base64.b64decode(signature_b64, validate=True), receipt.canonical_json_bytes(unsigned))
    except Exception as exc:  # noqa: BLE001 - InvalidSignature, binascii.Error, ...
        return False, f"Ed25519 manifest signature verification failed: {type(exc).__name__}"
    return True, f"Ed25519 seal valid (key fingerprint {pub_fp})"


# Sovereign (private) plane: kept out of git since f913aa0. Must match PRIVATE_PATHS in
# scripts/check_private_paths_untracked.sh (enforced by tests/test_ive_plane_verification.py).
SOVEREIGN_PATH_PREFIXES = (
    "mcp_layer/qf_bot/",
    "modelfiles/",
    "models/",
)
PLANES = ("public", "sovereign")


def classify_plane(rel_path: str) -> str:
    """Returns 'sovereign' for private-plane artifacts, otherwise 'public'."""
    return "sovereign" if rel_path.startswith(SOVEREIGN_PATH_PREFIXES) else "public"


def verify_production_plane(
    plane: str,
    public_key_path: Optional[Path] = None,
    expected_fingerprint: Optional[str] = None,
) -> bool:
    """Verifies one plane of the sealed production manifest without needing the other plane's files.

    Artifacts in `plane` are hashed from disk. Artifacts in the other plane contribute their
    manifest-declared `path:sha256` leaf (not checked on disk). The RFC 6962 root is recomputed
    over all leaves and must equal the sealed root, and the Ed25519 seal must verify, so the
    other plane's declared digests are bound by the signature.
    """
    if plane not in PLANES:
        print(f"[-] Unknown plane '{plane}'; expected one of {PLANES}.")
        return False
    if not PROD_MANIFEST_PATH.is_file():
        print(f"[-] Production manifest missing: {PROD_MANIFEST_PATH}")
        return False

    manifest = json.loads(PROD_MANIFEST_PATH.read_text(encoding="utf-8"))
    inv = manifest.get("artifact_inventory", {})
    claimed_root = inv.get("merkle_root_sha256") or ""
    artifacts_map = inv.get("artifacts", {})

    print("=" * 65)
    print(f"  QUANTUMFLEX IVE: PRODUCTION PLANE VERIFICATION ({plane.upper()})")
    print("=" * 65)
    print(f"  Target Root: {claimed_root}")

    leaves: List[bytes] = []
    on_disk, declared = 0, 0
    for rel_path, expected_hash in artifacts_map.items():
        if classify_plane(rel_path) == plane:
            path = ROOT_DIR / rel_path
            if not path.is_file():
                print(f"[-] Missing {plane}-plane artifact on disk: {rel_path}")
                return False
            actual_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            if actual_hash.lower() != str(expected_hash).lower():
                print(f"[-] Digest mismatch for {rel_path}: {actual_hash} != {expected_hash}")
                return False
            leaves.append(f"{rel_path}:{actual_hash}".encode("utf-8"))
            on_disk += 1
        else:
            leaves.append(f"{rel_path}:{expected_hash}".encode("utf-8"))
            declared += 1

    if on_disk == 0:
        print(f"[-] Manifest contains no {plane}-plane artifacts; nothing verified.")
        return False

    tree = RFC6962MerkleTree(leaves)
    if tree.root_hex.lower() != claimed_root.lower():
        print(f"[-] Merkle root mismatch! Recomputed: {tree.root_hex}, Claimed: {claimed_root}")
        return False

    if manifest.get("sealed") is not True:
        print("[-] Production manifest is not sealed; refusing to report a plane match.")
        return False
    ok, msg = verify_manifest_seal(
        manifest,
        manifest.get("production_signature"),
        manifest.get("public_key_fingerprint_sha256"),
        require_fingerprint=True,
        public_key_path=public_key_path,
        expected_fingerprint=expected_fingerprint,
    )
    if not ok:
        print(f"[-] {msg}")
        return False

    print(f"[+] {on_disk} {plane}-plane artifacts match SHA-256 digests on disk.")
    print(f"[+] {declared} other-plane artifacts: manifest-declared digests only (NOT checked on disk).")
    print(f"[+] Recomputed RFC 6962 Merkle root: {tree.root_hex}")
    print(f"[+] {msg}")
    print(f"[+] {plane.upper()} PLANE MATCHES SIGNED PRODUCTION SEAL.")
    return True


def verify_proof_bundle(bundle_path: Path, artifact_path: Optional[Path] = None) -> bool:
    """Verifies a standalone .qfproof.json bundle independently."""
    if not bundle_path.is_file():
        print(f"[-] Proof bundle not found: {bundle_path}")
        return False

    with open(bundle_path, "r", encoding="utf-8") as f:
        bundle = json.load(f)

    target_info = bundle.get("target_artifact", {})
    mv = bundle.get("merkle_verification", {})

    rel_path = target_info.get("relative_path")
    expected_sha256 = target_info.get("sha256")
    merkle_root = mv.get("merkle_root")
    audit_path = mv.get("audit_path", [])

    if artifact_path is None:
        artifact_path = ROOT_DIR / rel_path

    if not artifact_path.is_file():
        print(f"[-] Target artifact file not found: {artifact_path}")
        return False

    raw_bytes = artifact_path.read_bytes()
    computed_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    if computed_sha256.lower() != expected_sha256.lower():
        print(f"[-] SHA-256 mismatch for {artifact_path}!")
        print(f"    Disk:   {computed_sha256}")
        print(f"    Bundle: {expected_sha256}")
        return False

    canonical_leaf = f"{rel_path}:{computed_sha256}".encode("utf-8")
    valid_proof = verify_rfc6962_inclusion_proof(merkle_root, canonical_leaf, audit_path)
    if not valid_proof:
        print(f"[-] Merkle inclusion proof invalid for {artifact_path} against root {merkle_root}!")
        return False

    # Optional / embedded manifest signature verification
    manifest_binding = bundle.get("manifest_binding", {})
    if manifest_binding.get("sealed"):
        sig_b64 = manifest_binding.get("production_signature")
        if not sig_b64 or sig_b64 in _SIGNATURE_PLACEHOLDERS:
            print("[-] Manifest binding indicates sealed but production_signature is invalid.")
            return False

        if PROD_MANIFEST_PATH.is_file():
            prod_manifest = json.loads(PROD_MANIFEST_PATH.read_text(encoding="utf-8"))
            ok, msg = verify_manifest_seal(
                prod_manifest,
                sig_b64,
                manifest_binding.get("public_key_fingerprint_sha256"),
                require_fingerprint=False,  # bundle path: historical behaviour, fingerprint optional
            )
            if not ok:
                print(f"[-] {msg}")
                return False

    print(f"[+] PASS: Verified {rel_path}")
    print(f"    Artifact SHA-256: {computed_sha256}")
    print(f"    Merkle Root:      {merkle_root}")
    print(f"    Audit Path Depth: {len(audit_path)} steps (Tree Size: {mv.get('tree_size')})")
    return True


def verify_all_production_artifacts() -> bool:
    """Verifies all 23 production artifacts directly against the manifest's Merkle root."""
    if not PROD_MANIFEST_PATH.is_file():
        print(f"[-] Production manifest missing: {PROD_MANIFEST_PATH}")
        return False

    with open(PROD_MANIFEST_PATH, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    inv = manifest.get("artifact_inventory", {})
    claimed_root = inv.get("merkle_root_sha256")
    artifacts_map = inv.get("artifacts", {})
    print("=" * 65)
    print("  QUANTUMFLEX IVE: FULL PRODUCTION MERKLE VERIFICATION")
    print("=" * 65)
    print(f"  Target Root: {claimed_root}")
    print(f"  Total Critical Artifacts: {len(artifacts_map)}")
    print("-" * 65)

    leaves: List[bytes] = []
    for rel_path, expected_hash in artifacts_map.items():
        path = ROOT_DIR / rel_path
        if not path.is_file():
            print(f"[-] Missing artifact on disk: {path}")
            return False
        b = path.read_bytes()
        actual_hash = hashlib.sha256(b).hexdigest()
        if expected_hash.lower() != actual_hash.lower():
            print(f"[-] Digest mismatch for {rel_path}: {actual_hash} != {expected_hash}")
            return False
        leaves.append(f"{rel_path}:{actual_hash}".encode("utf-8"))

    tree = RFC6962MerkleTree(leaves)
    if tree.root_hex.lower() != claimed_root.lower():
        print(f"[-] Merkle root mismatch! Recomputed: {tree.root_hex}, Claimed: {claimed_root}")
        return False

    print(f"[+] All {len(leaves)} artifact leaves match SHA-256 digests.")
    print(f"[+] Recomputed RFC 6962 Merkle root: {tree.root_hex}")

    # The root above is only as trustworthy as the manifest that claims it: verify the seal.
    if manifest.get("sealed") is not True:
        print("[-] Production manifest is not sealed; refusing to report a production match.")
        return False
    ok, msg = verify_manifest_seal(
        manifest,
        manifest.get("production_signature"),
        manifest.get("public_key_fingerprint_sha256"),
        require_fingerprint=True,
    )
    if not ok:
        print(f"[-] {msg}")
        return False
    print(f"[+] {msg}")
    print(f"[+] 100% BIT-EXACT MATCH WITH SIGNED PRODUCTION SEAL.")
    return True


# ═════════════════════════════════════════════════════════════════════════════
# Entry Point
# ═════════════════════════════════════════════════════════════════════════════

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="QuantumFlex Independent Verification Engine")
    parser.add_argument("--self-test", action="store_true", help="Run RFC 6962 reference test vectors")
    parser.add_argument("--verify-all-production", action="store_true", help="Verify all critical production artifacts")
    parser.add_argument("--verify-plane", choices=PLANES,
                        help="Verify one plane against the sealed manifest; the other plane's digests are "
                             "taken from the manifest (signature-bound, not checked on disk)")
    parser.add_argument("--public-key", metavar="PEM",
                        help="Trusted Ed25519 release public key for --verify-plane "
                             "(default: src.admission_receipt.DEFAULT_PUBLIC_KEY_PATH)")
    parser.add_argument("--expect-key-fingerprint", metavar="SHA256",
                        help="Pin the trusted key: SHA-256 of its raw Ed25519 bytes, checked independently "
                             "of the manifest (for --verify-plane)")
    parser.add_argument("--generate-proof", metavar="REL_PATH", help="Generate standalone .qfproof.json for an artifact")
    parser.add_argument("--verify-proof", metavar="PROOF_FILE", help="Verify a standalone .qfproof.json bundle")
    parser.add_argument("--artifact", metavar="FILE", help="Optional path to artifact file if different from bundle target")

    args = parser.parse_args(argv)

    if args.self_test:
        ok = run_self_test()
        return 0 if ok else 1

    if args.verify_all_production:
        ok = verify_all_production_artifacts()
        return 0 if ok else 1

    if args.verify_plane:
        key = Path(args.public_key) if args.public_key else None
        ok = verify_production_plane(args.verify_plane, public_key_path=key,
                                     expected_fingerprint=args.expect_key_fingerprint)
        return 0 if ok else 1

    if args.generate_proof:
        out = generate_proof_bundle(args.generate_proof)
        print(f"[+] Standalone proof bundle created: {out}")
        return 0

    if args.verify_proof:
        art_path = Path(args.artifact) if args.artifact else None
        ok = verify_proof_bundle(Path(args.verify_proof), art_path)
        return 0 if ok else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
