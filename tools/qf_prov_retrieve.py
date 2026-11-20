#!/usr/bin/env python3
"""QF-PROV-01 read-only provenance retrieval tool (DRAFT).

Builds a deterministic *measurement digest* for a completed IBM Quantum GHZ job so that two
independently authorized verifiers can compare results without trusting each other's files.

    measurement_digest = sha256( abi.encode(string jobId, string backend, uint32[8][5] counts) )

`counts` are the five GHZ witness circuits (ZZZ, XXX, XYY, YXY, YYX), each as 8 outcome counts
indexed by int(bitstring, 2), which is exactly `QuantumFlexUSDCSettler.GhzCounts`. The tool also
recomputes the GHZ metrics with the contract's integer formula (correlation bps / UCB bps).

Modes
  --record PATH            OFFLINE: read a saved raw_acquisition.json (checksums.sha256 verified if present).
  --live --job-id ID       LIVE, READ-ONLY: service.job(ID) -> status/result/inputs. Never submits,
                           cancels or deletes anything. Credentials: QF_PROV_IBM_API_KEY and
                           QF_PROV_IBM_INSTANCE (CRN), or --account NAME for a saved account.
                           --channel / QF_PROV_IBM_CHANNEL: ibm_cloud (default) or ibm_quantum_platform.
                           Intended identity: IBM Cloud Service ID with service role `Reader`
                           and platform role `Viewer` on the instance only.
  --compare-record PATH    Compare the result (live or offline) against a saved record: job id,
                           backend, counts, ISA-circuit SHA-256 (live only), digest. Exit 1 on mismatch.

Limits (stated in every receipt): agreement with IBM's API record, not proof of hardware origin.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

GHZ_PUBS = ["pub_1_ghz_zzz", "pub_2_ghz_xxx", "pub_3_ghz_xyy", "pub_4_ghz_yxy", "pub_5_ghz_yyx"]
GHZ_RESULT_INDEXES = [1, 2, 3, 4, 5]  # PrimitiveResult index of each GHZ circuit (index 0 = QAOA)
BOUNDARY = "Agreement with IBM's API record as retrieved by this verifier; NOT proof of hardware origin."


# --------------------------------------------------------------------------- counts & digest

def counts_to_array(counts: Dict[str, int]) -> List[int]:
    """Map {'101': n, ...} to an 8-element list indexed by int(bitstring, 2). Rejects malformed keys."""
    arr = [0] * 8
    for key, n in counts.items():
        if not isinstance(key, str) or len(key) != 3 or set(key) - {"0", "1"}:
            raise ValueError(f"malformed 3-qubit outcome key: {key!r}")
        if not isinstance(n, int) or isinstance(n, bool) or n < 0 or n > 0xFFFFFFFF:
            raise ValueError(f"count out of uint32 range for {key!r}: {n!r}")
        arr[int(key, 2)] += n
    return arr


def _word(n: int) -> bytes:
    return n.to_bytes(32, "big")


def _abi_string(s: str) -> bytes:
    b = s.encode("utf-8")
    return _word(len(b)) + b + b"\x00" * ((32 - len(b) % 32) % 32)


def abi_encode_measurement(job_id: str, backend: str, arrays: List[List[int]]) -> bytes:
    """abi.encode(string, string, uint32[8][5]): two dynamic offsets, 40 inline words, then tails."""
    if len(arrays) != 5 or any(len(a) != 8 for a in arrays):
        raise ValueError("expected 5 circuits x 8 outcomes")
    head_size = 32 * (2 + 40)
    tail_a = _abi_string(job_id)
    tail_b = _abi_string(backend)
    head = _word(head_size) + _word(head_size + len(tail_a))
    head += b"".join(_word(v) for a in arrays for v in a)
    return head + tail_a + tail_b


def measurement_digest(job_id: str, backend: str, arrays: List[List[int]]) -> str:
    return hashlib.sha256(abi_encode_measurement(job_id, backend, arrays)).hexdigest()


# --------------------------------------------------------------------------- metrics (contract formula)

def ghz_metrics_bps(arrays: List[List[int]]) -> Dict[str, int]:
    """Integer replica of QuantumFlexUSDCSettler.computeGhzMetrics (1e18 fixed point, z = 1.95996)."""
    S = 10 ** 18

    def tdiv(a: int, b: int) -> int:  # Solidity signed division truncates toward zero
        q = abs(a) // b
        return q if a >= 0 else -q

    zzz = arrays[0]
    n = sum(zzz)
    if n == 0:
        raise ValueError("ZZZ circuit has zero shots")
    target = zzz[0] + zzz[7]
    u = tdiv((4 * target - n) * S, n)
    eu2 = ((8 * target + n) * S) // n
    var_sum = (eu2 * S - u * u) // n
    numerator = S + u
    for arr, sign in zip(arrays[1:], (1, -1, -1, -1)):
        total = sum(arr)
        if total != n:
            raise ValueError("all five circuits must have the same shot total")
        even = arr[0] + arr[3] + arr[5] + arr[6]
        p = tdiv((2 * even - total) * S, total)
        numerator += sign * p
        var_sum += (S * S - p * p) // total
    fidelity = tdiv(numerator, 8)
    v = var_sum // 64
    r = math.isqrt(v)
    sigma = r if r * r == v else r + 1
    ucb = S // 2 - fidelity + -(-(sigma * 195996) // 100000)
    corr = (fidelity * 10 ** 4) // S if fidelity > 0 else 0
    ucb_bps = -(-(ucb * 10 ** 4) // S) if ucb >= 0 else -(((-ucb) * 10 ** 4) // S)
    return {"correlation_bps": corr, "witness_ucb_bps": ucb_bps, "shots_per_circuit": n}


# --------------------------------------------------------------------------- sources

def verify_record_checksums(record_path: Path) -> Optional[bool]:
    sums = record_path.parent / "checksums.sha256"
    if not sums.is_file():
        return None
    for line in sums.read_text().splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == record_path.name:
            return hashlib.sha256(record_path.read_bytes()).hexdigest() == parts[0].lower()
    return None


def load_record(record_path: Path) -> Dict[str, Any]:
    raw = json.loads(record_path.read_text(encoding="utf-8"))
    if raw.get("dry_run") is not False:
        raise ValueError(f"{record_path}: not a hardware record (dry_run != false)")
    arrays = [counts_to_array(raw["raw_counts"][p]) for p in GHZ_PUBS]
    isa = {m["name"]: m.get("isa_circuit_sha256") for m in raw.get("transpiled_circuit_metadata", [])}
    return {
        "source": "offline_record",
        "record_path": f"{record_path.parent.name}/{record_path.name}",  # no absolute local paths in receipts
        "record_sha256": hashlib.sha256(record_path.read_bytes()).hexdigest(),
        "record_checksum_ok": verify_record_checksums(record_path),
        "job_id": raw["job_id"],
        "backend": raw["backend"],
        "arrays": arrays,
        "isa_circuit_sha256": [isa.get(n) for n in ("ghz_3q_zzz", "ghz_3q_xxx", "ghz_3q_xyy", "ghz_3q_yxy", "ghz_3q_yyx")],
    }


def circuit_sha256(qc: Any) -> str:
    """Same method as the acquisition script: sha256(qasm3.dumps(circuit))."""
    from qiskit import qasm3
    return hashlib.sha256(qasm3.dumps(qc).encode("utf-8")).hexdigest()


def fetch_live(job_id: str, service: Any) -> Dict[str, Any]:
    """READ-ONLY: retrieves an existing job. Only job(), status(), backend(), result(), inputs are used."""
    job = service.job(job_id)
    status = str(job.status())
    if "DONE" not in status.upper():
        raise RuntimeError(f"job {job_id} not completed (status={status})")
    result = job.result()
    arrays = []
    for idx in GHZ_RESULT_INDEXES:
        bit_array = list(result[idx].data.values())[0]
        arrays.append(counts_to_array(bit_array.get_counts()))
    isa_hashes: List[Optional[str]] = []
    try:
        pubs = job.inputs.get("pubs", [])
        for idx in GHZ_RESULT_INDEXES:
            pub = pubs[idx]
            qc = pub[0] if isinstance(pub, (list, tuple)) else getattr(pub, "circuit", pub)
            isa_hashes.append(circuit_sha256(qc))
    except Exception as exc:  # inputs may be unavailable (private jobs / retention): report, don't guess
        isa_hashes = [None] * 5
        print(f"[warn] job inputs unavailable: {type(exc).__name__}", file=sys.stderr)
    backend = job.backend()
    return {
        "source": "ibm_live_read_only",
        "job_id": job.job_id(),
        "backend": getattr(backend, "name", str(backend)),
        "job_status": status,
        "arrays": arrays,
        "isa_circuit_sha256": isa_hashes,
    }


CHANNELS = ("ibm_cloud", "ibm_quantum_platform")
DEFAULT_CHANNEL = "ibm_cloud"  # instances created on cloud.ibm.com (url https://cloud.ibm.com)


def raw_digest(job_id: str, backend: str, pubs: List[Dict[str, int]]) -> str:
    """Layout-agnostic digest: sha256 of canonical JSON {job_id, backend, pubs:[counts...]} (sorted, compact)."""
    canon = json.dumps({"job_id": job_id, "backend": backend, "pubs": [dict(sorted(c.items())) for c in pubs]},
                       sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def fetch_live_raw(job_id: str, service: Any) -> Dict[str, Any]:
    """READ-ONLY, any circuit layout: every PUB's counts and ISA circuit hash."""
    job = service.job(job_id)
    status = str(job.status())
    if "DONE" not in status.upper():
        raise RuntimeError(f"job {job_id} not completed (status={status})")
    result = job.result()
    pubs = [dict(sorted(list(r.data.values())[0].get_counts().items())) for r in result]
    isa: List[Optional[str]] = []
    try:
        for pub in job.inputs.get("pubs", []):
            qc = pub[0] if isinstance(pub, (list, tuple)) else getattr(pub, "circuit", pub)
            isa.append(circuit_sha256(qc))
    except Exception as exc:
        isa = [None] * len(pubs)
        print(f"[warn] job inputs unavailable: {type(exc).__name__}", file=sys.stderr)
    backend = job.backend()
    return {"source": "ibm_live_read_only", "layout": "raw", "job_id": job.job_id(),
            "backend": getattr(backend, "name", str(backend)), "job_status": status,
            "pubs": pubs, "isa_circuit_sha256": isa}


