#!/usr/bin/env python3
"""QF-ARC-03 post-remediation security attestation (READ-ONLY).

- Never reads, prints, or touches private keys or keystore passwords.
- Sends no transactions. Only eth_call / eth_getBalance / eth_getCode / eth_getTransactionReceipt.
- Every on-chain observation is pinned to one block number.
- Any RPC failure or malformed response yields NOT_VERIFIED, never PASS.
"""
import hashlib, json, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

RPC = "https://rpc.testnet.arc.io"
EXPECTED_CHAIN = 5042002
SETTLER = "0xE09369f4DBdE7BbE7d4dE9555BC2102A71445847"
USDC = "0x3600000000000000000000000000000000000000"
RETIRED_WALLET = "0xE48871A3431c9C8545291f3E94A9548d064e88E5"
BROADCAST = Path("/home/quant/Documents/qf/broadcast/DeployQuantumFlexUSDCSettler.s.sol/5042002/run-latest.json")
OUT = Path("/home/quant/mycelium/QUANTUMFLEX_RESEARCH_EVIDENCE/05_SMART_CONTRACTS/QF_ARC_03_POST_REMEDIATION_SECURITY_ATTESTATION.json")
REPOS = ["/home/quant/mycelium", "/home/quant/Documents/qf"]


def run(args, cwd=None):
    p = subprocess.run(args, capture_output=True, text=True, timeout=60, cwd=cwd)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def cast(*args):
    rc, out, err = run(["cast", *args, "--rpc-url", RPC])
    return {"ok": rc == 0 and out != "", "raw": out, "error": err if rc else None}


def first_token(raw):
    return raw.split()[0] if raw else ""


checks = []


def record(cid, name, status, evidence, limitation=None):
    checks.append({"id": cid, "check": name, "status": status, "evidence": evidence, "limitation": limitation})


# --- Chain identity and block pin ---
cid = cast("chain-id")
chain_ok = cid["ok"] and first_token(cid["raw"]) == str(EXPECTED_CHAIN)
bn = cast("block-number")
block = first_token(bn["raw"]) if bn["ok"] else None
record("C0", "RPC reachable, chain id = 5042002, block pinned",
       "PASS" if chain_ok and block else "NOT_VERIFIED",
       {"chain_id_raw": cid["raw"], "pinned_block": block, "errors": [cid["error"], bn["error"]]})
if not (chain_ok and block):
    print("ABORT: cannot pin chain/block; nothing else can be attested.", file=sys.stderr)

B = ["--block", block] if block else []


def call(sig, *a, to=SETTLER):
    return cast("call", to, sig, *a, *B)


def gate(cid_, name, res, predicate, limitation=None):
    if not res["ok"]:
        record(cid_, name, "NOT_VERIFIED", {"raw": res["raw"], "error": res["error"], "block": block}, limitation)
        return
    try:
        passed = predicate(res["raw"])
    except Exception as e:  # malformed response
        record(cid_, name, "NOT_VERIFIED", {"raw": res["raw"], "parse_error": str(e), "block": block}, limitation)
        return
    record(cid_, name, "PASS" if passed else "FAIL", {"raw": res["raw"], "block": block}, limitation)


ZERO32 = lambda r: int(first_token(r), 16) == 0
ZEROINT = lambda r: int(first_token(r)) == 0

if chain_ok and block:
    code = cast("codesize", SETTLER, *B)
    gate("C1", "Contract code exists at settler address", code, lambda r: int(first_token(r)) > 0)
    gate("C2", "paused() == true", call("paused()(bool)"), lambda r: first_token(r) == "true")
    gate("C3", "attesterQx() == 0", call("attesterQx()(bytes32)"), ZERO32)
    gate("C4", "attesterQy() == 0", call("attesterQy()(bytes32)"), ZERO32)
    gate("C5", "maxPayoutUSDC() == 0", call("maxPayoutUSDC()(uint256)"), ZEROINT)
    gate("C6", "escrowBalance() == 0 (contract self-report)", call("escrowBalance()(uint256)"), ZEROINT)
    gate("C7", "USDC.balanceOf(settler) == 0 (independent token query)",
         call("balanceOf(address)(uint256)", SETTLER, to=USDC), ZEROINT,
         "Only the configured USDC token was checked; other ERC-20s sent to the contract are not enumerated.")
    gate("C8", "Native balance of settler == 0", cast("balance", SETTLER, *B), ZEROINT,
         "On Arc, native balance and USDC are related via precompile; both are checked separately.")
    own = call("owner()(address)")
    gate("C9", "owner() == retired testnet wallet (expected; documents who can still administer)", own,
         lambda r: first_token(r).lower() == RETIRED_WALLET.lower(),
         "The retired wallet REMAINS OWNER. It can still unpause, setAttester, setMaxPayout, emergencyWithdraw. "
         "Fail-closed state depends on that key not being used. Its password is treated as compromised.")
    pend = call("pendingOwner()(address)")
    gate("C10", "pendingOwner() == 0x0 (no ownership transfer in flight)", pend,
         lambda r: int(first_token(r), 16) == 0)
    gate("C11", "protocolFeeBps() recorded", call("protocolFeeBps()(uint256)"), lambda r: True,
         "Informational; fee is irrelevant while paused with cap 0.")

