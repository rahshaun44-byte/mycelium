#!/usr/bin/env python3
"""Daily watch for NEW audit surface; Telegram ping only when something changes.

Checks (all read-only, public endpoints):
  1. Robinhood Chain: AccessControlsRegistry.implementation() -- the beacon every stock token runs. A change means
     brand-new Stock code (workspace: ~/mycelium/audit_targets/robinhood-chain, tests in stock/test).
  2. Sherlock: any contest id not seen before, or any contest whose status is not FINISHED.
  3. Cantina: any competition or bounty id not seen before.

Notifies on: a change in (1), new items in (2)/(3), or a check that STARTS failing (so breakage is not silent).
State: ~/.local/state/qf-opportunity-watch/state.json (0600). Telegram creds are read at send time from
~/.untether/untether.toml (transports.telegram.bot_token / chat_id), so a rotated token is picked up automatically.

  qf_opportunity_watch.py --init      record the current state as baseline, no message
  qf_opportunity_watch.py --dry-run   run checks and print what would be sent, change nothing
  qf_opportunity_watch.py             normal run (systemd timer)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

UA = {"User-Agent": "qf-opportunity-watch/1.0"}
STATE = Path(os.environ.get("QF_WATCH_STATE", Path.home() / ".local/state/qf-opportunity-watch/state.json"))
UNTETHER_CFG = Path.home() / ".untether" / "untether.toml"
RH_RPC = "https://rpc.mainnet.chain.robinhood.com"
RH_REGISTRY = "0xe10b6f6B275de231345c20D14Ab812db62151b00"
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def _get(url: str, timeout: float = 25):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def check_robinhood() -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                       "params": [{"to": RH_REGISTRY, "data": "0x5c60da1b"}, "latest"]}).encode()
    req = urllib.request.Request(RH_RPC, data=body, headers={**UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        res = json.load(r)["result"]
    return {"implementation": "0x" + res[-40:].lower()}


def check_sherlock() -> dict:
    contests, page = {}, 1
    while True:
        d = json.loads(_get(f"https://audits.sherlock.xyz/api/contests?page={page}"))
        for c in d.get("items", []):
            contests[str(c["id"])] = {"title": c.get("title"), "status": c.get("status"),
                                      "prize_pool": c.get("prize_pool"), "starts_at": c.get("starts_at")}
        if not d.get("next_page") or page >= 60:
            break
        page += 1
    if len(contests) < 50:
        raise RuntimeError(f"Sherlock returned only {len(contests)} contests; API shape may have changed")
    return {"contests": contests}


def check_cantina() -> dict:
    comp = sorted(set(re.findall(rf"/competitions/({UUID})", _get("https://cantina.xyz/competitions").decode("utf-8", "replace"))))
    boun = sorted(set(re.findall(rf"/bounties/({UUID})", _get("https://cantina.xyz/opportunities/bounties").decode("utf-8", "replace"))))
    if not boun:
        raise RuntimeError("Cantina bounties page parsed to 0 ids; page shape may have changed")
    return {"competitions": comp, "bounties": boun}


CHECKS = {"robinhood": check_robinhood, "sherlock": check_sherlock, "cantina": check_cantina}


def diff(name: str, old: dict | None, new: dict) -> list[str]:
    if old is None:
        return []
    out = []
    if name == "robinhood" and old.get("implementation") != new["implementation"]:
        out.append(f"🔔 Robinhood Stock implementation CHANGED: {old.get('implementation')} -> {new['implementation']}\n"
                   f"New code behind all stock tokens. Fetch it on Sourcify and rerun audit_targets/robinhood-chain/stock tests.")
    if name == "sherlock":
        for cid, c in new["contests"].items():
            if cid not in old.get("contests", {}):
                out.append(f"🆕 Sherlock contest: {c['title']} (status {c['status']}, pool {c['prize_pool']}) "
                           f"https://audits.sherlock.xyz/contests/{cid}")
            elif c["status"] != "FINISHED" and old["contests"][cid].get("status") != c["status"]:
                out.append(f"📣 Sherlock contest {c['title']} is now {c['status']} https://audits.sherlock.xyz/contests/{cid}")
    if name == "cantina":
        for kind in ("competitions", "bounties"):
            for i in sorted(set(new[kind]) - set(old.get(kind, []))):
                out.append(f"🆕 Cantina {'competition' if kind == 'competitions' else 'bounty'}: https://cantina.xyz/{kind}/{i}")
    return out


def send_telegram(text: str) -> None:
    cfg = tomllib.loads(UNTETHER_CFG.read_text())["transports"]["telegram"]
    data = urllib.parse.urlencode({"chat_id": cfg["chat_id"], "text": text[:4000],
                                   "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{cfg['bot_token']}/sendMessage", data=data, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        if not json.load(r).get("ok"):
            raise RuntimeError("Telegram sendMessage returned ok=false")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    messages, now = [], datetime.now(timezone.utc).isoformat(timespec="seconds")
    for name, fn in CHECKS.items():
        prev = state.get(name, {})
        try:
            cur = fn()
        except Exception as exc:  # noqa: BLE001 - any failure is reported, never fatal
            if prev.get("ok", True) and not args.init:
                messages.append(f"⚠️ opportunity-watch: {name} check started failing: {exc}")
            state[name] = {**prev, "ok": False, "error": str(exc)[:300], "checked_at": now}
            continue
        if not args.init:
            messages += diff(name, prev.get("data"), cur)
            if prev.get("ok") is False:
                messages.append(f"✅ opportunity-watch: {name} check recovered")
        state[name] = {"ok": True, "data": cur, "checked_at": now}

    for m in messages:
        print(m)
    if args.dry_run:
        print(f"[dry-run] {len(messages)} message(s); state not written")
        return 0
    if messages and not args.init:
        send_telegram("QuantumFlex opportunity watch\n\n" + "\n\n".join(messages))
    STATE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f, indent=2)
    print(f"{'baseline recorded' if args.init else 'ok'}: {len(messages)} message(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
