#!/usr/bin/env python3
"""Re-anchor stored pulses that never reached the engine (design G1/G4, migration 010).

A gap is a consumer-stored envelope (source='consumer'), older than --min-age minutes, with no
ledger_anchors row. Backfilled envelopes (source='kafka_backfill') are pulses sent before the ledger
bridge existed (first anchor 2026-11-23 15:03 UTC); they are history, not gaps, and are not anchored late. Each gap's envelope is re-verified against the pinned key, then re-submitted through the same
LedgerBridge the consumer uses (same engine and DB settings, read from the qf-kafka-consumer unit):

  anchored             fixed: the engine accepted it and the root was recorded
  duplicate            the engine already holds it; the root is unknown and NOT invented (G4)
  queued               engine unreachable; left in the bridge outbox
  rejected / bad_envelope   reported, never retried silently

  scripts/qf_anchor_repair.py              # dry run: list gaps
  scripts/qf_anchor_repair.py --apply      # re-submit
qf-alert-watch raises a Telegram alert when gaps older than 10 minutes exist.
"""
import argparse
import json
import os
import subprocess
import sys
from collections import Counter

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
PUBKEY = os.path.expanduser("~/.config/quantumflex/telemetry/qfx-yoga-telemetry-v1.pub.pem")


def find_gaps(min_age_min, psql=None):
    psql = psql or (lambda sql: subprocess.run(
        ["podman", "exec", "amara-matrix", "psql", "-U", "rocky", "-d", "telemetry", "-tAc", sql],
        capture_output=True, text=True, check=True).stdout)
    sql = ("select json_build_object('v',1,'key_id',key_id,'event_id',event_id,'signed',signed,'sig',sig) "
           "from telemetry_envelopes e where e.source = 'consumer' and e.stored_at < now() - interval '%d minutes' "
           "and not exists (select 1 from ledger_anchors a where a.event_id = e.event_id) order by e.stored_at" % int(min_age_min))
    return [json.loads(l) for l in psql(sql).splitlines() if l.strip()]


def repair(gaps, bridge, pins, verify=None):
    if verify is None:
        from src.telemetry_signing import verify_envelope as verify
    from src.telemetry_signing import TelemetrySignatureError
    results = {}
    for env in gaps:
        try:
            verify(env, pins)
        except TelemetrySignatureError:
            results[env["event_id"]] = "bad_envelope"
            continue
        results[env["event_id"]] = bridge.submit(env)
    return results


def consumer_env():
    out = subprocess.run(["systemctl", "--user", "show", "qf-kafka-consumer", "-p", "Environment", "--value"],
                         capture_output=True, text=True, check=True).stdout
    env = dict(os.environ)
    for item in out.split():
        if "=" in item:
            k, v = item.split("=", 1)
            env[k] = v
    return env


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--min-age", type=int, default=10, help="minutes a stored pulse may wait before it is a gap")
    a = ap.parse_args()
    gaps = find_gaps(a.min_age)
    print(json.dumps({"gaps": len(gaps), "event_ids": [g["event_id"] for g in gaps][:20], "apply": a.apply}))
    if not a.apply or not gaps:
        return 0
    env = consumer_env()
    os.environ.update({k: v for k, v in env.items() if k.startswith(("QF_", "AMARA_", "DB_", "PG"))})
    from api_node.kafka_consumer import configure_ledger_bridge
    from src.telemetry_signing import load_public_key
    bridge = configure_ledger_bridge(env)
    if bridge is None:
        print("ledger bridge disabled (QF_LEDGER_BRIDGE not set for the consumer); nothing submitted")
        return 2
    results = repair(gaps, bridge, {"qfx-yoga-telemetry-v1": load_public_key(PUBKEY)})
    print(json.dumps({"results": dict(Counter(results.values())), "per_event": results}, indent=2))
    return 0 if all(r in ("anchored", "queued") for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
