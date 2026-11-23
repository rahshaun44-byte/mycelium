#!/usr/bin/env python3
"""End-to-end 2-of-3 TPM quorum check for QuantumFlexUSDCSettler on a local anvil chain.

Deploys MockUSDC + the settler, registers three P-256 attesters (two TPM keys plus the
Pixel StrongBox public key), sets the threshold to 2 and settles with real TPM
signatures produced by scripts/tpm_p256_attester.py. Also checks that one signature,
a duplicated signature and a signature over a different digest are all refused.

    tpm_quorum_anvil_e2e.py --tcti-a swtpm:port=2321 --tcti-b swtpm:port=2331   (simulators)
    tpm_quorum_anvil_e2e.py --tcti-a device --tcti-b ssh:g6pro                  (Yoga + g6pro chips)

No network beyond the local anvil RPC. Nothing is broadcast to any public chain.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization

REPO = Path(__file__).resolve().parents[1]
RPC = "http://127.0.0.1:8546"
# anvil's well-known dev account 0 (public test key, holds no real funds)
DEV_PK = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
DEV_ADDR = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
RECIPIENT = "0x0000000000000000000000000000000000000F01"
PIXEL_PEM = Path.home() / ".config/quantumflex/devices/pixel-11-pro.pem"
SETTLEMENT_T = "(bytes32,string,address,uint256,uint256,int256,uint256)"
SIG_T = "(bytes32,bytes32,bytes32,bytes32)[]"


def sh(*args: str, env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(args, capture_output=True, text=True, cwd=REPO, env=env)
    if check and proc.returncode != 0:
        raise SystemExit(f"[FAIL] {' '.join(args[:4])} ...\n{proc.stdout}\n{proc.stderr}")
    return proc


def cast_send(to: str, sig: str, *a: str, check: bool = True) -> subprocess.CompletedProcess:
    return sh("cast", "send", "--rpc-url", RPC, "--private-key", DEV_PK, to, sig, *a, check=check)


def deploy(contract: str, *ctor: str) -> str:
    args = ["forge", "create", "--rpc-url", RPC, "--private-key", DEV_PK, "--broadcast", contract]
    if ctor:
        args += ["--constructor-args", *ctor]
    out = sh(*args).stdout
    for line in out.splitlines():
        if line.startswith("Deployed to:"):
            return line.split()[-1]
    raise SystemExit(f"[FAIL] no address in forge output:\n{out}")


REMOTE_TOOL = "~/qf-attester/tpm_p256_attester.py"


def tpm(where: str, *args: str) -> dict:
    """where = a TPM2TOOLS_TCTI string for a local TPM, or ssh:HOST to use HOST's own TPM."""
    if where.startswith("ssh:"):
        host = where[4:]
        sh("ssh", "-o", "BatchMode=yes", host, "mkdir -p ~/qf-attester")
        sh("scp", "-q", "scripts/tpm_p256_attester.py", f"{host}:qf-attester/")
        return json.loads(sh("ssh", "-o", "BatchMode=yes", host, f"~/qf-attester/venv/bin/python3 {REMOTE_TOOL} " + " ".join(args)).stdout)
    env = dict(os.environ)
    if where != "device":
        env["TPM2TOOLS_TCTI"] = where
    return json.loads(sh(sys.executable, "scripts/tpm_p256_attester.py", *args, env=env).stdout)


