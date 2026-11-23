#!/usr/bin/env python3
"""Ask the Pixel (Titan M3 StrongBox operator key) to approve a settlement, over adb.

The phone must have the QuantumFlex app open in the foreground. It parses the nine
fields, computes the EIP-712 digest itself, shows an Approve dialog, and only signs if
the operator taps Approve. The result comes back on logcat (tag QFSettlement).

    pixel_settlement_approve.py --chain-id 5042002 --settler 0x... --block-hash 0x... \\
        --job-id JOB --recipient 0x... --amount 10000 --correlation 9258 --witness 0 \\
        --deadline UNIX [--expect-digest 0x...] [--timeout 120]

Prints {"r","s","qx","qy","digest"} as JSON on success; exits non-zero otherwise.
--expect-digest makes the script refuse a signature over any other digest (e.g. the one
the settler returns for the same fields via settlementDigest()).
"""
from __future__ import annotations

import argparse
import base64
import json
import secrets
import subprocess
import sys
import time

ACTION = "com.quantumflex.sentinel.SETTLEMENT_REQUEST"
PACKAGE = "com.quantumflex.sentinel"
TAG = "QFSettlement"


def adb(*args: str) -> str:
    proc = subprocess.run(["adb", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"[FAIL] adb {' '.join(args[:3])}: {proc.stderr.strip()}")
    return proc.stdout


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("chain-id", "settler", "block-hash", "job-id", "recipient", "amount",
                 "correlation", "witness", "deadline"):
        ap.add_argument(f"--{name}", required=True)
    ap.add_argument("--expect-digest")
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args()

    fields = "\n".join([
        f"chainId={a.chain_id}", f"settler={a.settler}", f"blockHash={a.block_hash}",
        f"jobId={a.job_id}", f"recipient={a.recipient}", f"amountUSDC={a.amount}",
        f"correlationBps={a.correlation}", f"witnessUcbBps={a.witness}", f"deadline={a.deadline}",
    ])
    # The app only listens while it is on screen; a request sent otherwise is silently dropped.
    if f"{PACKAGE}/" not in adb("shell", "dumpsys activity activities | grep topResumedActivity"):
        print("[..] bringing the QuantumFlex app to the front", file=sys.stderr)
        adb("shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
        for _ in range(10):
            time.sleep(1)
            if f"{PACKAGE}/" in adb("shell", "dumpsys activity activities | grep topResumedActivity"):
                break
        else:
            raise SystemExit("[STOP] QuantumFlex app is not in the foreground (screen locked?); unlock the Pixel")
        time.sleep(1)  # let onResume register the receiver

    req_id = "yoga-" + secrets.token_hex(8)
    since = adb("shell", "date '+%m-%d %H:%M:%S.000'").strip()
    adb("shell", "am", "broadcast", "-a", ACTION, "-p", PACKAGE, "--es", "id", req_id,
        "--es", "fields_b64", base64.b64encode(fields.encode()).decode())
    print(f"[..] proposal {req_id} sent; approve or decline it on the Pixel", file=sys.stderr)

    deadline = time.time() + a.timeout
    while time.time() < deadline:
        out = adb("logcat", "-d", "-v", "raw", "-T", since, "-s", f"{TAG}:I")
        for line in out.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("id") != req_id:
                continue
            if "error" in obj:
                raise SystemExit(f"[STOP] Pixel: {obj['error']}")
            if a.expect_digest and obj.get("digest", "").lower() != a.expect_digest.lower():
                raise SystemExit(f"[STOP] Pixel signed digest {obj.get('digest')}, expected {a.expect_digest}")
            print(json.dumps({k: obj[k] for k in ("r", "s", "qx", "qy", "digest")}, indent=2))
            return 0
        time.sleep(1)
    raise SystemExit("[STOP] no answer from the Pixel (is the app open in the foreground?)")


if __name__ == "__main__":
    sys.exit(main())
