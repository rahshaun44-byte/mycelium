#!/usr/bin/env python3
"""Backfill telemetry_envelopes (migration 010) from the signed pulses still in Kafka.

Read-only towards Kafka (manual assignment, group_id=None, no commits). Every envelope is
re-verified against the pinned key before it is stored (design test 7). Only event_ids that
exist in telemetry_log and have no envelope yet are inserted, with source='kafka_backfill'.
Refuses to write unless the scan reached the end of the topic.

  scripts/qf_backfill_envelopes.py --db telemetry            # dry run: counts only
  scripts/qf_backfill_envelopes.py --db telemetry --apply
"""
import argparse
import csv
import io
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from scripts.qf_backfill_kem_annotations import BROKER, PUBKEY, TOPIC, psql  # noqa: E402


def signed_envelopes_from_kafka():
    env = os.path.expanduser("~/.config/quantumflex/kafka-ca/kafka-consumer.env")
    for line in open(env):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k, v.strip().strip('"'))
    os.environ["QF_KAFKA_REQUIRE_SASL"] = "1"
    from kafka import KafkaConsumer, TopicPartition
    from src.kafka_security import kafka_security_kwargs
    from src.telemetry_signing import TelemetrySignatureError, load_public_key, verify_envelope
    from api_node.kafka_consumer import envelope_digest

    pins = {"qfx-yoga-telemetry-v1": load_public_key(PUBKEY)}
    tp = TopicPartition(TOPIC, 0)
    c = KafkaConsumer(bootstrap_servers=[BROKER], group_id=None, enable_auto_commit=False,
                      consumer_timeout_ms=15000, **kafka_security_kwargs())
    c.assign([tp])
    end = c.end_offsets([tp])[tp]
    c.seek(tp, 0)
    found, bad, last = {}, 0, -1
    for m in c:
        last = m.offset
        try:
            d = json.loads(m.value)
        except (TypeError, ValueError):
            continue
        if isinstance(d, dict) and "signed" in d and "sig" in d:
            try:
                v = verify_envelope(d, pins)
            except TelemetrySignatureError:
                bad += 1
            else:
                found.setdefault(v.event_id, (d["key_id"], d["signed"], d["sig"], envelope_digest(d)))
        if m.offset >= end - 1:
            break
    c.close()
    if last < end - 1:
        raise SystemExit(f"incomplete Kafka scan: stopped at {last}, end {end - 1}; nothing written")
    return found, {"scanned_through_offset": last, "verified_envelopes": len(found), "bad_signature_skipped": bad}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    found, stats = signed_envelopes_from_kafka()
    stored = set(filter(None, psql(a.db, "select event_id from telemetry_log where event_id is not null").splitlines()))
    have = set(filter(None, psql(a.db, "select event_id from telemetry_envelopes").splitlines()))
    todo = [(eid, *found[eid]) for eid in sorted(found) if eid in stored and eid not in have]
    print(json.dumps({**stats, "in_telemetry_log": sum(e in stored for e in found),
                      "already_stored": len(have & set(found)), "to_insert": len(todo), "apply": a.apply}))
    if not a.apply or not todo:
        return
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(todo)
    script = ("BEGIN;\nCREATE TEMP TABLE env_in (event_id text, key_id text, signed text, sig text, envelope_sha256 text);\n"
              "\\copy env_in FROM STDIN WITH (FORMAT csv)\n" + buf.getvalue() + "\\.\n"
              "INSERT INTO telemetry_envelopes (event_id, key_id, signed, sig, envelope_sha256, source) "
              "SELECT event_id, key_id, signed, sig, envelope_sha256, 'kafka_backfill' FROM env_in ON CONFLICT DO NOTHING;\n"
              "COMMIT;\n")
    psql(a.db, None, stdin=script)
    n = psql(a.db, "select count(*) from telemetry_envelopes where source='kafka_backfill'").strip()
    print(f"kafka_backfill envelopes now stored: {n}")


if __name__ == "__main__":
    main()