def build_raw_receipt(m: Dict[str, Any]) -> Dict[str, Any]:
    r = dict(m)
    r["measurement_digest_sha256"] = raw_digest(m["job_id"], m["backend"], m["pubs"])
    r["shots_per_pub"] = [sum(c.values()) for c in m["pubs"]]
    r["boundary"] = BOUNDARY
    return r


def compare_raw(receipt: Dict[str, Any], ref_path: Path) -> Dict[str, Any]:
    """Reference JSON: {"job_id", "backend", "pubs": [counts, ...]} or a single "counts" object."""
    ref = json.loads(ref_path.read_text(encoding="utf-8"))
    ref_pubs = ref.get("pubs") or [ref["counts"]]
    ref_pubs = [dict(sorted((k, int(v)) for k, v in c.items())) for c in ref_pubs]
    checks = {
        "job_id": receipt["job_id"] == ref["job_id"],
        "backend": receipt["backend"] == ref["backend"],
        "pub_count": len(receipt["pubs"]) == len(ref_pubs),
        "counts": receipt["pubs"] == ref_pubs,
        "measurement_digest": receipt["measurement_digest_sha256"] == raw_digest(ref["job_id"], ref["backend"], ref_pubs),
    }
    return {"reference": ref_path.name, "checks": checks, "all_match": all(checks.values())}


