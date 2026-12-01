#!/usr/bin/env python3
"""Telegram coverage for what qf_telegram_alert_router does not watch.

The router (~/.local/libexec, owner-installed, not edited from the repo) watches 12 services,
the engine log, tamper alerts and tripwires. This watcher adds, once a minute:

  units     Kafka producer/consumer, tripwire, network sentinel, mesh monitor, the router itself,
            and athena-pocket (phone chat + training)
  jobs      failed runs of the backup, integrity-guard, sentinel-drive and athena-training-cycle units
  security  consumer [SECURITY] lines (bad signatures, envelope conflicts), Athena outbox overflow
  pipeline  no new telemetry row for 5 min; pulses stored but not anchored for 10 min
  kafka     consumer-group lag > LAG_MAX and not shrinking; every new broker SASL/TLS
            authentication failure or ACL denial on g6pro (read over SSH); either signal
            unobservable for 10 min (Kafka hardening Phase 3)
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
         "athena-pocket.service", "alchemy-webhook-receiver.service"]
JOBS = ["qf-mcp-layer-backup.service", "qf-integrity-guard.service", "sentinel-drive.service",
        "athena-training-cycle.service"]
JOURNAL_UNITS = ["qf-kafka-consumer.service"]
SECURITY_MARKS = ("[SECURITY]", "Athena outbox over")

# Kafka Phase 3. ~3 pulses/min, so 30 messages is ~10 min of backlog. The lag probe uses the
# consumer's own SCRAM identity (Read/Describe on the topic and its group; it never joins the
# group, so it cannot trigger a rebalance). The broker logs are read over the existing SSH key.
KAFKA_BROKER = "100.110.134.92:9094"
KAFKA_GROUP = "qf-amara-athena-group"
KAFKA_ENV = Path.home() / ".config/quantumflex/kafka-ca/kafka-consumer.env"
LAG_MAX, BLIND_S = 30, 600
BROKER_HOST, OK_MARK = "g6pro", "__QF_OK__"
AUTH_MARKS = ("Failed authentication", "is Denied")
BROKER_AUTH_CMD = (
    "podman logs --since 15m qfx-kafka 2>&1 | grep -F 'Failed authentication' | tail -n 200; "
    "podman exec qfx-kafka sh -c 'cd /opt/kafka/logs && "
    "cat $(ls -t kafka-authorizer.log.* 2>/dev/null | head -n 1) kafka-authorizer.log' "
    "| grep -F 'is Denied' | tail -n 200 && echo " + OK_MARK
)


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


def kafka_lag():
    """Committed-vs-end offset gap for the consumer group, summed over partitions."""
    from kafka import KafkaAdminClient, KafkaConsumer
    sys.path.insert(0, str(REPO))
    from src.kafka_security import kafka_security_kwargs

    env = dict(l.strip().split("=", 1) for l in KAFKA_ENV.read_text().splitlines()
               if "=" in l and not l.lstrip().startswith("#"))
    env["QF_KAFKA_REQUIRE_SASL"] = "1"
    kw = dict(bootstrap_servers=[KAFKA_BROKER], request_timeout_ms=10000, **kafka_security_kwargs(env))
    admin = consumer = None
    try:
        admin = KafkaAdminClient(**kw)
        committed = admin.list_group_offsets({KAFKA_GROUP: None})[KAFKA_GROUP]
        consumer = KafkaConsumer(**kw)
        end = consumer.end_offsets(list(committed))
        return sum(max(end[tp] - om.offset, 0) for tp, om in committed.items())
    finally:
        for c in (admin, consumer):
            if c is not None:
                c.close()


def lag_ok(lag, prev):
    """A backlog is a fault only when it is big and not draining since the last reading."""
    return lag <= LAG_MAX or prev is None or lag < prev


def check_lag(fetch, mem, now):
    try:
        lag = int(fetch())
    except Exception:  # noqa: BLE001 - unreachable broker is "unknown", see check_observed
        return {}
    ok = lag_ok(lag, mem["lag"])
    mem.update(lag=lag, seen_lag=now)
    return {"kafka:lag": (ok, f"consumer lag {lag} msgs")}


def check_observed(mem, now):
    blind = [name for name, key in (("lag", "seen_lag"), ("auth log", "seen_auth")) if now - mem[key] > BLIND_S]
    return {"kafka:observed": (not blind, f"cannot read broker {', '.join(blind)} for >{BLIND_S // 60} min"
                               if blind else "broker lag and auth log readable")}


def new_broker_auth_lines(cursor, read=None):
    """Return (new lines, new cursor), or None if the broker could not be read.

    Kafka stamps every line "[YYYY-MM-DD HH:MM:SS,mmm]", which sorts as text, so the cursor
    is the newest stamp already seen. cursor None = first run: set a baseline, alert on nothing.
    """
    read = read or (lambda: sh(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", BROKER_HOST,
                                BROKER_AUTH_CMD], timeout=45))
    text = read()
    if OK_MARK not in text:
        return None
    hits = sorted({l for l in text.splitlines() if l.startswith("[") and any(m in l for m in AUTH_MARKS)})
    newest = max((l[1:24] for l in hits), default=cursor or "")
    if cursor is None:
        return [], newest
    return [l for l in hits if l[1:24] > cursor], max(newest, cursor)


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
    started = int(time.time())
    mem = {"lag": None, "seen_lag": started, "seen_auth": started}
    send("QuantumFlex alert watch armed", [f"Watching {len(UNITS)} units, {len(JOBS)} jobs, consumer security "
         "lines, pipeline freshness/anchoring, Kafka lag and broker auth failures, hourly seal."], severity="INFO")
    while True:
        now = int(time.time())
        results = {**check_units(), **check_jobs(), **check_pipeline(), **check_lag(kafka_lag, mem, now)}
        auth = new_broker_auth_lines(state.get("_cursor:broker_auth", {}).get("stamp"))
        if auth is not None:
            mem["seen_auth"] = now
            state["_cursor:broker_auth"] = {"stamp": auth[1]}
        results.update(check_observed(mem, now))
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
        if auth and auth[0]:
            alerts.append(("CRITICAL", f"{len(auth[0])} Kafka broker auth failure(s)/ACL denial(s) on {BROKER_HOST}",
                           "\n".join(auth[0][-5:])))
        for sev, title, detail in alerts:
            send(title, [detail[:900]], severity=sev)
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state))
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    sys.exit(main())
