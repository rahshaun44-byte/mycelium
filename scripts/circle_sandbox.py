#!/usr/bin/env python3
"""Operator CLI for the Circle W3S SANDBOX settlement path.

Replaces ad-hoc snippets. Sandbox only: CircleSandboxClient refuses non-TEST
keys and non-testnet chains; live dispatch stays fail-closed elsewhere.

  circle_sandbox.py status
  circle_sandbox.py create-wallet --name qfx-arc-recipient
  circle_sandbox.py transfer --to 0x... --amount 0.01 [--intent-key KEY] [--wait 120]
  circle_sandbox.py poll KEY [--wait 120]
  circle_sandbox.py recover KEY

Config (all 0600 under ~/.config/qf): circle.env (CIRCLE_API_KEY, CIRCLE_WALLET_ID,
CIRCLE_USDC_TOKEN_ID), circle_entity_secret.hex, circle_sandbox_setup.json
(wallet set id, saved idempotency keys). Intents: circle_sandbox_intents.sqlite3.
Re-running transfer with the same --intent-key resumes it; it never resubmits.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api_node.circle_sandbox_transport import (  # noqa: E402
    ARC_TESTNET_CHAIN_ID,
    CircleSandboxClient,
    FileEntitySecretProvider,
    SandboxSettlementDispatcher,
    micro_usdc_to_decimal_string,
)
from api_node.circle_usdc_settlement import DurableIdempotencyStore, scale_to_micro_usdc  # noqa: E402

CFG = Path(os.environ.get("QF_CIRCLE_CONFIG_DIR", Path.home() / ".config" / "qf"))
SETUP = CFG / "circle_sandbox_setup.json"
INTENTS_DB = CFG / "circle_sandbox_intents.sqlite3"
WALLET_SET_ID = "8bf03102-b320-5c05-868a-86a646bb6ffe"
CHAIN = "ARC-TESTNET"


def _env() -> dict:
    env = {}
    for line in (CFG / "circle.env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip("\"'")
    return env


def _setup() -> dict:
    return json.loads(SETUP.read_text()) if SETUP.exists() else {}


def _save_setup(state: dict) -> None:
    fd = os.open(SETUP, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f, indent=2)
        f.write("\n")


def _client(env: dict) -> CircleSandboxClient:
    return CircleSandboxClient(env["CIRCLE_API_KEY"], FileEntitySecretProvider(CFG / "circle_entity_secret.hex"))


def _dispatcher(env: dict, client: CircleSandboxClient) -> SandboxSettlementDispatcher:
    wallet_id = env["CIRCLE_WALLET_ID"]
    source = next((w["address"] for w in client.list_wallets(WALLET_SET_ID) if w["id"] == wallet_id), None)
    if not source:
        sys.exit(f"source wallet {wallet_id} not found in wallet set")
    return SandboxSettlementDispatcher(
        DurableIdempotencyStore(INTENTS_DB), client,
        wallet_id=wallet_id, token_id=env["CIRCLE_USDC_TOKEN_ID"],
        chain_id=ARC_TESTNET_CHAIN_ID, source_address=source,
    )


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def cmd_status(args, env, client):
    token = env.get("CIRCLE_USDC_TOKEN_ID")
    for w in client.list_wallets(WALLET_SET_ID):
        line = f"{w['id']}  {w['blockchain']:<13} {w['address']}  {w.get('state')}"
        if w["blockchain"] == CHAIN:
            bal = client.get_balances(w["id"]).get(token)
            line += f"  USDC={bal['amount'] if bal else '0'}"
        if w["id"] == env.get("CIRCLE_WALLET_ID"):
            line += "  <- source"
        print(line)
    if INTENTS_DB.exists():
        import sqlite3
        con = sqlite3.connect(INTENTS_DB)
        rows = con.execute("SELECT intent_key, status, amount_micro_usdc, recipient, gateway_tx_id FROM settlement_idempotency_keys ORDER BY created_at").fetchall()
        con.close()
        print(f"\nintents ({len(rows)}):")
        for ik, st, amt, to, gid in rows:
            print(f"  {ik:<40} {st:<24} {micro_usdc_to_decimal_string(amt):>10} -> {to}  {gid or ''}")


def cmd_create_wallet(args, env, client):
    state = _setup()
    slot = f"wallet_idempotency_key::{args.name}"
    key = state.setdefault(slot, str(uuid.uuid4()))
    _save_setup(state)  # persist the key BEFORE the call, so a retry can't create a duplicate
    wallets = client.create_wallets(WALLET_SET_ID, CHAIN, key, name=args.name)
    for w in wallets:
        state[f"wallet::{args.name}"] = {"id": w["id"], "address": w["address"]}
    _save_setup(state)
    _print(wallets)


def cmd_transfer(args, env, client):
    d = _dispatcher(env, client)
    micro = int(scale_to_micro_usdc(args.amount))
    key = args.intent_key or f"sandbox::{uuid.uuid4()}"
    if d.source_address and args.to.lower() == d.source_address and not d.store.get_intent(key):
        sys.exit("refusing self-transfer: --to is the source wallet's own address (nothing recorded)")
    d.store.get_or_create(key, args.to, micro, chain_id=ARC_TESTNET_CHAIN_ID, source_wallet_id=d.wallet_id)
    print(f"intent_key: {key}")
    intent = d.store.get_intent(key)
    if intent["status"] == "INTENT_PERSISTED":
        _print(d.dispatch(key))
    else:
        print(f"intent already {intent['status']}; resuming (no resubmit)")
    if args.wait:
        _print(d.wait(key, timeout_s=args.wait))


def cmd_poll(args, env, client):
    d = _dispatcher(env, client)
    _print(d.wait(args.intent_key, timeout_s=args.wait) if args.wait else d.poll(args.intent_key))


def cmd_recover(args, env, client):
    _print(_dispatcher(env, client).recover(args.intent_key))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    cw = sub.add_parser("create-wallet"); cw.add_argument("--name", required=True)
    t = sub.add_parser("transfer")
    t.add_argument("--to", required=True); t.add_argument("--amount", required=True)
    t.add_argument("--intent-key"); t.add_argument("--wait", type=float, default=0)
    po = sub.add_parser("poll"); po.add_argument("intent_key"); po.add_argument("--wait", type=float, default=0)
    rc = sub.add_parser("recover"); rc.add_argument("intent_key")
    args = p.parse_args()
    env = _env()
    client = _client(env)
    {"status": cmd_status, "create-wallet": cmd_create_wallet, "transfer": cmd_transfer,
     "poll": cmd_poll, "recover": cmd_recover}[args.cmd](args, env, client)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