def make_service(account: Optional[str], channel: Optional[str] = None) -> Any:
    """Builds a QiskitRuntimeService. Never called by the offline tests with a real client."""
    from qiskit_ibm_runtime import QiskitRuntimeService
    if account:
        return QiskitRuntimeService(name=account)
    token, instance = os.environ.get("QF_PROV_IBM_API_KEY"), os.environ.get("QF_PROV_IBM_INSTANCE")
    if not token or not instance:
        raise SystemExit("set QF_PROV_IBM_API_KEY and QF_PROV_IBM_INSTANCE, or pass --account")
    channel = channel or os.environ.get("QF_PROV_IBM_CHANNEL") or DEFAULT_CHANNEL
    if channel not in CHANNELS:
        raise SystemExit(f"unknown channel {channel!r}; expected one of {CHANNELS}")
    return QiskitRuntimeService(channel=channel, token=token, instance=instance)


# --------------------------------------------------------------------------- receipt & compare

def build_receipt(m: Dict[str, Any]) -> Dict[str, Any]:
    receipt = {k: v for k, v in m.items() if k != "arrays"}
    receipt["counts"] = dict(zip([p.split("_", 2)[2] for p in GHZ_PUBS], m["arrays"]))
    receipt["measurement_digest_sha256"] = measurement_digest(m["job_id"], m["backend"], m["arrays"])
    receipt["metrics"] = ghz_metrics_bps(m["arrays"])
    receipt["boundary"] = BOUNDARY
    return receipt


