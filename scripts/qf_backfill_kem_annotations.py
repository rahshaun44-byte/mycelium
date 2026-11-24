#!/usr/bin/env python3
"""Backfill telemetry_kem_annotations (migration 009) from the original pulses in Kafka.

Read-only towards Kafka (manual assignment, group_id=None, never commits). Every signed pulse
is re-verified against the pinned telemetry key before it is used as evidence. telemetry_log is
never modified; one annotation row is inserted per 'KEM: NULL' row, in a single transaction.

Usage:
  scripts/qf_backfill_kem_annotations.py --db telemetry            # dry run: counts only
  scripts/qf_backfill_kem_annotations.py --db telemetry --apply    # insert annotations
"""
import argparse
import collections
import csv
import io
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
TOPIC = "qf-telemetry"
BROKER = os.environ.get("KAFKA_BROKER", "100.110.134.92:9094")
PUBKEY = os.path.expanduser("~/.config/quantumflex/telemetry/qfx-yoga-telemetry-v1.pub.pem")


def psql(db, sql, stdin=None):
    proc = subprocess.run(
        ["podman", "exec", "-i", "amara-matrix", "psql", "-U", "rocky", "-d", db, "-v", "ON_ERROR_STOP=1", "-tA", "-c", sql]
        if stdin is None else
        ["podman", "exec", "-i", "amara-matrix", "psql", "-U", "rocky", "-d", db, "-v", "ON_ERROR_STOP=1", "-tA"],
        input=stdin, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise SystemExit(f"psql failed ({proc.returncode}): {proc.stderr.strip()[:500]}")
    return proc.stdout


def kafka_evidence():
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

    pins = {"qfx-yoga-telemetry-v1": load_public_key(PUBKEY)}
    tp = TopicPartition(TOPIC, 0)
    c = KafkaConsumer(bootstrap_servers=[BROKER], group_id=None, enable_auto_commit=False,
                      consumer_timeout_ms=15000, **kafka_security_kwargs())
    c.assign([tp])
    end = c.end_offsets([tp])[tp]
    c.seek(tp, 0)
    ev, stats = {}, collections.Counter()
    last = -1
    for m in c:
        last = m.offset
        try:
            d = json.loads(m.value)
        except (TypeError, ValueError):
            stats["unparseable"] += 1
            continue
        signed = isinstance(d, dict) and "signed" in d and "sig" in d
        if signed:
            try:
                pulse = verify_envelope(d, pins).pulse
            except TelemetrySignatureError:
                stats["bad_signature_ignored"] += 1
                continue
        else:
            pulse = d
        data = pulse.get("data") if isinstance(pulse.get("data"), dict) else pulse
        eid = str(pulse.get("event_id") or data.get("event_id") or "")
        configured, runtime, verified = data.get("configured_kem"), data.get("runtime_kem"), data.get("runtime_kem_verified")
        if eid and (configured or runtime):
            label = runtime if (runtime and verified is True) else f"{configured or runtime} (configured, runtime unverified)"
            ev.setdefault(eid, (label, verified is True, m.offset, signed))
        stats["signed_verified" if signed else "unsigned"] += 1
        if m.offset >= end - 1:
            break
    c.close()
    # A consumer_timeout_ms expiry ends the loop silently. An incomplete scan would mark real
    # pulses "not recoverable", so refuse to continue unless the whole topic was read.
    if last < end - 1:
        raise SystemExit(f"incomplete Kafka scan: stopped at offset {last}, topic end {end - 1}; nothing written")
    stats["scanned_through_offset"] = last
    return ev, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    run = "kem-backfill-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    evidence, kstats = kafka_evidence()
    rows = psql(a.db, "select id, coalesce(event_id,'') from telemetry_log where note like '%KEM: NULL%' "
                      "and id not in (select telemetry_log_id from telemetry_kem_annotations) order by id")
    out, counts = io.StringIO(), collections.Counter()
    w = csv.writer(out, lineterminator="\n")
    for line in filter(None, rows.splitlines()):
        rid, eid = line.split("|", 1)
        if not eid:
            basis, label, verified, off = "not_recoverable_no_event_id", None, None, None
        elif eid in evidence:
            label, verified, off, signed = evidence[eid]
            basis = "kafka_signed_envelope" if signed else "kafka_unsigned_pulse"
        else:
            basis, label, verified, off = "not_recoverable_no_kafka", None, None, None
        counts[basis] += 1
        w.writerow([rid, eid or None, label, verified, basis, off, run])
    print(json.dumps({"run": run, "kafka": dict(kstats), "annotations": dict(counts), "apply": a.apply}))
    if not a.apply or not counts:
        return
    copy = ("BEGIN;\n\\copy telemetry_kem_annotations (telemetry_log_id, event_id, kem_label, "
            "runtime_kem_verified, basis, kafka_offset, annotation_run) FROM STDIN WITH (FORMAT csv)\n"
            + out.getvalue() + "\\.\nCOMMIT;\n")
    psql(a.db, None, stdin=copy)
    n = psql(a.db, f"select count(*) from telemetry_kem_annotations where annotation_run='{run}'").strip()
    print(f"inserted {n} annotations in run {run}")


if __name__ == "__main__":
    main()
