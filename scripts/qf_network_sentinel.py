#!/usr/bin/env python3
"""Network sentinel for qfx-yoga: Telegram on outages (sent when the link returns) and on unknown access points.

Every INTERVAL seconds it probes: a default route exists, TCP to 1.1.1.1:443 and 9.9.9.9:443 (internet), and
Tailscale reports this node online. A probe failing for DOWN_AFTER consecutive ticks opens an outage; the outage is
written to disk immediately (so a restart mid-outage loses nothing) and reported, with duration and which checks
failed, as soon as Telegram is reachable again. Undelivered alerts are retried every tick.

It also learns the Wi-Fi BSSIDs this host associates with; associating to an SSID's never-seen BSSID raises a
"new access point" alert (evil-twin signal). First run learns silently.

Read-only: it changes no network settings. Telegram creds come from qf_opportunity_watch.send_telegram
(untether config, read at send time). State: ~/.local/state/qf-network-sentinel/state.json (0600).
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

INTERVAL = 10
DOWN_AFTER = 2
STATE = Path(os.environ.get("QF_NETSENTINEL_STATE", Path.home() / ".local/state/qf-network-sentinel/state.json"))


def _tcp(host: str, port: int, timeout: float = 2.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe() -> dict[str, bool]:
    route = subprocess.run(["ip", "-4", "route", "show", "default"], capture_output=True, text=True).stdout.strip() != ""
    internet = _tcp("1.1.1.1", 443) or _tcp("9.9.9.9", 443)
    try:
        st = json.loads(subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=5).stdout)
        tailscale = bool(st.get("Self", {}).get("Online"))
    except Exception:  # noqa: BLE001
        tailscale = False
    return {"route": route, "internet": internet, "tailscale": tailscale}


def current_ap() -> dict[str, str] | None:
    try:
        out = subprocess.run(["nmcli", "-t", "-f", "ACTIVE,SSID,BSSID", "dev", "wifi"],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:  # noqa: BLE001
        return None
    for line in out.splitlines():
        if line.startswith("yes:"):
            parts = line.split(":", 2)                      # BSSID colons are escaped as \:
            ssid, bssid = parts[1], parts[2].replace("\\:", ":").lower()
            return {"ssid": ssid, "bssid": bssid}
    return None


def _fmt(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


class Sentinel:
    def __init__(self, state_path: Path, sender: Callable[[str], None], down_after: int = DOWN_AFTER):
        self.path, self.send, self.down_after = Path(state_path), sender, down_after
        self.s = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.s.setdefault("known_bssids", {})
        self.s.setdefault("pending", [])
        self.s.setdefault("fail_streak", 0)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.s, f, indent=2)

    def tick(self, p: dict[str, bool], ap: dict[str, str] | None, now: float) -> None:
        healthy = all(p.values())
        if not healthy:
            if self.s["fail_streak"] == 0:
                self.s["first_fail_at"] = now
            self.s["fail_streak"] += 1
            failed = sorted(k for k, v in p.items() if not v)
            if self.s["fail_streak"] >= self.down_after and "outage" not in self.s:
                self.s["outage"] = {"start": self.s["first_fail_at"], "failed": failed}
                print(f"OUTAGE started {_fmt(self.s['first_fail_at'])}: {failed}", flush=True)
            elif "outage" in self.s:
                self.s["outage"]["failed"] = sorted(set(self.s["outage"]["failed"]) | set(failed))
        else:
            if "outage" in self.s:
                o = self.s.pop("outage")
                dur = int(now - o["start"])
                self.s["pending"].append(
                    f"🛜 QuantumFlex network outage (resolved)\n{_fmt(o['start'])} → {_fmt(now)} ({dur} s)\n"
                    f"Failed checks: {', '.join(o['failed'])}\nNow: route ✅ internet ✅ tailscale ✅"
                    + (f"\nAP: {ap['ssid']} {ap['bssid']}" if ap else ""))
                print(f"OUTAGE ended after {dur}s", flush=True)
            self.s["fail_streak"] = 0

        if ap and ap.get("bssid"):
            known = self.s["known_bssids"].setdefault(ap["ssid"], [])
            if not known:
                known.append(ap["bssid"])                    # first sight of this SSID: learn silently
            elif ap["bssid"] not in known:
                known.append(ap["bssid"])
                self.s["pending"].append(
                    f"⚠️ QuantumFlex: new access point for SSID '{ap['ssid']}': {ap['bssid']}\n"
                    f"Known: {', '.join(known[:-1])}. If you did not add a new router/extender, treat as a possible evil twin.")

        if healthy and self.s["pending"]:
            try:
                for m in list(self.s["pending"]):
                    self.send(m)
                    self.s["pending"].remove(m)
            except Exception as exc:  # noqa: BLE001 - retried next tick
                print(f"telegram send failed, will retry: {exc}", flush=True)
        self._save()


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import qf_opportunity_watch as watch  # Telegram sender (reads untether config at send time)
    s = Sentinel(STATE, sender=watch.send_telegram)
    print("qf-network-sentinel started", flush=True)
    while True:
        s.tick(probe(), current_ap(), now=time.time())
        time.sleep(INTERVAL)


if __name__ == "__main__":
    sys.exit(main())
