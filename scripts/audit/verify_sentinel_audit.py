#!/usr/bin/env python3
"""
QuantumFlex Mobile Sentinel — Independent Audit Ledger Verifier (S6.3.1)

Performs out-of-band cryptographic verification of the SQLite WAL audit ledger
(sentinel_audit.db). Does NOT rely on Android, JVM, or local application runtime.

Security Invariants Checked:
1. Genesis Hash Anchor: Sequence 1 must link to GENESIS_HASH (64 zeros).
2. Cryptographic Continuity: Every record i must satisfy:
   current_hash[i] == SHA-256(prev_hash[i] || sequence[i] || timestamp[i] || event_type[i] || decision[i])
3. Prev-Hash Chain Invariant: prev_hash[i] == current_hash[i-1] for all i > 1.
4. Sequence Monotonicity: sequence[i] == sequence[i-1] + 1 with zero gaps or duplicates.
5. External Head Anchor: If --expected-head is provided, validates that the ledger's
   final head matches the out-of-band signed checkpoint (defending against whole-chain rewrites).

Author: Rahshaun Chambers
Repository: https://github.com/rahshaun44-byte/mycelium
Branch: feature/sentinel-hardware-ai-v0.4.0
"""

import sys
import os
import sqlite3
import hashlib
import struct
import argparse
import json
from dataclasses import dataclass
from typing import Optional, List, Tuple

GENESIS_HASH = "0000000000000000000000000000000000000000000000000000000000000000"

@dataclass
class AuditRecord:
    sequence: int
    timestamp: int
    event_type: str
    decision: int
    prev_hash: str
    current_hash: str

@dataclass
class VerificationResult:
    is_valid: bool
    total_records: int
    genesis_hash: str
    head_hash: str
    mismatches: List[str]
    detected_tamper: bool
    external_head_matched: Optional[bool] = None
    witness_status: Optional[str] = None
    witness_sequence: Optional[int] = None
    witness_head_hash: Optional[str] = None
    rollback_detected: bool = False
    fork_detected: bool = False

def query_witness_checkpoint(witness_url: str, node_id: str) -> Optional[dict]:
    import urllib.request
    url = f"{witness_url.rstrip('/')}/api/v1/audit/checkpoint/latest?node_id={node_id}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "QuantumFlex-Verifier/1.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("status") == "OK":
                    return data
    except Exception as e:
        print(f"[!] Warning: Witness query failed at {url}: {e}", file=sys.stderr)
    return None

def compute_record_hash(prev_hash: str, sequence: int, timestamp: int, event_type: str, decision: int) -> str:
    """
    Computes hash matching Rust core:
    SHA-256(prev_hash.as_bytes() || sequence.to_be_bytes() || timestamp.to_be_bytes() || event_type.as_bytes() || decision.to_code().to_be_bytes())
    """
    hasher = hashlib.sha256()
    hasher.update(prev_hash.encode("utf-8"))
    hasher.update(struct.pack(">Q", sequence))
    hasher.update(struct.pack(">Q", timestamp))
    hasher.update(event_type.encode("utf-8"))
    hasher.update(struct.pack(">i", decision))
    return hasher.hexdigest()

