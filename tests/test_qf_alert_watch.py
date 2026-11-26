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


# ---- Kafka Phase 3: consumer lag, broker auth failures, observation blind spots -------------

def test_lag_is_a_fault_only_when_large_and_not_shrinking():
    assert aw.lag_ok(0, None) is True
    assert aw.lag_ok(aw.LAG_MAX + 50, None) is True            # first sight of a backlog: wait one reading
    assert aw.lag_ok(aw.LAG_MAX + 50, aw.LAG_MAX + 80) is True  # draining (spool replay)
    assert aw.lag_ok(aw.LAG_MAX + 50, aw.LAG_MAX + 50) is False  # stuck
    assert aw.lag_ok(aw.LAG_MAX + 60, aw.LAG_MAX + 50) is False  # growing


def test_check_lag_reports_and_remembers_and_goes_unknown_on_broker_error():
    mem = {"lag": None, "seen_lag": 0, "seen_auth": 0}
    assert aw.check_lag(lambda: 200, mem, now=10) == {"kafka:lag": (True, "consumer lag 200 msgs")}
    assert mem == {"lag": 200, "seen_lag": 10, "seen_auth": 0}
    assert aw.check_lag(lambda: 200, mem, now=70)["kafka:lag"][0] is False

    def down():
        raise OSError("no route")
    assert aw.check_lag(down, mem, now=130) == {}   # unknown: a Wi-Fi blip is pipeline:fresh's job
    assert mem["seen_lag"] == 70


def test_observed_goes_bad_after_ten_minutes_blind():
    mem = {"lag": 0, "seen_lag": 1000, "seen_auth": 1000}
    assert aw.check_observed(mem, now=1000 + aw.BLIND_S)["kafka:observed"][0] is True
    ok, detail = aw.check_observed(dict(mem, seen_auth=0), now=1000 + aw.BLIND_S)["kafka:observed"]
    assert ok is False and "auth log" in detail and "lag" not in detail


LOG = """[2026-11-23 10:18:50,249] INFO [SocketServer listenerType=BROKER, nodeId=1] Failed authentication with /127.0.0.1 (invalid credentials)
[2026-11-26 01:00:00,001] INFO Principal = User:qf-telemetry-producer is Denied operation = READ on resource = Topic:LITERAL:qf-telemetry
__QF_OK__"""


def test_auth_lines_baseline_then_only_new_lines():
    lines, cur = aw.new_broker_auth_lines(None, read=lambda: LOG)
    assert lines == [] and cur == "2026-11-26 01:00:00,001"          # first run never replays history
    later = LOG.replace("__QF_OK__", "[2026-11-26 01:05:00,000] INFO [SocketServer] Failed authentication with /100.1.2.3\n__QF_OK__")
    lines, cur = aw.new_broker_auth_lines(cur, read=lambda: later)
    assert len(lines) == 1 and "100.1.2.3" in lines[0] and cur == "2026-11-26 01:05:00,000"
    assert aw.new_broker_auth_lines(cur, read=lambda: later)[0] == []


def test_auth_lines_empty_baseline_counts_everything_after():
    lines, cur = aw.new_broker_auth_lines(None, read=lambda: "__QF_OK__")
    assert lines == [] and cur == ""
    assert len(aw.new_broker_auth_lines(cur, read=lambda: LOG)[0]) == 2


def test_auth_read_failure_is_unknown_not_silence():
    assert aw.new_broker_auth_lines("x", read=lambda: "ssh: connect timed out") is None