# --- Deployment provenance ---
try:
    bj = json.loads(BROADCAST.read_text())
    tx = bj["transactions"][0]
    dep_hash = tx["hash"]
    addr_match = tx["contractAddress"].lower() == SETTLER.lower()
    rc = cast("receipt", dep_hash, "--json")
    rj = json.loads(rc["raw"]) if rc["ok"] else {}
    ok = addr_match and rj.get("status") == "0x1" and (rj.get("contractAddress") or "").lower() == SETTLER.lower()
    record("D1", "Deployment tx receipt matches settler address",
           "PASS" if ok else ("NOT_VERIFIED" if not rc["ok"] else "FAIL"),
           {"deploy_tx": dep_hash, "receipt_block": rj.get("blockNumber"), "gas_used": rj.get("gasUsed"),
            "from": rj.get("from"), "status": rj.get("status")})
except Exception as e:
    record("D1", "Deployment tx receipt matches settler address", "NOT_VERIFIED", {"error": str(e)})

# --- Retired wallet must not appear in any git ref (all branches, tags, reflog) ---
for repo in REPOS:
    rc_, out, err = run(["git", "log", "--all", "--reflog", "-S", RETIRED_WALLET, "--oneline"], cwd=repo)
    if rc_ != 0:
        record(f"G-{Path(repo).name}", f"Retired wallet absent from all git refs + reflog in {repo}",
               "NOT_VERIFIED", {"error": err})
    else:
        record(f"G-{Path(repo).name}", f"Retired wallet absent from all git refs + reflog in {repo}",
               "PASS" if not out else "FAIL", {"matching_commits": out.splitlines()},
               "Covers local refs/reflog only; remote forks, CI logs, and backups are not covered.")

# --- Credential string scan: deliberately NOT performed by this script ---
record("S1", "Exposed credential string absent from files / git objects", "NOT_VERIFIED",
       {"reason": "This script does not embed the credential, so it cannot search for it. "
                  "Earlier scan (grep over mycelium + Documents/qf working trees, git log -S on mycelium HEAD history) reported 0 matches."},
       "Known remaining copies: Antigravity agent transcripts under ~/.gemini/antigravity/brain/*/.system_generated/ "
       "(this session and session 3536982c). Agent tooling, not project files. Password must be treated as compromised regardless.")

# --- Summary ---
statuses = [c["status"] for c in checks]
summary = {s: statuses.count(s) for s in ("PASS", "FAIL", "NOT_VERIFIED")}
script_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()

doc = {
    "artifact": "QF_ARC_03_POST_REMEDIATION_SECURITY_ATTESTATION",
    "disposition": "FROZEN_PENDING_INDEPENDENT_AUDIT",
    "verified_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "network": {"name": "Circle Arc Testnet", "chain_id": EXPECTED_CHAIN, "rpc": RPC},
    "settler": SETTLER,
    "retired_wallet": {"address": RETIRED_WALLET, "status": "RETIRED_COMPROMISED_TESTNET_ONLY",
                       "reason": "Keystore password exposed in plaintext in agent-run commands and shell history."},
    "pinned_block": block,
    "verifier": {"script": str(Path(__file__)), "sha256": script_sha, "mode": "read-only, no keys, no transactions"},
    "summary": summary,
    "checks": checks,
    "known_limitations": [
        "Paused does not mean inert: the owner key can unpause and reconfigure. Fail-closed relies on the retired key never being used.",
        "Only the configured USDC token balance is checked; arbitrary ERC-20s held by the contract are not enumerated.",
        "Git checks cover local refs and reflog only.",
        "No independent third-party review of the contract has been performed.",
        "Earlier assistant summaries contained errors that are corrected in corrections_to_prior_reports."
    ],
    "corrections_to_prior_reports": [
        "The deploy tx was previously listed as '0x1f6cde... block 71810444'. That was wrong: 0x1f6cde was a gasUsed value from the OLD deployment, and 2,676,486 was the pre-broadcast gas ESTIMATE. See check D1 for the real receipt.",
        "Athena was described as retrieving the QF-ARC-03 document from vector memory. It did not: similarity_search returned score 0.0000 with empty text. The document was pasted directly into the prompt.",
        "Athena's synthesis contained factual errors: it stated the settlement was 1,000,000 USDC (actual: 1.00 USDC = 1,000,000 base units) and a 50/50 fee split (actual: 2% / 98%). Its output must not be cited as evidence.",
        "The exposure was caused by the assistant itself running 'cast wallet new --unsafe-password' and embedding the password in a script, not only by user terminal input.",
        "Negative-path results (C7-C10 in Phase 1) were eth_call simulations, not mined failed transactions. Their raw revert data is preserved in the Phase 1 log."
    ],
    "auditor_signoff": {"name": None, "date": None, "status": "PENDING"}
}
OUT.write_text(json.dumps(doc, indent=2) + "\n")
print(json.dumps({"out": str(OUT), "pinned_block": block, "summary": summary, "script_sha256": script_sha}, indent=2))
for c in checks:
    print(f"  [{c['status']:<12}] {c['id']:<16} {c['check']}")
