"""Read-only: per-artifact check + Ed25519 seal verification of the production manifest.
Mirrors scripts/assurance/qf_independent_verification_engine.py (verify_all_production_artifacts
and the manifest-signature block of verify_proof_bundle). Prints paths and digests only."""
import base64, hashlib, json, sys
from pathlib import Path

REPO = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(REPO))
from cryptography.hazmat.primitives import serialization  # noqa: E402
from src.admission_receipt import DEFAULT_PUBLIC_KEY_PATH, canonical_json_bytes  # noqa: E402
from scripts.assurance.qf_independent_verification_engine import RFC6962MerkleTree  # noqa: E402

mpath = REPO / "artifacts" / "qf_production_01_manifest.json"
raw = mpath.read_bytes()
m = json.loads(raw)
inv = m["artifact_inventory"]
arts = inv["artifacts"]
print(f"manifest: artifacts/qf_production_01_manifest.json sha256={hashlib.sha256(raw).hexdigest()}")
print(f"sealed={m.get('sealed')} sealed_at_utc={m.get('sealed_at_utc')} git_commit={m.get('git_commit')}")
print(f"claimed merkle_root_sha256={inv.get('merkle_root_sha256')}")
print()
print(f"{'#':>2}  {'result':6}  {'in_git_clean_checkout':21}  sha256  path")
ok_all, leaves = True, []
for i, (rel, exp) in enumerate(arts.items(), 1):
    p = REPO / rel
    act = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
    ok = act is not None and act.lower() == exp.lower()
    ok_all &= ok
    import subprocess
    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "--error-unmatch", rel],
                             capture_output=True).returncode == 0
    print(f"{i:>2}  {'MATCH' if ok else 'FAIL':6}  {'yes' if tracked else 'NO (private)':21}  {exp}  {rel}")
    if act:
        leaves.append(f"{rel}:{act}".encode())
root = RFC6962MerkleTree(leaves).root_hex
root_ok = root.lower() == inv["merkle_root_sha256"].lower()
print()
print(f"artifacts matching: {sum(1 for _ in leaves)}/{len(arts)}  all_ok={ok_all}")
print(f"recomputed RFC 6962 root={root}  equals_claimed={root_ok}")

# Ed25519 seal, exactly as the IVE proof-bundle path does it
pub = serialization.load_pem_public_key(DEFAULT_PUBLIC_KEY_PATH.read_bytes())
fp = hashlib.sha256(pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).hexdigest()
claimed_fp = m.get("public_key_fingerprint_sha256")
fp_ok = (not claimed_fp) or fp.lower() == claimed_fp.lower()
print(f"public key: {DEFAULT_PUBLIC_KEY_PATH.relative_to(REPO) if DEFAULT_PUBLIC_KEY_PATH.is_relative_to(REPO) else DEFAULT_PUBLIC_KEY_PATH}")
print(f"public key fingerprint={fp}  claimed={claimed_fp}  match={fp_ok}")
sig_ok = False
sig = m.get("production_signature")
if sig and sig not in ("PENDING", "SEALING_IN_PROGRESS"):
    vm = dict(m); vm["production_signature"] = "SEALING_IN_PROGRESS"
    try:
        pub.verify(base64.b64decode(sig), canonical_json_bytes(vm)); sig_ok = True
    except Exception as e:  # noqa: BLE001
        print(f"signature error: {type(e).__name__}")
print(f"Ed25519 production_signature valid={sig_ok}")
print()
verdict = ok_all and root_ok and fp_ok and sig_ok
print(f"VERDICT: {'PASS' if verdict else 'FAIL'} (artifacts={ok_all}, root={root_ok}, key_fp={fp_ok}, signature={sig_ok})")
sys.exit(0 if verdict else 1)