def verify_audit_database(
    db_path: str,
    expected_head: Optional[str] = None,
    witness_url: Optional[str] = None,
    node_id: str = "pixel-11-pro"
) -> VerificationResult:
    if not os.path.exists(db_path):
        return VerificationResult(
            is_valid=False,
            total_records=0,
            genesis_hash=GENESIS_HASH,
            head_hash="",
            mismatches=[f"Database file does not exist: {db_path}"],
            detected_tamper=True
        )

    # Connect read-only URI if possible
    uri = f"file:{os.path.abspath(db_path)}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
    except Exception:
        con = sqlite3.connect(db_path)

    cur = con.cursor()

    # Detect table name (standard is 'audit_log')
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('audit_log', 'sentinel_audit')")
    table_row = cur.fetchone()
    if not table_row:
        con.close()
        return VerificationResult(
            is_valid=False,
            total_records=0,
            genesis_hash=GENESIS_HASH,
            head_hash="",
            mismatches=["Audit table ('audit_log' or 'sentinel_audit') not found in database"],
            detected_tamper=True
        )
    table_name = table_row[0]

    cur.execute(f"SELECT sequence, timestamp, event_type, decision, prev_hash, current_hash FROM {table_name} ORDER BY sequence ASC")
    rows = cur.fetchall()
    con.close()

    if not rows:
        return VerificationResult(
            is_valid=True,
            total_records=0,
            genesis_hash=GENESIS_HASH,
            head_hash=GENESIS_HASH,
            mismatches=[],
            detected_tamper=False,
            external_head_matched=(expected_head == GENESIS_HASH) if expected_head else None
        )

    expected_prev = GENESIS_HASH
    expected_sequence = 1
    mismatches: List[str] = []
    detected_tamper = False

    for seq, ts, ev, dec, p_hash, c_hash in rows:
        # Check sequence continuity
        if seq != expected_sequence:
            mismatches.append(f"Sequence discontinuity: expected {expected_sequence}, found {seq}")
            detected_tamper = True

        # Check chain link
        if p_hash != expected_prev:
            mismatches.append(f"Chain link broken at seq {seq}: prev_hash ({p_hash}) != expected current_hash of previous record ({expected_prev})")
            detected_tamper = True

        # Recompute hash
        computed_hash = compute_record_hash(p_hash, seq, ts, ev, dec)
        if computed_hash != c_hash:
            mismatches.append(f"Content tampered at seq {seq}: recorded hash {c_hash} != recomputed SHA-256 {computed_hash} (event='{ev}', decision={dec})")
            detected_tamper = True

        expected_prev = c_hash
        expected_sequence = seq + 1

    final_head = rows[-1][5]
    external_matched = None
    if expected_head is not None:
        external_matched = (final_head.lower() == expected_head.lower())
        if not external_matched:
            mismatches.append(f"External Head Mismatch: Ledger head {final_head} does not match out-of-band anchor {expected_head}. Possible whole-chain rewrite attack.")
            detected_tamper = True

    witness_status = None
    witness_seq = None
    witness_head = None
    rollback_detected = False
    fork_detected = False

    if witness_url:
        witness_data = query_witness_checkpoint(witness_url, node_id)
        if not witness_data:
            witness_status = "UNAVAILABLE"
            mismatches.append(f"Witness Check Warning: Witness at {witness_url} returned no record for node '{node_id}'")
        else:
            witness_status = witness_data.get("status", "OK")
            witness_seq = witness_data.get("latest_sequence", 0)
            witness_head = witness_data.get("latest_head_hash", "")

            # 1. Rollback Detection: local ledger cannot have fewer events than witness recorded
            if len(rows) < witness_seq:
                rollback_detected = True
                detected_tamper = True
                mismatches.append(
                    f"UNKNOWN — EXTERNAL CHECKPOINT ROLLBACK DETECTED: Local ledger length ({len(rows)}) < Witness recorded sequence ({witness_seq})"
                )

            # 2. Fork Detection: at the witnessed sequence, the hash MUST match the witness head hash
            if len(rows) >= witness_seq and witness_seq > 0:
                rec_at_witness = rows[witness_seq - 1]
                hash_at_witness = rec_at_witness[5]
                if hash_at_witness.lower() != witness_head.lower():
                    fork_detected = True
                    detected_tamper = True
                    mismatches.append(
                        f"UNKNOWN — EXTERNAL CHECKPOINT FORK DETECTED: Local hash at seq {witness_seq} ({hash_at_witness}) != Witness head ({witness_head})"
                    )

    is_valid = (len(mismatches) == 0)
    return VerificationResult(
        is_valid=is_valid,
        total_records=len(rows),
        genesis_hash=GENESIS_HASH,
        head_hash=final_head,
        mismatches=mismatches,
        detected_tamper=detected_tamper,
        external_head_matched=external_matched,
        witness_status=witness_status,
        witness_sequence=witness_seq,
        witness_head_hash=witness_head,
        rollback_detected=rollback_detected,
        fork_detected=fork_detected
    )

def main():
    parser = argparse.ArgumentParser(description="QuantumFlex Independent Audit Ledger Verifier")
    parser.add_argument("db_path", help="Path to SQLite audit ledger database")
    parser.add_argument("--expected-head", help="Optional out-of-band expected head hash (e.g. from signed checkpoint)")
    parser.add_argument("--witness-url", help="Optional Yoga 7 witness server URL (e.g. http://100.72.3.123:8080)")
    parser.add_argument("--node-id", default="pixel-11-pro", help="Node identity for witness query (default: pixel-11-pro)")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    args = parser.parse_args()

    res = verify_audit_database(args.db_path, args.expected_head, args.witness_url, args.node_id)

    if args.json:
        print(json.dumps({
            "is_valid": res.is_valid,
            "total_records": res.total_records,
            "genesis_hash": res.genesis_hash,
            "head_hash": res.head_hash,
            "detected_tamper": res.detected_tamper,
            "external_head_matched": res.external_head_matched,
            "witness_status": res.witness_status,
            "witness_sequence": res.witness_sequence,
            "witness_head_hash": res.witness_head_hash,
            "rollback_detected": res.rollback_detected,
            "fork_detected": res.fork_detected,
            "mismatches": res.mismatches
        }, indent=2))
    else:
        print("==================================================")
        print("QUANTUMFLEX AUDIT LEDGER INDEPENDENT VERIFIER")
        print("==================================================")
        print(f"Target Database:    {args.db_path}")
        print(f"Total Audit Events: {res.total_records}")
        print(f"Genesis Hash:       {res.genesis_hash[:16]}...")
        print(f"Head Hash:          {res.head_hash}")
        if res.external_head_matched is not None:
            print(f"External Anchor:    {'MATCHED' if res.external_head_matched else 'FAILED / MISMATCH'}")
        if res.witness_status is not None:
            print(f"Witness Service:    {args.witness_url} ({res.witness_status})")
            print(f"Witness Sequence:   {res.witness_sequence}")
            print(f"Witness Head Hash:  {res.witness_head_hash}")
            if res.rollback_detected:
                print(f"Rollback Gate:      [!] FAILED (ROLLBACK DETECTED)")
            elif res.fork_detected:
                print(f"Fork Gate:          [!] FAILED (FORK DETECTED)")
            else:
                print(f"Witness Checkpoint: SYNCHRONIZED & VALID")
        print(f"Cryptographic Chain: {'VALID' if res.is_valid else 'TAMPERED / CORRUPTED'}")
        if not res.is_valid:
            print("\nMismatches / Tamper Evidence:")
            for m in res.mismatches:
                print(f"  [!] {m}")
        print("==================================================")

    sys.exit(0 if res.is_valid else 1)

if __name__ == "__main__":
    main()