def compare(receipt: Dict[str, Any], record: Dict[str, Any]) -> Dict[str, Any]:
    ref = build_receipt(record)
    checks = {
        "job_id": receipt["job_id"] == ref["job_id"],
        "backend": receipt["backend"] == ref["backend"],
        "counts": receipt["counts"] == ref["counts"],
        "measurement_digest": receipt["measurement_digest_sha256"] == ref["measurement_digest_sha256"],
    }
    notes = []
    if any(receipt.get("isa_circuit_sha256") or []) and receipt.get("source") == "ibm_live_read_only":
        if any(ref["isa_circuit_sha256"]):
            checks["isa_circuit_sha256"] = receipt["isa_circuit_sha256"] == ref["isa_circuit_sha256"]
        else:
            # Older records predate circuit hashing: nothing to compare against. Report, don't fail or pass.
            notes.append("isa_circuit_sha256 not present in reference record; live hashes reported but NOT compared")
    out = {"reference_record": record["record_path"], "checks": checks, "all_match": all(checks.values())}
    if notes:
        out["notes"] = notes
    return out


def main(argv: Optional[List[str]] = None, service: Any = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--record", type=Path, help="offline: saved raw_acquisition.json")
    src.add_argument("--live", action="store_true", help="live READ-ONLY retrieval (requires --job-id)")
    ap.add_argument("--job-id")
    ap.add_argument("--account", help="saved QiskitRuntimeService account name")
    ap.add_argument("--channel", choices=CHANNELS,
                    help=f"IBM channel (default: $QF_PROV_IBM_CHANNEL or {DEFAULT_CHANNEL}); "
                         "use the channel the instance was created on")
    ap.add_argument("--compare-record", type=Path)
    ap.add_argument("--layout", choices=("ghz5", "raw"), default="ghz5",
                    help="ghz5: Kingston 5-circuit GHZ witness (default); raw: any layout, all PUB counts")
    ap.add_argument("--compare-counts", type=Path, help="raw layout: reference JSON {job_id, backend, counts|pubs}")
    ap.add_argument("--out", type=Path, help="write receipt JSON here")
    args = ap.parse_args(argv)

    if args.layout == "raw":
        if not (args.live and args.job_id):
            ap.error("--layout raw requires --live --job-id")
        receipt = build_raw_receipt(fetch_live_raw(args.job_id, service or make_service(args.account, args.channel)))
        rc = 0
        if args.compare_counts:
            receipt["comparison"] = compare_raw(receipt, args.compare_counts)
            rc = 0 if receipt["comparison"]["all_match"] else 1
        text = json.dumps(receipt, indent=2, sort_keys=True)
        if args.out:
            args.out.write_text(text + "\n", encoding="utf-8")
        print(text)
        return rc

    if args.live:
        if not args.job_id:
            ap.error("--live requires --job-id")
        m = fetch_live(args.job_id, service or make_service(args.account, args.channel))
    else:
        m = load_record(args.record)
        if m["record_checksum_ok"] is False:
            print("[FAIL] record does not match its checksums.sha256", file=sys.stderr)
            return 1

    receipt = build_receipt(m)
    rc = 0
    if args.compare_record:
        receipt["comparison"] = compare(receipt, load_record(args.compare_record))
        rc = 0 if receipt["comparison"]["all_match"] else 1
    text = json.dumps(receipt, indent=2, sort_keys=True)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return rc


if __name__ == "__main__":
    sys.exit(main())
