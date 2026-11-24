"""Migration 009 backfill: basis classification, CSV format, and refusal on an incomplete scan."""
import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "qf_backfill_kem_annotations.py"
spec = importlib.util.spec_from_file_location("kem_backfill", SCRIPT)
bf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bf)


def _run(monkeypatch, evidence, db_rows, apply=True):
    calls = []

    def fake_psql(db, sql, stdin=None):
        calls.append(stdin if stdin is not None else sql)
        if sql and sql.startswith("select id"):
            return db_rows
        if sql and sql.startswith("select count(*)"):
            return "3\n"
        return ""

    monkeypatch.setattr(bf, "kafka_evidence", lambda: (evidence, {"scanned_through_offset": 99}))
    monkeypatch.setattr(bf, "psql", fake_psql)
    monkeypatch.setattr(sys, "argv", ["x", "--db", "scratch"] + (["--apply"] if apply else []))
    bf.main()
    return calls


def test_rows_are_classified_by_evidence(monkeypatch):
    evidence = {"e-signed": ("ML-KEM-768 (configured, runtime unverified)", False, 10, True),
                "e-unsigned": ("ML-KEM-768 (configured, runtime unverified)", False, 11, False)}
    calls = _run(monkeypatch, evidence, "1|e-signed\n2|e-unsigned\n3|\n4|e-gone\n")
    copy = next(c for c in calls if c and c.startswith("BEGIN;"))
    assert "\r" not in copy  # CRLF broke the first rehearsal (2026-11-24)
    lines = copy.split("FROM STDIN WITH (FORMAT csv)\n", 1)[1].split("\n")
    assert lines[0].startswith('1,e-signed,"ML-KEM-768 (configured, runtime unverified)",False,kafka_signed_envelope,10,')  # comma in label => quoted
    assert ",kafka_unsigned_pulse,11," in lines[1]
    assert lines[2].startswith("3,,,,not_recoverable_no_event_id,,")
    assert lines[3].startswith("4,e-gone,,,not_recoverable_no_kafka,,")
    assert copy.rstrip().endswith("\\.\nCOMMIT;")


def test_dry_run_writes_nothing(monkeypatch):
    calls = _run(monkeypatch, {}, "1|\n", apply=False)
    assert not any(c and c.startswith("BEGIN;") for c in calls)


def test_incomplete_kafka_scan_refuses_to_write(monkeypatch):
    class FakeConsumer:
        def __init__(self, **kw): pass
        def assign(self, tps): pass
        def end_offsets(self, tps): return {tps[0]: 100}
        def seek(self, tp, off): pass
        def __iter__(self): return iter([])  # consumer_timeout expired before reaching the end
        def close(self): pass

    import kafka
    monkeypatch.setattr(kafka, "KafkaConsumer", FakeConsumer)
    import src.kafka_security as ks
    monkeypatch.setattr(ks, "kafka_security_kwargs", lambda: {})
    import src.telemetry_signing as ts
    monkeypatch.setattr(ts, "load_public_key", lambda p: object())
    with pytest.raises(SystemExit, match="incomplete Kafka scan"):
        bf.kafka_evidence()