def pixel_key() -> tuple[str, str]:
    nums = serialization.load_pem_public_key(PIXEL_PEM.read_bytes()).public_numbers()
    return f"0x{nums.x:064x}", f"0x{nums.y:064x}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tcti-a", required=True, help="TCTI string, \"device\" for this host's TPM, or ssh:HOST")
    ap.add_argument("--tcti-b", help="TPM holding attester B (signs live)")
    ap.add_argument("--handle", default="0x81000010")
    args = ap.parse_args()
    if not args.tcti_b:
        raise SystemExit("--tcti-b is required for the live two-TPM run")

    anvil = subprocess.Popen(["anvil", "--port", "8546", "--silent"])
    try:
        time.sleep(2)
        a = tpm(args.tcti_a, "pubkey", "--handle", args.handle)
        b = tpm(args.tcti_b, "pubkey", "--handle", args.handle)
        px, py = pixel_key()
        for name, k in (("A", a), ("B", b)):
            assert k["tpm_resident_non_exportable"], f"attester {name} is not TPM-resident"
        print(f"attester A {a['qx'][:18]}…  B {b['qx'][:18]}…  Pixel {px[:18]}…")

        usdc = deploy("contracts/MockUSDC.sol:MockUSDC")
        settler = deploy("contracts/QuantumFlexUSDCSettler.sol:QuantumFlexUSDCSettler", usdc, DEV_ADDR)
        cast_send(settler, "setAttester(bytes32,bytes32)", a["qx"], a["qy"])
        cast_send(settler, "addAttester(bytes32,bytes32)", b["qx"], b["qy"])
        cast_send(settler, "addAttester(bytes32,bytes32)", px, py)
        cast_send(settler, "setAttestationThreshold(uint256)", "2")
        cast_send(settler, "setMaxPayout(uint256)", str(100 * 10**6))
        cast_send(settler, "setLegacySettlementAllowed(bool)", "true")
        cast_send(usdc, "mint(address,uint256)", DEV_ADDR, str(50 * 10**6))
        cast_send(usdc, "approve(address,uint256)", settler, str(50 * 10**6))
        cast_send(settler, "depositEscrow(uint256)", str(50 * 10**6))
        count = sh("cast", "call", "--rpc-url", RPC, settler, "registeredAttestersCount()(uint256)").stdout.strip()
        print(f"settler {settler}: {count} attesters, threshold 2")

        payload = b'{"job":"tpm-quorum-e2e","ts":%d}' % int(time.time())
        block_hash = "0x" + hashlib.sha256(payload).hexdigest()
        deadline = int(time.time()) + 3600
        s = f"({block_hash},tpm-quorum-e2e,{RECIPIENT},{10**6},9258,0,{deadline})"
        digest = sh("cast", "call", "--rpc-url", RPC, settler,
                    f"settlementDigest({SETTLEMENT_T})(bytes32)", s).stdout.strip()

        sa = tpm(args.tcti_a, "sign", "--handle", args.handle, "--digest", digest)
        sb = tpm(args.tcti_b, "sign", "--handle", args.handle, "--digest", digest)
        other = tpm(args.tcti_b, "sign", "--handle", args.handle, "--digest", "0x" + "11" * 32)

        def sigs(*items: dict) -> str:
            return "[" + ",".join(f"({x['r']},{x['s']},{x['qx']},{x['qy']})" for x in items) + "]"

        fn = f"executeMicroSettlementThreshold({SETTLEMENT_T},bytes,{SIG_T})"
        pl = "0x" + payload.hex()
        results = {}
        for label, sg in (("one signature", sigs(sa)),
                          ("duplicate signature", sigs(sa, sa)),
                          ("B signed another digest", sigs(sa, other))):
            r = cast_send(settler, fn, s, pl, sg, check=False)
            results[label] = "REFUSED" if r.returncode != 0 else "ACCEPTED"
        r = cast_send(settler, fn, s, pl, sigs(sa, sb), check=False)
        results["A + B (2-of-3)"] = "SETTLED" if r.returncode == 0 else "FAILED:\n" + r.stderr[-400:]
        bal = sh("cast", "call", "--rpc-url", RPC, usdc, "balanceOf(address)(uint256)", RECIPIENT).stdout.split()[0]
        replay = cast_send(settler, fn, s, pl, sigs(sa, sb), check=False)
        results["replay of the same settlement"] = "REFUSED" if replay.returncode != 0 else "ACCEPTED"

        for k, v in results.items():
            print(f"  {k:32s} {v}")
        print(f"  recipient balance (6 dp)         {bal}")
        ok = (results["A + B (2-of-3)"] == "SETTLED" and int(bal) > 0
              and all(v == "REFUSED" for k, v in results.items() if k != "A + B (2-of-3)"))
        print("RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        anvil.terminate()


if __name__ == "__main__":
    sys.exit(main())
