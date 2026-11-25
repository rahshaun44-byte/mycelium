#!/usr/bin/env python3
"""Telegram coverage for what qf_telegram_alert_router does not watch.

The router (~/.local/libexec, owner-installed, not edited from the repo) watches 12 services,
the engine log, tamper alerts and tripwires. This watcher adds, once a minute:

  units     Kafka producer/consumer, tripwire, network sentinel, mesh monitor, the router itself,
            and athena-pocket (phone chat + training)
  jobs      failed runs of the backup, integrity-guard, sentinel-drive and athena-training-cycle units
  security  consumer [SECURITY] lines (bad signatures, envelope conflicts), Athena outbox overflow
  pipeline  no new telemetry row for 5 min; pulses stored but not anchored for 10 min
  seal      QF-PRODUCTION-01 seal verification, hourly

Alerts fire on a change of state (and a reminder every 6 h while a problem persists), so a
stuck fault is not a message every minute. It sends through the router's own sender.
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ROUTER = Path.home() / ".local/libexec/quantumflex/qf_telegram_alert_router.py"
STATE = Path.home() / ".local/state/quantum-flex-mycelium/alert_watch_state.json"
INTERVAL_S, REMIND_S, SEAL_EVERY_S = 60, 6 * 3600, 3600

UNITS = ["qf-kafka-telemetry.service", "qf-kafka-consumer.service", "qf-tripwire.service",
         "qf-network-sentinel.service", "quantumflex-monitor.service", "qf-telegram-alert-router.service",
         "athena-pocket.service"]
JOBS = ["qf-mcp-layer-backup.service", "qf-integrity-guard.service", "sentinel-drive.service",
        "athena-training-cycle.service"]
JOURNAL_UNITS = ["qf-kafka-consumer.service"]
SECURITY_MARKS = ("[SECURITY]", "Athena outbox over")


def sh(args, timeout=60):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception as e:  # noqa: BLE001
        return f"__error__ {type(e).__name__}"


def psql(sql):
    return sh(["podman", "exec", "amara-matrix", "psql", "-U", "rocky", "-d", "telemetry", "-tAc", sql])


# ---- checks: each returns {key: (ok: bool, detail: str)} ------------------------------------

def check_units(state_of=lambda u: sh(["systemctl", "--user", "is-active", u])):
    return {f"unit:{u}": ((s := state_of(u)) == "active", s) for u in UNITS}


def check_jobs(result_of=lambda u: sh(["systemctl", "--user", "show", u, "-p", "Result", "--value"])):
    return {f"job:{u}": ((r := result_of(u)) in ("success", ""), r or "never run") for u in JOBS}


def check_pipeline(query=psql):
    out = {}
    age = query("select coalesce(extract(epoch from now()-max(timestamp))::int, 999999) from telemetry_log")
    out["pipeline:fresh"] = (age.isdigit() and int(age) <= 300, f"newest pulse {age}s old")
    # source='consumer': backfilled envelopes predate the ledger bridge (2026-11-23) and were never meant to be anchored
    stale = query("select count(*) from telemetry_envelopes e where e.source='consumer' and e.stored_at < now()-interval '10 minutes' "
                  "and e.stored_at > now()-interval '24 hours' "
                  "and not exists (select 1 from ledger_anchors a where a.event_id=e.event_id)")
    out["pipeline:anchored"] = (stale == "0", f"{stale} stored pulses unanchored >10 min")
    return out


def check_seal(run=lambda: sh([str(REPO / "venv/bin/python3"), str(REPO / "scripts/qf_production_01_ceremony.py"),
                                "--verify-seal"], timeout=300)):
    text = run()
    ok = "Cryptographic seal verified" in text
    return {"seal:QF-PRODUCTION-01": (ok, "verified" if ok else text[-200:] or "no output")}


def new_security_lines(since, read=None):
    read = read or (lambda s: sh(["journalctl", "--user", "--no-pager", "-o", "cat", "--since", s]
                                 + sum((["-u", u] for u in JOURNAL_UNITS), [])))
    return [l for l in read(since).splitlines() if any(m in l for m in SECURITY_MARKS)]


# ---- state machine ----------------------------------------------------------------------------

def decide(prev, results, now):
    """Return (alerts, new_state). Alert on ok->bad, bad->ok, and every REMIND_S while bad."""
    alerts, state = [], dict(prev)
    for key, (ok, detail) in results.items():
        p = prev.get(key)
        if p is None:
            state[key] = {"ok": ok, "since": now, "reminded": now}
            if not ok:
                alerts.append(("CRITICAL", f"{key} is failing", detail))
            continue
        if ok != p["ok"]:
            state[key] = {"ok": ok, "since": now, "reminded": now}
            alerts.append(("OK", f"{key} recovered", detail) if ok else ("CRITICAL", f"{key} failed", detail))
        elif not ok and now - p.get("reminded", now) >= REMIND_S:
            state[key] = dict(p, reminded=now)
            alerts.append(("WARN", f"{key} still failing", detail))
    return alerts, state


def load_sender():
    spec = importlib.util.spec_from_file_location("qf_router", ROUTER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.send_telegram_alert


def main():
    send = load_sender()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    last_seal = 0
    since = time.strftime("%Y-%m-%d %H:%M:%S")
    send("QuantumFlex alert watch armed", [f"Watching {len(UNITS)} units, {len(JOBS)} jobs, consumer security "
         "lines, pipeline freshness/anchoring, hourly seal."], severity="INFO")
    while True:
        now = int(time.time())
        results = {**check_units(), **check_jobs(), **check_pipeline()}
        if now - last_seal >= SEAL_EVERY_S:
            results.update(check_seal()); last_seal = now
        else:
            results.update({k: (v["ok"], "last hourly check") for k, v in state.items() if k.startswith("seal:")})
        alerts, state = decide(state, results, now)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        sec = new_security_lines(since)
        since = stamp
        if sec:
            alerts.append(("CRITICAL", f"{len(sec)} security event(s) in the telemetry consumer", "\n".join(sec[:5])))
        for sev, title, detail in alerts:
            send(title, [detail[:900]], severity=sev)
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state))
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    sys.exit(main())
