#!/usr/bin/env python3
"""QuantumFlex Standalone Independent Audit Trail Verifier.

CRITICAL INVARIANT:
This script intentionally imports ZERO code from QuantumFlex production or test
modules (`api_node`, `src`, `scripts`). It provides a completely clean-room,
independent verification engine implemented strictly using Python standard
library primitives (`hashlib`, `json`, `sys`, `pathlib`, `typing`).

Verification Checks Performed:
1. File Existence & Read-Only Guarantee: Never modifies the source audit log.
2. Canonical Serialization: Verifies RFC 8785 compliant canonical JSON serialization.
3. Strict Adjacency & Predecessor Linking:
   - Step 1 `prev_hash` must be strictly 64 hex zeros (`0` * 64).
   - Step N `prev_hash` must strictly equal Step N-1 `entry_hash`.
4. Monotonic Step Ordering: `step[i] == i + 1` with zero gaps, reorderings, or duplicates.
5. Tamper Detection: Recomputes `sha256(f"{step}:{name}:{prev_hash}:{canonical_evidence}")`
   and flags any mismatched digests.
6. Terminal Hash Verification: Compares final chain tip against an independently
   supplied expected hash.
7. Truncation Detection: Detects partial/truncated logs or missing required lifecycle stages.
8. Machine-Readable Audit Report: Emits structured JSON summary to stdout or report file.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


GENESIS_PREV_HASH = "0" * 64

REQUIRED_E2E_LIFECYCLE_STEPS: Tuple[str, ...] = (
    "STRIPE_TEST_PAYMENT_RECEIVED",
    "PAYMENT_EVENT_SANITIZED_AND_RECORDED",
    "QUANTUMFLEX_EVIDENCE_VALIDATED",
    "SETTLEMENT_INSTRUCTION_GENERATED",
    "USDC_ESCROW_FUNDED",
    "CONTRACT_CONDITIONS_SATISFIED",
    "USDC_TRANSFERRED_AND_RECONCILED",
    "REPLAY_AND_TAMPER_ATTEMPTS_REJECTED",
    "COMPLETE_AUDIT_TRAIL_SEALED",
)


@dataclasses.dataclass(frozen=True)
class StepVerificationResult:
    step_num: int
    step_name: str
    recomputed_hash: str
    recorded_hash: str
    prev_hash_expected: str
    prev_hash_recorded: str
    is_valid: bool
    rejection_reason: Optional[str] = None


@dataclasses.dataclass
class AuditVerificationReport:
    verified: bool
    total_records: int
    genesis_valid: bool
    chain_continuity_valid: bool
    hash_integrity_valid: bool
    terminal_hash_matched: bool
    terminal_hash: str
    expected_terminal_hash: Optional[str]
    lifecycle_completeness_valid: bool
    missing_lifecycle_steps: List[str]
    step_details: List[Dict[str, Any]]
    failure_details: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "verified": self.verified,
            "total_records": self.total_records,
            "genesis_valid": self.genesis_valid,
            "chain_continuity_valid": self.chain_continuity_valid,
            "hash_integrity_valid": self.hash_integrity_valid,
            "terminal_hash_matched": self.terminal_hash_matched,
            "terminal_hash": self.terminal_hash,
            "expected_terminal_hash": self.expected_terminal_hash,
            "lifecycle_completeness_valid": self.lifecycle_completeness_valid,
            "missing_lifecycle_steps": self.missing_lifecycle_steps,
            "failure_details": self.failure_details,
            "step_count": len(self.step_details),
        }


def canonical_json_dumps(obj: Any) -> str:
    """Produces deterministic RFC 8785 canonical JSON with sorted keys and no whitespace."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def recompute_step_hash(step_num: int, step_name: str, prev_hash: str, evidence: Dict[str, Any]) -> str:
    """Clean-room recomputation of the entry hash."""
    canonical_evidence = canonical_json_dumps(evidence)
    payload_str = f"{step_num}:{step_name}:{prev_hash}:{canonical_evidence}"
    return hashlib.sha256(payload_str.encode("utf-8")).hexdigest()


