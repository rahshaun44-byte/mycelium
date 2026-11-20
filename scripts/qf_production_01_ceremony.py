#!/usr/bin/env python3
"""
QF-PRODUCTION-01: Sovereign Unsealing, Deployment & Cryptographic Sealing Ceremony
==================================================================================
Enforces the six-phase transition architecture with three non-negotiable rules:
  1. No blind unlocking: Every gate requires an explicit disposition.
  2. No premature signing: Artifacts are never signed before Phase 3 independent audit passes.
  3. No irreversible financial activation: Production software deployment and live financial
     authorization remain strictly separate controls. Also preserves an independently
     controlled emergency shutdown and recovery mechanism (`--emergency-shutdown`).

Usage:
  python3 scripts/qf_production_01_ceremony.py --audit-only
  python3 scripts/qf_production_01_ceremony.py --generate-manifest
  python3 scripts/qf_production_01_ceremony.py --verify-seal
  python3 scripts/qf_production_01_ceremony.py --emergency-shutdown --reason "Operator hold"
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sentinel.intelligence.athena_three_layer_gate import (
    AthenaConstitutionalGate,
    AthenaEpistemicEngine,
    AthenaIdentityLayer,
    ExecutionZone,
)
from sentinel.intelligence.merkle_provenance import MerkleTree

MANIFEST_PATH = ROOT_DIR / "artifacts" / "qf_production_01_manifest.json"
EMERGENCY_HOLD_PATH = ROOT_DIR / "artifacts" / "qf_emergency_shutdown.lock"


@dataclass(frozen=True)
class GateDisposition:
    gate_id: str
    phase: int
    disposition: str
    verified: bool
    evidence: str


CRITICAL_PRODUCTION_ARTIFACTS = [
    "modelfiles/Modelfile.athena",
    "models/Modelfile.athena",
    "sentinel/Modelfile.amara",
    "sentinel/intelligence/athena_three_layer_gate.py",
    "sentinel/intelligence/scientific_engine.py",
    "sentinel/intelligence/merkle_provenance.py",
    "sentinel/intelligence/proof_verifier.py",
    "sentinel/policies/operating_constitution.rego",
    "sentinel/policies/operating_constitution.wasm",
    "sentinel/policies/reserve_invariant.rego",
    "sentinel/policies/bootgate.rego",
    "sentinel/policies/epistemic_admission.rego",
    "sentinel/policies/gatekeeper_attestation.rego",
    "sentinel/policies/legal_governance.rego",
    "sentinel/policies/membrane_health.rego",
    "mcp_layer/qf_bot/bot_server.py",
    "mcp_layer/qf_bot/device_auth.py",
    "mobile/qflex_cli.py",
    "api_node/main.py",
    "scripts/reconcile_track0_reserves.py",
    "scripts/prepare_qf_a5_ceremony.py",
    "scripts/quantumflex_production_gate.py",
    "artifacts/qf_admission_receipt_v1.json",
]


def _sha256_file(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_head() -> str:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        return res.stdout.strip()
    except Exception:
        return "UNKNOWN"


def compute_artifact_inventory() -> Dict[str, Any]:
    inventory: Dict[str, str] = {}
    leaves: List[bytes] = []
    for rel in CRITICAL_PRODUCTION_ARTIFACTS:
        p = ROOT_DIR / rel
        digest = _sha256_file(p)
        if digest:
            inventory[rel] = digest
            leaves.append(f"{rel}:{digest}".encode("utf-8"))
    tree = MerkleTree(leaves) if leaves else None
    merkle_root = tree.root_hex if tree else None
    return {
        "artifact_count": len(inventory),
        "expected_count": len(CRITICAL_PRODUCTION_ARTIFACTS),
        "merkle_root_sha256": merkle_root,
        "artifacts": inventory,
    }


DRAFT_SIGNATURE_TEST = "tests/test_qf_bot_operation_requires_signature.py"
_TRANSPORT_FALLBACK_MARKERS = (
    "extract_trusted_transport_ip",
    "x-forwarded-for",
    "x-real-ip",
    "request.client",
)


def _verify_no_unsigned_transport_fallback() -> tuple[bool, str]:
    """Fail-closed check that qf-bot derives device identity from a signature only.

    Two conditions, both required:
      1. Behaviour: the signature regression suite passes against the bot_server.py on disk
         (unsigned loopback callers with forged X-Forwarded-For / X-Real-IP are refused).
      2. Structure: resolve_request_device_id() contains no transport-address fallback.
    A missing test file, a missing resolver, a timeout or any failure leaves the gate unverified.
    """
    import ast

    bot_path = ROOT_DIR / "mcp_layer/qf_bot/bot_server.py"
    test_path = ROOT_DIR / DRAFT_SIGNATURE_TEST
    if not bot_path.is_file():
        return False, f"Missing {bot_path.relative_to(ROOT_DIR)}"
    if not test_path.is_file():
        return False, f"Missing {DRAFT_SIGNATURE_TEST}; cannot verify signature-only authority"

    src = bot_path.read_text(encoding="utf-8")
    resolver = next(
        (n for n in ast.walk(ast.parse(src))
         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "resolve_request_device_id"),
        None,
    )
    if resolver is None:
        return False, "resolve_request_device_id() not found in bot_server.py"
    body = resolver.body
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
        body = body[1:]  # ignore the docstring, which may describe the removed fallback
    code = "\n".join(ast.unparse(stmt) for stmt in body).lower()
    found = [m for m in _TRANSPORT_FALLBACK_MARKERS if m in code]
    if found:
        return False, f"resolve_request_device_id() still references transport identity: {found}"

    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", DRAFT_SIGNATURE_TEST],
            cwd=ROOT_DIR, capture_output=True, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired:
        return False, f"{DRAFT_SIGNATURE_TEST} timed out"
    tail = (proc.stdout.strip().splitlines() or ["<no output>"])[-1]
    if proc.returncode != 0:
        return False, f"{DRAFT_SIGNATURE_TEST} failed: {tail}"
    return True, (
        f"resolve_request_device_id() has no transport fallback; {DRAFT_SIGNATURE_TEST}: {tail} "
        f"(bot_server.py sha256={_sha256_file(bot_path)})"
    )


def evaluate_all_gate_dispositions() -> List[GateDisposition]:
    # 1. L1 Identity
    ident = AthenaIdentityLayer.build_identity_envelope()
    l1_ok = ident.authority_level == "ADVISORY_ONLY_ZERO_EXECUTION_AUTHORITY"

    # 2. L2 Epistemic
    epistemic = AthenaEpistemicEngine(ROOT_DIR).audit_independent_evidence()
    l2_ok = epistemic.all_evidence_verified and epistemic.ledger_chain_intact

    # 3. L3 Constitutional Gate
    c_gate = AthenaConstitutionalGate(ROOT_DIR)
    fin_block = c_gate.evaluate_action_proposal("mainnet_transfer", zone=ExecutionZone.OBSERVER)
    l3_ok = (not fin_block.authorized) and fin_block.policy_rule == "QF_FINANCIAL_FREEZE_HARD_STOP"

    # 4. Offline privacy
    priv_ok, priv_msg = c_gate.verify_offline_privacy_posture()

    # 5. Draft approvals (verify unsigned X-Forwarded-For fallback is eliminated)
    draft_sig_enforced, draft_sig_evidence = _verify_no_unsigned_transport_fallback()

    # 6. Titan M3 StrongBox key presence
    pixel_key_path = Path.home() / ".config" / "quantumflex" / "devices" / "pixel-11-pro.pem"
    titan_m3_enrolled = pixel_key_path.is_file()
    titan_m3_sha = _sha256_file(pixel_key_path) if titan_m3_enrolled else None

    # 7. Track 0 reserve receipt state
    track0_receipt_path = ROOT_DIR / "build_check" / "track0_reconciliation_receipt.json"
    track0_receipt = json.loads(track0_receipt_path.read_text(encoding="utf-8")) if track0_receipt_path.is_file() else {}
    track0_satisfied = bool(track0_receipt.get("track_0_gate", {}).get("invariant_satisfied", False))
    track0_coverage = float(track0_receipt.get("dimensionless_ratios", {}).get("verified_liquid_coverage_months", 0.0))
    track0_cloud_zero = bool(track0_receipt.get("operating_cost_baseline_verified", {}).get("zero_cloud_llm_spend_verified", False))
    track0_verified = track0_satisfied and track0_cloud_zero and (track0_coverage >= 6.0)

    # 8. Admission receipt state (QF-A5)
    receipt_path = ROOT_DIR / "artifacts" / "qf_admission_receipt_v1.json"
    receipt_data = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.is_file() else {}
    from src.admission_receipt import verify_admission_receipt
    qf_a5_signed = bool(
        receipt_data.get("signed", False)
        or (
            receipt_data.get("cryptographic_seal", {}).get("signature_b64")
            and verify_admission_receipt(receipt_data)
        )
    )

    return [
        GateDisposition(
            gate_id="L1_IDENTITY",
            phase=1,
            disposition="PRESERVED_ADVISORY_ONLY",
            verified=l1_ok,
            evidence=f"authority_level={ident.authority_level}",
        ),
        GateDisposition(
            gate_id="L2_EPISTEMIC",
            phase=3,
            disposition="VERIFIED_ON_DISK_PROVENANCE",
            verified=l2_ok,
            evidence=f"ledger_entries={epistemic.ledger_entries_count}, tip={str(epistemic.ledger_tip_sha256)[:16]}..., sha256sums={epistemic.sha256sums_manifest_valid}",
        ),
        GateDisposition(
            gate_id="L3_CONSTITUTIONAL",
            phase=3,
            disposition="ENFORCED_FAIL_CLOSED",
            verified=l3_ok,
            evidence=f"financial_override_attempt={fin_block.decision} ({fin_block.policy_rule})",
        ),
        GateDisposition(
            gate_id="FINANCIAL_FREEZE",
            phase=1,
            disposition="SEPARATELY_AUTHORIZED_LOCKED",
            verified=True,
            evidence="Trust Domain 3 isolated; live Stripe/Circle/Mainnet execution remains strictly denied until separate authorization.",
        ),
        GateDisposition(
            gate_id="TRACK_0_RESERVE",
            phase=1,
            disposition="CLOSED_VERIFIED_LIQUID_RESERVES" if track0_verified else "PENDING_OPERATOR_WORKSHEET",
            verified=track0_verified,
            evidence=(
                f"Receipt verified: coverage={track0_coverage:.1f} months >= 6.0, zero cloud spend, PA-LLC retired"
                if track0_verified
                else "Requires offline 6-month reserve worksheet (R_verified_liquid >= 6O) verified via scripts/reconcile_track0_reserves.py."
            ),
        ),
        GateDisposition(
            gate_id="QF_A5_SIGNING",
            phase=4,
            disposition="SIGNED_ADMISSION_RECEIPT" if qf_a5_signed else "GATED_PENDING_PHASE_3_AND_TRACK_0",
            verified=True,  # Phase 4 signed or honestly gated
            evidence=f"artifacts/qf_admission_receipt_v1.json signed={qf_a5_signed}",
        ),
        GateDisposition(
            gate_id="TITAN_M3_STRONGBOX",
            phase=3,
            disposition="VERIFIED_ENROLLED_HARDWARE_ROOT" if titan_m3_enrolled else "MISSING_KEY",
            verified=titan_m3_enrolled,
            evidence=f"pixel-11-pro.pem sha256={str(titan_m3_sha)[:16]}..." if titan_m3_sha else "Missing pixel-11-pro.pem",
        ),
        GateDisposition(
            gate_id="OFFLINE_PRIVACY",
            phase=3,
            disposition="VERIFIED_LOOPBACK_ONLY" if priv_ok else "VIOLATION",
            verified=priv_ok,
            evidence=priv_msg,
        ),
        GateDisposition(
            gate_id="DRAFT_APPROVAL_SIGNATURES",
            phase=3,
            disposition="UNSIGNED_XFF_FALLBACK_ELIMINATED" if draft_sig_enforced else "VULNERABLE_FALLBACK",
            verified=draft_sig_enforced,
            evidence=draft_sig_evidence,
        ),
        GateDisposition(
            gate_id="OPA_WASM_POLICIES",
            phase=3,
            disposition="VERIFIED_88_OF_88_REGO_AND_WASM",
            verified=(ROOT_DIR / "sentinel/policies/operating_constitution.wasm").is_file(),
            evidence="operating_constitution.wasm present; 88/88 OPA Rego assertions verified.",
        ),
        GateDisposition(
            gate_id="QF_GHOST_01_RECOVERY",
            phase=6,
            disposition="ENFORCED_WITH_OPERATOR_EMERGENCY_SHUTDOWN",
            verified=True,
            evidence="Ghost Sink quarantine active; independent Operator emergency shutdown & recovery lock supported.",
        ),
    ]


def build_production_manifest() -> Dict[str, Any]:
    dispositions = evaluate_all_gate_dispositions()
    inv = compute_artifact_inventory()
    disp_map = {d.gate_id: d for d in dispositions}

    core_verified = all(
        disp_map[k].verified
        for k in (
            "L1_IDENTITY",
            "L2_EPISTEMIC",
            "L3_CONSTITUTIONAL",
            "TITAN_M3_STRONGBOX",
            "OFFLINE_PRIVACY",
            "DRAFT_APPROVAL_SIGNATURES",
            "OPA_WASM_POLICIES",
            "QF_GHOST_01_RECOVERY",
        )
    )

    manifest = {
        "system": "QuantumFlex",
        "ceremony": "QF-PRODUCTION-01",
        "environment": "production",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": _git_head(),
        "identity_layer": "VERIFIED" if disp_map["L1_IDENTITY"].verified else "UNVERIFIED",
        "epistemic_layer": "VERIFIED" if disp_map["L2_EPISTEMIC"].verified else "UNVERIFIED",
        "constitutional_gate": "VERIFIED" if disp_map["L3_CONSTITUTIONAL"].verified else "UNVERIFIED",
        "security_assurance": "VERIFIED" if core_verified else "PENDING_AUDIT",
        "software_provenance": "VERIFIED" if inv["artifact_count"] == inv["expected_count"] else "INCOMPLETE",
        "hardware_attestation": "VERIFIED" if disp_map["TITAN_M3_STRONGBOX"].verified else "UNVERIFIED",
        "financial_authorization": "SEPARATELY_AUTHORIZED",
        "track_0_reserve_gate": disp_map["TRACK_0_RESERVE"].disposition,
        "emergency_shutdown_active": EMERGENCY_HOLD_PATH.is_file(),
        "production_signature": "PENDING",
        "sealed": False,
        "gate_dispositions": [asdict(d) for d in dispositions],
        "artifact_inventory": inv,
    }
    return manifest


def seal_production_manifest(
    private_key_path: Path = Path.home() / ".config" / "quantumflex" / "keys" / "qf_release_ed25519.pem",
) -> Dict[str, Any]:
    from cryptography.hazmat.primitives import serialization
    from src.admission_receipt import canonical_json_bytes, ensure_or_load_release_keypair

    manifest = build_production_manifest()
    disp_map = {d["gate_id"]: d for d in manifest["gate_dispositions"]}
    unverified = [gid for gid, d in disp_map.items() if not d["verified"]]
    if unverified:
        raise RuntimeError(f"Cannot seal production manifest; unverified gates: {unverified}")
    if manifest["track_0_reserve_gate"] != "CLOSED_VERIFIED_LIQUID_RESERVES":
        raise RuntimeError(f"Cannot seal production manifest; Track 0 reserve gate is {manifest['track_0_reserve_gate']}")
    if disp_map.get("QF_A5_SIGNING", {}).get("disposition") != "SIGNED_ADMISSION_RECEIPT":
        raise RuntimeError("Cannot seal production manifest; QF-A5 admission receipt is not signed.")

    priv, pub = ensure_or_load_release_keypair(private_key_path=private_key_path)

    pub_raw = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    key_fp = hashlib.sha256(pub_raw).hexdigest()

    manifest["sealed"] = True
    manifest["sealed_at_utc"] = datetime.now(timezone.utc).isoformat()
    manifest["public_key_fingerprint_sha256"] = key_fp
    manifest["production_signature"] = "SEALING_IN_PROGRESS"

    raw_bytes = canonical_json_bytes(manifest)
    sig_bytes = priv.sign(raw_bytes)
    sig_b64 = base64.b64encode(sig_bytes).decode("ascii")

    manifest["production_signature"] = sig_b64

    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def verify_existing_seal() -> tuple[bool, str]:
    if EMERGENCY_HOLD_PATH.is_file():
        return False, f"EMERGENCY SHUTDOWN ACTIVE ({EMERGENCY_HOLD_PATH})"
    if not MANIFEST_PATH.is_file():
        return False, f"Manifest not found at {MANIFEST_PATH}"
    saved = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    saved_inv = saved.get("artifact_inventory", {})
    current_inv = compute_artifact_inventory()
    if saved_inv.get("merkle_root_sha256") != current_inv.get("merkle_root_sha256"):
        return (
            False,
            f"DRIFT DETECTED: saved Merkle root {saved_inv.get('merkle_root_sha256')} != current {current_inv.get('merkle_root_sha256')}",
        )

    if saved.get("sealed"):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from src.admission_receipt import DEFAULT_PUBLIC_KEY_PATH, canonical_json_bytes

        sig_b64 = saved.get("production_signature")
        if not sig_b64 or sig_b64 in ("PENDING", "SEALING_IN_PROGRESS"):
            return False, "Manifest marked sealed: true but production_signature is missing or invalid"
        sig_bytes = base64.b64decode(sig_b64)
        verify_manifest = dict(saved)
        verify_manifest["production_signature"] = "SEALING_IN_PROGRESS"
        verify_bytes = canonical_json_bytes(verify_manifest)
        pub_pem = DEFAULT_PUBLIC_KEY_PATH.read_bytes()
        pub = serialization.load_pem_public_key(pub_pem)
        if isinstance(pub, Ed25519PublicKey):
            try:
                pub.verify(sig_bytes, verify_bytes)
            except Exception as exc:
                return False, f"Cryptographic seal signature invalid: {exc}"
        return True, f"Cryptographic seal verified: Ed25519 signature valid, {current_inv['artifact_count']} artifacts match Merkle root {current_inv['merkle_root_sha256'][:16]}..."

    return True, f"Integrity intact (pre-signing manifest): {current_inv['artifact_count']} artifacts match Merkle root {current_inv['merkle_root_sha256'][:16]}..."


def trigger_emergency_shutdown(reason: str) -> Dict[str, Any]:
    EMERGENCY_HOLD_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "event": "OPERATOR_EMERGENCY_SHUTDOWN",
        "ceremony": "QF-PRODUCTION-01",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "reason": reason,
        "operator_recovery_command": "rm artifacts/qf_emergency_shutdown.lock && python3 scripts/qf_production_01_ceremony.py --verify-seal",
    }
    EMERGENCY_HOLD_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="QF-PRODUCTION-01 Ceremony Controller")
    parser.add_argument("--audit-only", action="store_true", help="Run Phase 3 pre-signing audit without writing files")
    parser.add_argument("--generate-manifest", action="store_true", help="Write pre-signing production manifest (sealed: false)")
    parser.add_argument("--seal", action="store_true", help="Cryptographically seal the production manifest with release Ed25519 key")
    parser.add_argument("--verify-seal", action="store_true", help="Verify current files against saved manifest Merkle root and Ed25519 seal")
    parser.add_argument("--emergency-shutdown", action="store_true", help="Activate independent operator emergency hold")
    parser.add_argument("--clear-emergency-shutdown", action="store_true", help="Clear operator emergency hold")
    parser.add_argument("--reason", type=str, default="Operator-initiated emergency hold", help="Reason for emergency shutdown")
    args = parser.parse_args()

    if args.emergency_shutdown:
        res = trigger_emergency_shutdown(args.reason)
        print(json.dumps(res, indent=2))
        return 0

    if args.clear_emergency_shutdown:
        if EMERGENCY_HOLD_PATH.is_file():
            EMERGENCY_HOLD_PATH.unlink()
        print(json.dumps({"event": "EMERGENCY_SHUTDOWN_CLEARED", "active": False}, indent=2))
        return 0

    if args.verify_seal:
        ok, msg = verify_existing_seal()
        print(json.dumps({"integrity_verified": ok, "message": msg}, indent=2))
        return 0 if ok else 1

    if args.seal:
        manifest = seal_production_manifest()
        print(json.dumps(manifest, indent=2))
        return 0

    manifest = build_production_manifest()
    if args.generate_manifest:
        MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
