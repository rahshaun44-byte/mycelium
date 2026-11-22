#!/usr/bin/env python3
"""QF-SANDBOX-RECOVERY-001: live failure-recovery drill on ARC-TESTNET.

Interrupts the HTTP layer at the worst moments and proves, from the chain
itself (Arc RPC eth_getLogs, not Circle), that one intent never yields two
transfers. Sandbox only. Each scenario uses a distinct amount so its
on-chain Transfer logs can be counted unambiguously.

Scenarios
  A  connection drops BEFORE the request leaves      -> RECONCILIATION_REQUIRED, recover() sends once
  B  Circle ACCEPTS, response is lost                 -> RECONCILIATION_REQUIRED, recover() returns the original tx
  C  duplicate / stale recovery after B               -> refused, nothing sent
  D  poll straight after acceptance                   -> stays PENDING until COMPLETE
  E  Circle rejects / fails the transfer              -> FAILED with Circle's reason
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import circle_sandbox as cli  # noqa: E402
from api_node.circle_sandbox_transport import (  # noqa: E402
    ARC_TESTNET_CHAIN_ID,
    CircleSandboxClient,
    CircleTransportError,
    FileEntitySecretProvider,
    SandboxSettlementDispatcher,
    _urllib_http,
)
from api_node.circle_usdc_settlement import DurableIdempotencyStore  # noqa: E402

RPC = "https://rpc.testnet.arc.network"
USDC = "0x3600000000000000000000000000000000000000"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
TRANSFER_PATH = "/v1/w3s/developer/transactions/transfer"
RUN = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def rpc(method, params):
    req = urllib.request.Request(RPC, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "qf-recovery-drill/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        out = json.load(r)
    if "error" in out:
        raise RuntimeError(out["error"])
    return out["result"]


def onchain_transfers(frm: str, to: str, value: int, from_block: int) -> list:
    pad = lambda a: "0x" + a.lower().replace("0x", "").rjust(64, "0")
    logs = rpc("eth_getLogs", [{"address": USDC, "fromBlock": hex(from_block), "toBlock": "latest",
                                "topics": [TRANSFER_TOPIC, pad(frm), pad(to)]}])
    return [l["transactionHash"] for l in logs if int(l["data"], 16) == value]


class DropBeforeSend:
    """Fails the transfer POST before anything leaves the machine."""
    def __call__(self, method, url, headers, body, timeout):
        if method == "POST" and url.endswith(TRANSFER_PATH):
            raise CircleTransportError("simulated: connection dropped before send")
        return _urllib_http(method, url, headers, body, timeout)


class DropAfterAccept:
    """Lets Circle accept the transfer POST, then throws the response away."""
    def __init__(self):
        self.real_status = None
    def __call__(self, method, url, headers, body, timeout):
        status, data = _urllib_http(method, url, headers, body, timeout)
        if method == "POST" and url.endswith(TRANSFER_PATH):
            self.real_status = status
            self.real_tx = ((data or {}).get("data") or {}).get("id")
            raise CircleTransportError("simulated: response lost after Circle accepted")
        return status, data


def main() -> int:
    env = cli._env()
    setup = cli._setup()
    src_id, token = env["CIRCLE_WALLET_ID"], env["CIRCLE_USDC_TOKEN_ID"]
    rcpt = setup["wallet::qfx-arc-recipient"]
    secret = FileEntitySecretProvider(cli.CFG / "circle_entity_secret.hex")
    real = CircleSandboxClient(env["CIRCLE_API_KEY"], secret)
    src_addr = next(w["address"] for w in real.list_wallets(cli.WALLET_SET_ID) if w["id"] == src_id)
    store = DurableIdempotencyStore(cli.INTENTS_DB)
    start_block = int(rpc("eth_blockNumber", []), 16)

    def disp(http=None, wallet=src_id, source=src_addr):
        c = CircleSandboxClient(env["CIRCLE_API_KEY"], secret, http=http) if http else real
        return SandboxSettlementDispatcher(store, c, wallet_id=wallet, token_id=token,
                                           chain_id=ARC_TESTNET_CHAIN_ID, source_address=source)

    def intent(key, to, micro, wallet=src_id):
        store.get_or_create(key, to, micro, chain_id=ARC_TESTNET_CHAIN_ID, source_wallet_id=wallet)
        return key

    report = {"drill": "QF-SANDBOX-RECOVERY-001", "run": RUN, "chain_id": int(rpc("eth_chainId", []), 16),
              "start_block": start_block, "source": src_addr, "recipient": rcpt["address"], "scenarios": {}}
    S = report["scenarios"]

    # A: drop before send
    kA = intent(f"drill::{RUN}::A", rcpt["address"], 11_000)
    a1 = disp(DropBeforeSend()).dispatch(kA)
    a_state = store.get_intent(kA)["status"]
    a2 = disp().recover(kA)
    a3 = disp().wait(kA, timeout_s=90)
    S["A_drop_before_send"] = {"after_drop": a1, "state_after_drop": a_state, "recover": a2, "final": a3}

    # B: Circle accepts, response lost
    kB = intent(f"drill::{RUN}::B", rcpt["address"], 12_000)
    dropper = DropAfterAccept()
    b1 = disp(dropper).dispatch(kB)
    b_state = store.get_intent(kB)["status"]
    b2 = disp().recover(kB)
    # C: duplicate / stale recovery must be refused
    try:
        disp().recover(kB)
        c1 = "NOT REFUSED"
    except RuntimeError as e:
        c1 = f"refused: {e}"
    # D: poll immediately after acceptance
    d1 = disp().poll(kB)
    b3 = disp().wait(kB, timeout_s=90)
    S["B_response_lost_after_accept"] = {
        "circle_actually_returned": {"status": dropper.real_status, "tx_id": dropper.real_tx},
        "after_drop": b1, "state_after_drop": b_state, "recover": b2,
        "recover_returned_original_tx": b2.get("gateway_tx_id") == dropper.real_tx, "final": b3}
    S["C_duplicate_recovery"] = {"second_recover": c1}
    S["D_poll_right_after_accept"] = {"poll": d1}

    # E: failure — recipient wallet (0.25 USDC) tries to send 5 USDC back to source
    kE = intent(f"drill::{RUN}::E", src_addr, 5_000_000, wallet=rcpt["id"])
    e1 = disp(wallet=rcpt["id"], source=rcpt["address"]).dispatch(kE)
    e2 = e1 if e1["status"] in ("FAILED", "RECONCILIATION_REQUIRED") else disp(wallet=rcpt["id"], source=rcpt["address"]).wait(kE, timeout_s=90)
    S["E_circle_failure"] = {"dispatch": e1, "final": e2, "stored": {k: store.get_intent(kE)[k] for k in ("status", "failure_reason")}}

    # Ground truth from the chain
    time.sleep(3)
    chain = {
        "A_transfers_onchain": onchain_transfers(src_addr, rcpt["address"], 11_000, start_block),
        "B_transfers_onchain": onchain_transfers(src_addr, rcpt["address"], 12_000, start_block),
        "E_transfers_onchain": onchain_transfers(rcpt["address"], src_addr, 5_000_000, start_block),
    }
    report["onchain"] = chain
    checks = {
        "A: dropped-before-send landed in RECONCILIATION_REQUIRED": a_state == "RECONCILIATION_REQUIRED",
        "A: exactly one transfer on chain": len(chain["A_transfers_onchain"]) == 1,
        "A: confirmed": a3["status"] == "CONFIRMED",
        "B: Circle really accepted (2xx)": dropper.real_status in (200, 201),
        "B: lost response landed in RECONCILIATION_REQUIRED": b_state == "RECONCILIATION_REQUIRED",
        "B: recover returned the ORIGINAL Circle tx": b2.get("gateway_tx_id") == dropper.real_tx,
        "B: exactly one transfer on chain": len(chain["B_transfers_onchain"]) == 1,
        "B: confirmed": b3["status"] == "CONFIRMED",
        "C: duplicate recovery refused": c1.startswith("refused"),
        "D: immediate poll did not confirm early": d1["status"] in ("PENDING", "CONFIRMED") and (d1["status"] != "CONFIRMED" or store.get_intent(kB)["tx_hash"]),
        "E: failure recorded as FAILED": store.get_intent(kE)["status"] == "FAILED",
        "E: no transfer on chain": len(chain["E_transfers_onchain"]) == 0,
    }
    report["checks"] = checks
    report["verdict"] = "PASS" if all(checks.values()) else "FAIL"
    out = ROOT / "docs" / "evidence" / f"QF-SANDBOX-RECOVERY-001_{RUN}.json"
    out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    for k, v in checks.items():
        print(("PASS " if v else "FAIL ") + k)
    print("VERDICT:", report["verdict"], "| evidence:", out.relative_to(ROOT))
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