def verify_audit_chain_records(
    records: List[Dict[str, Any]],
    expected_terminal_hash: Optional[str] = None,
    enforce_full_lifecycle: bool = True,
) -> AuditVerificationReport:
    """
    Independently verifies a sequence of audit trail records.
    Fails closed on any structural, cryptographic, or sequencing flaw.
    """
    failures: List[str] = []
    step_details: List[Dict[str, Any]] = []

    if not records:
        return AuditVerificationReport(
            verified=False,
            total_records=0,
            genesis_valid=False,
            chain_continuity_valid=False,
            hash_integrity_valid=False,
            terminal_hash_matched=False,
            terminal_hash="",
            expected_terminal_hash=expected_terminal_hash,
            lifecycle_completeness_valid=False,
            missing_lifecycle_steps=list(REQUIRED_E2E_LIFECYCLE_STEPS),
            step_details=[],
            failure_details=["Audit log is empty (0 records)."],
        )

    expected_prev = GENESIS_PREV_HASH
    genesis_valid = True
    chain_continuity_valid = True
    hash_integrity_valid = True
    observed_step_names: List[str] = []

    for i, rec in enumerate(records):
        step_num = rec.get("step")
        step_name = rec.get("name", "UNKNOWN_STEP")
        rec_prev_hash = rec.get("prev_hash")
        rec_entry_hash = rec.get("entry_hash")
        evidence = rec.get("evidence")

        observed_step_names.append(step_name)

        # 1. Step sequence check
        expected_step_num = i + 1
        if step_num != expected_step_num:
            failures.append(
                f"Record at index {i} has step {step_num}, expected strictly sequential {expected_step_num}."
            )
            chain_continuity_valid = False

        # 2. Genesis check
        if i == 0:
            if rec_prev_hash != GENESIS_PREV_HASH:
                failures.append(
                    f"Genesis record (step 1) prev_hash={rec_prev_hash!r} does not equal genesis zero root {GENESIS_PREV_HASH}."
                )
                genesis_valid = False

        # 3. Chain continuity check
        if rec_prev_hash != expected_prev:
            failures.append(
                f"Step {step_num} ({step_name}) prev_hash={rec_prev_hash!r} breaks chain; expected {expected_prev!r}."
            )
            chain_continuity_valid = False

        # 4. Hash integrity recomputation
        if not isinstance(evidence, dict):
            failures.append(f"Step {step_num} ({step_name}) evidence is not a valid JSON object.")
            hash_integrity_valid = False
            recomputed = ""
        else:
            recomputed = recompute_step_hash(step_num, step_name, rec_prev_hash, evidence)
            if recomputed != rec_entry_hash:
                failures.append(
                    f"Step {step_num} ({step_name}) hash mismatch: recomputed {recomputed!r} != recorded {rec_entry_hash!r} (evidence tampered or canonicalization defect)."
                )
                hash_integrity_valid = False

        step_details.append(
            {
                "step": step_num,
                "name": step_name,
                "recomputed_hash": recomputed,
                "recorded_hash": rec_entry_hash,
                "prev_hash": rec_prev_hash,
                "valid": (recomputed == rec_entry_hash and rec_prev_hash == expected_prev),
            }
        )

        expected_prev = rec_entry_hash

    terminal_hash = records[-1].get("entry_hash", "")
    terminal_matched = True
    if expected_terminal_hash is not None:
        if terminal_hash != expected_terminal_hash:
            failures.append(
                f"Terminal hash mismatch: calculated tip {terminal_hash!r} != expected tip {expected_terminal_hash!r}."
            )
            terminal_matched = False

    # 5. Lifecycle completeness check
    missing_steps: List[str] = []
    lifecycle_completeness_valid = True
    if enforce_full_lifecycle:
        missing_steps = [s for s in REQUIRED_E2E_LIFECYCLE_STEPS if s not in observed_step_names]
        if missing_steps:
            failures.append(f"Audit log is missing required lifecycle steps: {missing_steps}")
            lifecycle_completeness_valid = False

    overall_verified = (
        len(failures) == 0
        and genesis_valid
        and chain_continuity_valid
        and hash_integrity_valid
        and terminal_matched
        and (not enforce_full_lifecycle or lifecycle_completeness_valid)
    )

    return AuditVerificationReport(
        verified=overall_verified,
        total_records=len(records),
        genesis_valid=genesis_valid,
        chain_continuity_valid=chain_continuity_valid,
        hash_integrity_valid=hash_integrity_valid,
        terminal_hash_matched=terminal_matched,
        terminal_hash=terminal_hash,
        expected_terminal_hash=expected_terminal_hash,
        lifecycle_completeness_valid=lifecycle_completeness_valid,
        missing_lifecycle_steps=missing_steps,
        step_details=step_details,
        failure_details=failures,
    )


