"""Alert watcher: alerts on state changes only, never every minute; detects the gaps it covers."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("aw", Path(__file__).resolve().parents[1] / "scripts/qf_alert_watch.py")
aw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aw)


def test_first_failure_alerts_then_stays_quiet_then_reminds_then_recovers():
    a, s = aw.decide({}, {"unit:x": (False, "failed")}, now=0)
    assert [x[0] for x in a] == ["CRITICAL"]
    a, s = aw.decide(s, {"unit:x": (False, "failed")}, now=60)
    assert a == []
    a, s = aw.decide(s, {"unit:x": (False, "failed")}, now=aw.REMIND_S + 1)
    assert [x[0] for x in a] == ["WARN"]
    a, s = aw.decide(s, {"unit:x": (True, "active")}, now=aw.REMIND_S + 61)
    assert [x[0] for x in a] == ["OK"]


def test_healthy_first_sight_is_silent():
    assert aw.decide({}, {"unit:x": (True, "active")}, now=0)[0] == []


def test_units_jobs_pipeline_and_seal_checks():
    assert aw.check_units(lambda u: "failed" if "consumer" in u else "active")["unit:qf-kafka-consumer.service"][0] is False
    assert aw.check_jobs(lambda u: "exit-code" if "backup" in u else "success")["job:qf-mcp-layer-backup.service"][0] is False
    p = aw.check_pipeline(lambda sql: "900" if "max(timestamp)" in sql else "3")
    assert p["pipeline:fresh"][0] is False and p["pipeline:anchored"][0] is False
    assert aw.check_seal(lambda: "Cryptographic seal verified: Ed25519")["seal:QF-PRODUCTION-01"][0] is True
    assert aw.check_seal(lambda: "MISMATCH")["seal:QF-PRODUCTION-01"][0] is False


def test_security_lines_are_picked_out():
    log = "INFO ok\nWARNING [SECURITY] Dropping telemetry with invalid signature\nERROR Athena outbox over 20000"
    assert len(aw.new_security_lines("x", read=lambda s: log)) == 2
