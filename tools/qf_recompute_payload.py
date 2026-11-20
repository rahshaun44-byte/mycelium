#!/usr/bin/env python3
"""Build inputs for QuantumFlexUSDCSettler's recompute-from-counts settlement path (off-chain, read-only).

From a checksum-verified raw_acquisition.json this produces exactly what
executeMicroSettlementRecomputed[Threshold] consumes:

  canonicalPayload = abi.encode(string jobId, bytes32 rawAcquisitionSha256, GhzCounts counts)
  blockHash        = sha256(canonicalPayload)
  correlationBps / witnessUcbBps = computeGhzMetrics(counts)   (contract integer formula, z = 1.95996)
  Settlement       = {blockHash, jobId, recipient, amountUSDC, correlationBps, witnessUcbBps, deadline}
  settlementDigest = EIP-712 digest (domain "QuantumFlexUSDCSettler", version "2") when --chain-id and
                     --contract are given; attesters sign sha256(settlementDigest) with P-256 (low-s).

It never signs and never touches keys. It also reports whether the settlement would pass the contract's
policy (correlation >= minCorrelationBps OR witnessUcbBps < 0), so a failing run is flagged, not hidden.
Trust boundary: this proves the payload matches the counts in the file, not that IBM produced them.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from eth_abi import encode as abi_encode
from eth_hash.auto import keccak

GHZ_PUBS = ["pub_1_ghz_zzz", "pub_2_ghz_xxx", "pub_3_ghz_xyy", "pub_4_ghz_yxy", "pub_5_ghz_yyx"]
GHZ_COUNTS_TYPE = "(uint32[8],uint32[8],uint32[8],uint32[8],uint32[8])"
SETTLEMENT_TYPE = ("Settlement(bytes32 blockHash,string jobId,address recipient,uint256 amountUSDC,"
                   "uint256 correlationBps,int256 witnessUcbBps,uint256 deadline)")
DOMAIN_TYPE = "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
DOMAIN_NAME, DOMAIN_VERSION = "QuantumFlexUSDCSettler", "2"
DEFAULT_MIN_CORRELATION_BPS = 8500


def counts_to_array(counts: Dict[str, int]) -> List[int]:
    arr = [0] * 8
    for key, n in counts.items():
        if not isinstance(key, str) or len(key) != 3 or set(key) - {"0", "1"}:
            raise ValueError(f"malformed 3-qubit outcome key: {key!r}")
        if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 0xFFFFFFFF:
            raise ValueError(f"count out of uint32 range for {key!r}: {n!r}")
        arr[int(key, 2)] += n
    return arr


def ghz_metrics_bps(arrays: List[List[int]]) -> tuple[int, int]:
    """Exact integer replica of QuantumFlexUSDCSettler.computeGhzMetrics. Raises on invalid counts."""
    S = 10 ** 18

    def tdiv(a: int, b: int) -> int:
        q = abs(a) // b
        return q if a >= 0 else -q

    zzz = arrays[0]
    n = sum(zzz)
    if n == 0:
        raise ValueError("InvalidGhzCounts: ZZZ circuit has zero shots")
    target = zzz[0] + zzz[7]
    u = tdiv((4 * target - n) * S, n)
    eu2 = ((8 * target + n) * S) // n
    var_sum = (eu2 * S - u * u) // n
    num = S + u
    for arr, sign in zip(arrays[1:], (1, -1, -1, -1)):
        if sum(arr) != n:
            raise ValueError("InvalidGhzCounts: all five circuits must have the same shot total")
        p = tdiv((2 * (arr[0] + arr[3] + arr[5] + arr[6]) - n) * S, n)
        num += sign * p
        var_sum += (S * S - p * p) // n
    f = tdiv(num, 8)
    v = var_sum // 64
    r = math.isqrt(v)
    sigma = r if r * r == v else r + 1
    ucb = S // 2 - f + -(-(sigma * 195996) // 100000)
    corr = (f * 10 ** 4) // S if f > 0 else 0
    ucb_bps = -(-(ucb * 10 ** 4) // S) if ucb >= 0 else -(((-ucb) * 10 ** 4) // S)
    return corr, ucb_bps


def verify_checksum(record: Path) -> Optional[bool]:
    sums = record.parent / "checksums.sha256"
    if not sums.is_file():
        return None
    for line in sums.read_text().splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == record.name:
            return hashlib.sha256(record.read_bytes()).hexdigest() == parts[0].lower()
    return None


def build_payload(job_id: str, raw_sha256: bytes, arrays: List[List[int]]) -> bytes:
    if len(raw_sha256) != 32:
        raise ValueError("raw acquisition SHA-256 must be 32 bytes")
    return abi_encode(["string", "bytes32", GHZ_COUNTS_TYPE], [job_id, raw_sha256, tuple(tuple(a) for a in arrays)])


def domain_separator(chain_id: int, contract: str) -> bytes:
    return keccak(abi_encode(["bytes32", "bytes32", "bytes32", "uint256", "address"], [
        keccak(DOMAIN_TYPE.encode()), keccak(DOMAIN_NAME.encode()), keccak(DOMAIN_VERSION.encode()),
        chain_id, contract]))


def settlement_digest(s: Dict[str, Any], chain_id: int, contract: str) -> bytes:
    struct_hash = keccak(abi_encode(
        ["bytes32", "bytes32", "bytes32", "address", "uint256", "uint256", "int256", "uint256"],
        [keccak(SETTLEMENT_TYPE.encode()), bytes.fromhex(s["blockHash"][2:]), keccak(s["jobId"].encode()),
         s["recipient"], s["amountUSDC"], s["correlationBps"], s["witnessUcbBps"], s["deadline"]]))
    return keccak(b"\x19\x01" + domain_separator(chain_id, contract) + struct_hash)


def build(record: Path, recipient: str, amount_usdc: int, deadline: int,
          chain_id: Optional[int] = None, contract: Optional[str] = None,
          min_correlation_bps: int = DEFAULT_MIN_CORRELATION_BPS) -> Dict[str, Any]:
    checksum_ok = verify_checksum(record)
    if checksum_ok is False:
        raise ValueError(f"{record} does not match its checksums.sha256")
    raw_bytes = record.read_bytes()
    raw = json.loads(raw_bytes)
    if raw.get("dry_run") is not False:
        raise ValueError(f"{record}: not a hardware record (dry_run != false)")
    arrays = [counts_to_array(raw["raw_counts"][p]) for p in GHZ_PUBS]
    raw_sha = hashlib.sha256(raw_bytes).digest()
    payload = build_payload(raw["job_id"], raw_sha, arrays)
    corr, ucb = ghz_metrics_bps(arrays)
    settlement = {
        "blockHash": "0x" + hashlib.sha256(payload).hexdigest(),
        "jobId": raw["job_id"],
        "recipient": recipient,
        "amountUSDC": amount_usdc,
        "correlationBps": corr,
        "witnessUcbBps": ucb,
        "deadline": deadline,
    }
    out: Dict[str, Any] = {
        "record": str(record),
        "record_checksum_ok": checksum_ok,
        "raw_acquisition_sha256": "0x" + raw_sha.hex(),
        "backend": raw.get("backend"),
        "counts": dict(zip(["zzz", "xxx", "xyy", "yxy", "yyx"], arrays)),
        "canonical_payload": "0x" + payload.hex(),
        "settlement": settlement,
        "policy": {
            "min_correlation_bps_assumed": min_correlation_bps,
            "would_settle": corr >= min_correlation_bps or ucb < 0,
        },
        "boundary": "Payload matches the counts in this file; NOT proof that IBM produced them.",
    }
    if chain_id is not None and contract:
        d = settlement_digest(settlement, chain_id, contract)
        out["eip712"] = {"chainId": chain_id, "verifyingContract": contract,
                         "settlementDigest": "0x" + d.hex(),
                         "p256_message_sha256": "0x" + hashlib.sha256(d).hexdigest()}
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--record", type=Path, required=True)
    ap.add_argument("--recipient", required=True)
    ap.add_argument("--amount-usdc", type=int, required=True, help="6-decimal base units")
    ap.add_argument("--deadline", type=int, required=True, help="unix seconds")
    ap.add_argument("--chain-id", type=int)
    ap.add_argument("--contract")
    ap.add_argument("--min-correlation-bps", type=int, default=DEFAULT_MIN_CORRELATION_BPS)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    try:
        out = build(a.record, a.recipient, a.amount_usdc, a.deadline, a.chain_id, a.contract, a.min_correlation_bps)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    text = json.dumps(out, indent=2)
    if a.out:
        a.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