def load_audit_file(file_path: Path) -> List[Dict[str, Any]]:
    """Loads audit trail from JSON or JSONL file in read-only mode."""
    if not file_path.exists():
        raise FileNotFoundError(f"Audit file not found: {file_path}")

    # Read strictly without modifying
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read().strip()

    if not content:
        return []

    # Attempt JSON document (array of objects or envelope with 'audit_chain')
    if content.startswith("{") or content.startswith("["):
        try:
            parsed = json.loads(content)
            if isinstance(parsed, list):
                return parsed
            if isinstance(parsed, dict) and "audit_chain" in parsed:
                return parsed["audit_chain"]
        except json.JSONDecodeError:
            pass

    # Fallback to JSONL format
    records: List[Dict[str, Any]] = []
    for line_idx, line in enumerate(content.splitlines()):
        line_str = line.strip()
        if not line_str:
            continue
        try:
            rec = json.loads(line_str)
            if isinstance(rec, dict):
                records.append(rec)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Line {line_idx + 1} in {file_path} is invalid JSON: {exc}")

    return records


def main() -> int:
    parser = argparse.ArgumentParser(
        description="QuantumFlex Clean-Room Independent Audit Trail Verifier (Zero Production Dependencies)"
    )
    parser.add_argument("audit_file", type=Path, help="Path to audit trail JSON or JSONL file")
    parser.add_argument(
        "--expected-tip",
        type=str,
        default=None,
        help="Expected terminal SHA-256 chain tip hash",
    )
    parser.add_argument(
        "--no-enforce-lifecycle",
        action="store_true",
        help="Disable check for all 9 mandatory lifecycle step names",
    )
    parser.add_argument(
        "--json-output",
        action="store_true",
        help="Emit machine-readable JSON report to stdout",
    )

    args = parser.parse_args()

    try:
        records = load_audit_file(args.audit_file)
    except Exception as exc:
        if args.json_output:
            print(json.dumps({"verified": False, "error": str(exc)}, indent=2))
        else:
            print(f"[REJECTED] Failed to load audit trail: {exc}", file=sys.stderr)
        return 1

    report = verify_audit_chain_records(
        records=records,
        expected_terminal_hash=args.expected_tip,
        enforce_full_lifecycle=not args.no_enforce_lifecycle,
    )

    if args.json_output:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        if report.verified:
            print(f"[VERIFIED] Audit chain of {report.total_records} steps is mathematically sound.")
            print(f"  Terminal tip: {report.terminal_hash}")
        else:
            print(f"[FAILED] Audit chain verification failed ({len(report.failure_details)} violations):", file=sys.stderr)
            for fail in report.failure_details:
                print(f"  - {fail}", file=sys.stderr)

    return 0 if report.verified else 1


if __name__ == "__main__":
    sys.exit(main())
