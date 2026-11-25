"""Lock in Kafka consumer commit and Athena auth behavior.

The 8abffc1 Athena /ingest lock plus enable_auto_commit=True meant a DB blip
permanently dropped pulses, and every Athena embed 401'd even when a key was set.
"""

import json
from types import SimpleNamespace

import api_node.kafka_consumer as kafka_consumer


class _FakeCursor:
    def __init__(self, fail=False):
        self.fail = fail
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    rowcount = 1

    def execute(self, sql, params=None):
        if self.fail:
            raise RuntimeError("telemetry db unavailable")
        self.executed.append((sql, params))


class _FakeConn:
    def __init__(self, fail=False):
        self.fail = fail
        self.cursor_obj = _FakeCursor(fail=fail)
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self.cursor_obj

    def commit(self):
        if self.fail:
            raise RuntimeError("telemetry db unavailable")
        self.committed = True


class _FakeHttpResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _sample_pulse():
    return json.dumps({
        "hostname": "qfx-yoga",
        "cpu_load_1m": 0.4,
        "ram_used_pct": 32.0,
        "timestamp": "2026-09-19T01:00:00Z",
        "status": "PULSE_OK",
        "temp_c": 41,
        "active_kem": "ML-KEM-768",
        "verdict": "ADMIT",
    })


def test_athena_headers_include_configured_key(monkeypatch):
    monkeypatch.setenv("ATHENA_API_KEY", "athena-secret")
    headers = kafka_consumer.athena_ingest_headers()
    assert headers["x-api-key"] == "athena-secret"
    assert headers["Content-Type"] == "application/json"


def test_athena_headers_fall_back_to_dashboard_key(monkeypatch):
    monkeypatch.delenv("ATHENA_API_KEY", raising=False)
    monkeypatch.setenv("DASHBOARD_API_KEY", "dash-secret")
    headers = kafka_consumer.athena_ingest_headers()
    assert headers["x-api-key"] == "dash-secret"


def test_push_to_athena_sends_api_key(monkeypatch):
    monkeypatch.setenv("ATHENA_API_KEY", "athena-secret")
    captured = {}

    def fake_urlopen(req, timeout=10):
        captured["headers"] = dict(req.header_items())
        return _FakeHttpResponse({"status": "ingested"})

    monkeypatch.setattr(kafka_consumer.urllib.request, "urlopen", fake_urlopen)
    result = kafka_consumer.push_to_athena({"text": "pulse", "source": "test"})
    assert result == {"status": "ingested"}
    header_map = {k.lower(): v for k, v in captured["headers"].items()}
    assert header_map.get("x-api-key") == "athena-secret"


def test_process_pulse_retries_when_amara_unavailable(monkeypatch):
    monkeypatch.setattr(kafka_consumer, "get_amara_connection", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    monkeypatch.setattr(kafka_consumer, "push_to_athena", lambda payload: {"status": "ingested"})
    assert kafka_consumer.process_pulse(_sample_pulse()) is False


def test_process_pulse_commits_after_amara_write_even_if_athena_fails(monkeypatch):
    conn = _FakeConn()
    monkeypatch.setattr(kafka_consumer, "get_amara_connection", lambda: conn)
    monkeypatch.setattr(kafka_consumer, "push_to_athena", lambda payload: None)
    assert kafka_consumer.process_pulse(_sample_pulse()) is True
    assert conn.committed is True


def test_process_pulse_drops_malformed_payload_so_it_cannot_stall_the_partition():
    assert kafka_consumer.process_pulse("not-json") is True
    assert kafka_consumer.process_pulse(None) is True


def test_consume_messages_commits_only_on_success(monkeypatch):
    """No offset is committed for a pulse that was not stored; it is retried first.
    (Before 2026-11-24 this test expected the failed pulse to be skipped.)"""
    monkeypatch.setattr(kafka_consumer, "_retry_sleep", lambda s: None)
    decisions = iter([False, True])
    commits, seeks = [], []
    monkeypatch.setattr(kafka_consumer, "process_pulse", lambda value: next(decisions))

    class FakeConsumer:
        def __init__(self):
            self.queue = [0]

        def __iter__(self):
            return self

        def __next__(self):
            if not self.queue:
                raise StopIteration
            off = self.queue.pop(0)
            return SimpleNamespace(value=_sample_pulse(), topic="qf-telemetry", partition=0, offset=off)

        def seek(self, tp, offset):
            seeks.append(offset)
            self.queue.insert(0, offset)

        def commit(self):
            commits.append(True)

    kafka_consumer.consume_messages(FakeConsumer())
    assert seeks == [0]
    assert commits == [True]


def test_process_pulse_drops_optout_and_nomap_pulses(monkeypatch):
    conn = _FakeConn()
    monkeypatch.setattr(kafka_consumer, "get_amara_connection", lambda: conn)
    athena_calls = []
    monkeypatch.setattr(kafka_consumer, "push_to_athena", lambda payload: athena_calls.append(payload))

    for tag in ["Home_optout", "Public_nomap", "Cafe_OpToUt_5G", "Work_NOMAP"]:
        pulse = json.dumps({
            "hostname": "qfx-node",
            "ssid": tag,
            "cpu_load_1m": 0.1,
            "ram_used_pct": 20.0,
            "timestamp": "2026-10-22T20:00:00Z"
        })
        # process_pulse should return True (safe to commit/drop) without touching AMARA or Athena
        assert kafka_consumer.process_pulse(pulse) is True
        assert conn.committed is False
        assert len(conn.cursor_obj.executed) == 0
        assert len(athena_calls) == 0


def _pulse_with_event_id(event_id="7b0c1f8e-2d1a-4c55-9b1e-0f6a2c3d4e5f"):
    data = json.loads(_sample_pulse())
    data["event_id"] = event_id
    return json.dumps(data)


def test_process_pulse_stores_event_id_with_conflict_guard(monkeypatch):
    """Phase 0: the forwarder's event_id reaches AMARA under ON CONFLICT DO NOTHING."""
    conn = _FakeConn()
    monkeypatch.setattr(kafka_consumer, "get_amara_connection", lambda: conn)
    monkeypatch.setattr(kafka_consumer, "push_to_athena", lambda payload: {"status": "ingested"})
    assert kafka_consumer.process_pulse(_pulse_with_event_id("evt-1")) is True
    sql, params = conn.cursor_obj.executed[0]
    assert "event_id" in sql
    # Bare form on purpose: a conflict target needs SELECT, and qf_writer is INSERT-only.
    assert "ON CONFLICT DO NOTHING" in sql
    assert "ON CONFLICT (" not in sql
    assert params[-1] == "evt-1"


def test_replayed_pulse_is_committed_without_second_athena_embed(monkeypatch):
    """A replayed offset (rowcount 0) is a no-op: commit, but never embed twice."""
    conn = _FakeConn()
    conn.cursor_obj.rowcount = 0
    embeds = []
    monkeypatch.setattr(kafka_consumer, "get_amara_connection", lambda: conn)
    monkeypatch.setattr(kafka_consumer, "push_to_athena", lambda payload: embeds.append(payload) or {"status": "ingested"})
    assert kafka_consumer.process_pulse(_pulse_with_event_id()) is True
    assert embeds == []


def test_pulse_without_event_id_still_ingests(monkeypatch):
    """Legacy/spooled pulses with no event_id store NULL and are embedded as before."""
    conn = _FakeConn()
    embeds = []
    monkeypatch.setattr(kafka_consumer, "get_amara_connection", lambda: conn)
    monkeypatch.setattr(kafka_consumer, "push_to_athena", lambda payload: embeds.append(payload) or {"status": "ingested"})
    assert kafka_consumer.process_pulse(_sample_pulse()) is True
    assert conn.cursor_obj.executed[0][1][-1] is None
    assert len(embeds) == 1


def test_consumer_starts_from_earliest_offset(monkeypatch):
    """A lost group offset must replay retained pulses (made safe by event_id), not skip them."""
    import sys
    import types
    captured = {}

    class _FakeKafkaConsumer:
        def __init__(self, *topics, **kwargs):
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "kafka", types.SimpleNamespace(KafkaConsumer=_FakeKafkaConsumer))
    monkeypatch.setattr(kafka_consumer, "consume_messages", lambda consumer: None)
    kafka_consumer.main()
    assert captured["auto_offset_reset"] == "earliest"
    assert captured["enable_auto_commit"] is False


def test_consumer_uses_sasl_ssl_when_credentials_configured(monkeypatch):
    import sys
    import types
    import certifi
    captured = {}

    class _FakeKafkaConsumer:
        def __init__(self, *topics, **kwargs):
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "kafka", types.SimpleNamespace(KafkaConsumer=_FakeKafkaConsumer))
    monkeypatch.setattr(kafka_consumer, "consume_messages", lambda consumer: None)
    monkeypatch.setenv("QF_KAFKA_SASL_USERNAME", "qf-telemetry-consumer")
    monkeypatch.setenv("QF_KAFKA_SASL_PASSWORD", "x" * 44)
    monkeypatch.setenv("QF_KAFKA_SSL_CAFILE", certifi.where())
    kafka_consumer.main()
    assert captured["security_protocol"] == "SASL_SSL"
    assert captured["sasl_plain_username"] == "qf-telemetry-consumer"
    assert captured["group_id"] == "qf-amara-athena-group"


# ---- Phase 2: signed pulses ---------------------------------------------------------------

import pytest as _pytest
from cryptography.hazmat.primitives import serialization as _ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as _Ed
from src.telemetry_signing import sign_pulse as _sign

_KID = "qfx-yoga-telemetry-v1"


@_pytest.fixture
def tkey(tmp_path, monkeypatch):
    key = _Ed.generate()
    pub = tmp_path / "t.pub.pem"
    pub.write_bytes(key.public_key().public_bytes(_ser.Encoding.PEM, _ser.PublicFormat.SubjectPublicKeyInfo))
    kafka_consumer.configure_signature_policy({"QF_TELEMETRY_PUBKEYS": f"{_KID}={pub}",
                                               "QF_TELEMETRY_REQUIRE_SIGNED": "1"})
    yield key
    kafka_consumer.configure_signature_policy({})


def _signed(key, event_id="ev-signed-1", kid=_KID):
    pulse = json.loads(_pulse_with_event_id(event_id))
    return json.dumps(_sign(pulse, key, kid))


def _wire(monkeypatch, conn):
    embeds = []
    monkeypatch.setattr(kafka_consumer, "get_amara_connection", lambda: conn)
    monkeypatch.setattr(kafka_consumer, "push_to_athena", lambda p: embeds.append(p) or {"status": "ingested"})
    return embeds


def test_valid_signed_pulse_is_stored_and_embedded(tkey, monkeypatch):
    conn = _FakeConn(); embeds = _wire(monkeypatch, conn)
    assert kafka_consumer.process_pulse(_signed(tkey, "ev-ok")) is True
    assert conn.cursor_obj.executed[0][1][-1] == "ev-ok"
    assert len(embeds) == 1


def test_tampered_signed_pulse_is_dropped_untouched(tkey, monkeypatch):
    conn = _FakeConn(); embeds = _wire(monkeypatch, conn)
    env = json.loads(_signed(tkey))
    env["signed"] = env["signed"].replace("32.0", "99.0")
    assert kafka_consumer.process_pulse(json.dumps(env)) is True   # commit offset: it never verifies
    assert conn.cursor_obj.executed == [] and embeds == []


def test_unknown_key_is_dropped(tkey, monkeypatch):
    conn = _FakeConn(); embeds = _wire(monkeypatch, conn)
    other = _Ed.generate()
    assert kafka_consumer.process_pulse(_signed(other, kid="attacker-key")) is True
    assert conn.cursor_obj.executed == [] and embeds == []


def test_unsigned_pulse_is_dropped_when_signatures_required(tkey, monkeypatch):
    conn = _FakeConn(); embeds = _wire(monkeypatch, conn)
    assert kafka_consumer.process_pulse(_pulse_with_event_id("ev-unsigned")) is True
    assert conn.cursor_obj.executed == [] and embeds == []


def test_unsigned_pulse_still_accepted_during_rollout(tmp_path, monkeypatch):
    key = _Ed.generate()
    pub = tmp_path / "t.pub.pem"
    pub.write_bytes(key.public_key().public_bytes(_ser.Encoding.PEM, _ser.PublicFormat.SubjectPublicKeyInfo))
    kafka_consumer.configure_signature_policy({"QF_TELEMETRY_PUBKEYS": f"{_KID}={pub}"})
    try:
        conn = _FakeConn(); embeds = _wire(monkeypatch, conn)
        assert kafka_consumer.process_pulse(_pulse_with_event_id("ev-legacy")) is True
        assert conn.cursor_obj.executed[0][1][-1] == "ev-legacy"
        # ...but a bad signature is never "legacy"
        env = json.loads(json.dumps(_sign(json.loads(_pulse_with_event_id("ev-x")), key, _KID)))
        env["sig"] = "00" * 64
        conn2 = _FakeConn(); _wire(monkeypatch, conn2)
        assert kafka_consumer.process_pulse(json.dumps(env)) is True
        assert conn2.cursor_obj.executed == []
    finally:
        kafka_consumer.configure_signature_policy({})


def test_require_signed_without_pinned_keys_refuses_to_start():
    with _pytest.raises(RuntimeError):
        kafka_consumer.configure_signature_policy({"QF_TELEMETRY_REQUIRE_SIGNED": "1"})


# ---- Phase 2 part 3: ledger bridge -----------------------------------------------------------

class _FakeBridge:
    def __init__(self, fail=False):
        self.submitted, self.fail = [], fail

    def submit(self, env):
        if self.fail:
            raise RuntimeError("bridge exploded")
        self.submitted.append(env)
        return "anchored"


def test_verified_new_pulse_goes_to_the_ledger(tkey, monkeypatch):
    conn = _FakeConn(); _wire(monkeypatch, conn)
    bridge = _FakeBridge(); monkeypatch.setattr(kafka_consumer, "_LEDGER_BRIDGE", bridge)
    assert kafka_consumer.process_pulse(_signed(tkey, "ev-ledger")) is True
    assert [e["event_id"] for e in bridge.submitted] == ["ev-ledger"]


def test_replayed_pulse_is_not_resubmitted_to_the_ledger(tkey, monkeypatch):
    conn = _FakeConn(); conn.cursor_obj.rowcount = 0; _wire(monkeypatch, conn)
    bridge = _FakeBridge(); monkeypatch.setattr(kafka_consumer, "_LEDGER_BRIDGE", bridge)
    assert kafka_consumer.process_pulse(_signed(tkey, "ev-dup")) is True
    assert bridge.submitted == []


def test_unsigned_legacy_pulse_never_reaches_the_ledger(tmp_path, monkeypatch):
    kafka_consumer.configure_signature_policy({})
    conn = _FakeConn(); _wire(monkeypatch, conn)
    bridge = _FakeBridge(); monkeypatch.setattr(kafka_consumer, "_LEDGER_BRIDGE", bridge)
    assert kafka_consumer.process_pulse(_pulse_with_event_id("ev-legacy-2")) is True
    assert bridge.submitted == []


def test_bridge_failure_never_blocks_telemetry(tkey, monkeypatch):
    conn = _FakeConn(); _wire(monkeypatch, conn)
    monkeypatch.setattr(kafka_consumer, "_LEDGER_BRIDGE", _FakeBridge(fail=True))
    assert kafka_consumer.process_pulse(_signed(tkey, "ev-bridge-down")) is True
    assert conn.committed is True


def test_bridge_is_off_unless_enabled():
    assert kafka_consumer.configure_ledger_bridge({}) is None


class _NoBrokers(Exception):
    pass


def test_connect_with_retry_survives_a_brief_broker_outage():
    calls = []

    def factory():
        calls.append(1)
        if len(calls) < 3:
            raise _NoBrokers("NoBrokersAvailable")
        return "consumer"

    slept = []
    got = kafka_consumer.connect_with_retry(factory, attempts=5, delay=2.0, retry_on=(_NoBrokers,), sleep=slept.append)
    assert got == "consumer"
    assert len(calls) == 3 and slept == [2.0, 4.0]  # backs off, doesn't spin


def test_connect_with_retry_gives_up_after_bounded_attempts():
    def factory():
        raise _NoBrokers("NoBrokersAvailable")

    slept = []
    try:
        kafka_consumer.connect_with_retry(factory, attempts=3, delay=1.0, retry_on=(_NoBrokers,), sleep=slept.append)
    except _NoBrokers:
        pass
    else:
        raise AssertionError("must re-raise once attempts are exhausted, so systemd can restart the unit")
    assert len(slept) == 2


def test_connect_with_retry_does_not_retry_unrelated_errors():
    def factory():
        raise ValueError("bad config")

    try:
        kafka_consumer.connect_with_retry(factory, attempts=5, delay=1.0, retry_on=(_NoBrokers,), sleep=lambda s: None)
    except ValueError:
        pass
    else:
        raise AssertionError("configuration errors must fail immediately")


def test_commit_failed_after_rebalance_does_not_crash(monkeypatch):
    """2026-11-24: three heartbeat-expiry rebalances made commit() raise
    CommitFailedError, which killed the process. The pulse was already stored
    (and is replay-safe), so the loop must log and keep consuming."""
    from kafka.errors import CommitFailedError
    monkeypatch.setattr(kafka_consumer, "process_pulse", lambda value: True)
    commits = []

    class FakeConsumer:
        def __iter__(self):
            return iter([SimpleNamespace(value=_sample_pulse()) for _ in range(3)])

        def commit(self):
            commits.append(True)
            if len(commits) == 1:
                raise CommitFailedError("group rebalanced")

    kafka_consumer.consume_messages(FakeConsumer())
    assert len(commits) == 3  # kept consuming after the failed commit


def test_consumer_uses_rebalance_tolerant_session_settings(monkeypatch):
    import sys, types
    captured = {}

    class FakeKafkaConsumer:
        def __init__(self, *topics, **kwargs):
            captured.update(kwargs)

    fake = types.ModuleType("kafka")
    fake.KafkaConsumer = FakeKafkaConsumer
    monkeypatch.setitem(sys.modules, "kafka", fake)
    monkeypatch.setattr(kafka_consumer, "configure_signature_policy", lambda: ({}, False))
    monkeypatch.setattr(kafka_consumer, "configure_ledger_bridge", lambda: None)
    monkeypatch.setattr(kafka_consumer, "consume_messages", lambda c: None)
    import src.kafka_security as ks
    monkeypatch.setattr(ks, "kafka_security_kwargs", lambda: {})
    kafka_consumer.main()
    assert captured["session_timeout_ms"] == 30000
    assert captured["heartbeat_interval_ms"] * 3 <= captured["session_timeout_ms"]
    assert captured["enable_auto_commit"] is False


def test_failed_pulse_is_retried_not_skipped(monkeypatch):
    """2026-11-24: process_pulse() returning False (AMARA down) used to move on to the
    next message; the next successful commit() then committed past the failed pulse and
    it was lost. The consumer must seek back to the failed offset and retry it before
    anything later can be committed."""
    monkeypatch.setattr(kafka_consumer, "_retry_sleep", lambda s: None)
    outcomes = {10: iter([False, False, True]), 11: iter([True])}
    processed, commits, seeks = [], [], []

    class Msg(SimpleNamespace):
        pass

    class FakeConsumer:
        def __init__(self):
            self.queue = [10, 11]

        def __iter__(self):
            return self

        def __next__(self):
            if not self.queue:
                raise StopIteration
            off = self.queue.pop(0)
            return Msg(value=off, topic="qf-telemetry", partition=0, offset=off)

        def seek(self, tp, offset):
            seeks.append(offset)
            self.queue = [offset] + [o for o in self.queue if o != offset]

        def commit(self):
            commits.append(processed[-1])

    def fake_process(value):
        ok = next(outcomes[value])
        if ok:
            processed.append(value)
        return ok

    monkeypatch.setattr(kafka_consumer, "process_pulse", fake_process)
    kafka_consumer.consume_messages(FakeConsumer())
    assert seeks == [10, 10]          # rewound to the failed pulse twice
    assert processed == [10, 11]      # failed pulse stored before the later one
    assert commits == [10, 11]        # nothing committed past an unstored pulse


def _producer_shaped_pulse(runtime_verified):
    """The schema the forwarder actually sends (checked against a live pulse on
    2026-11-24): vitals nested under "data", KEM as configured_kem/runtime_kem."""
    return json.dumps({
        "event": "telemetry", "event_id": "evt-kem-1", "schema_version": 2,
        "sequence_id": 1, "source": "qfx-yoga", "timestamp": "2026-11-24T18:00:00Z",
        "producer_session": "s1",
        "data": {
            "hostname": "qfx-yoga", "load_1m": 0.5, "ram_used_pct": 60.0, "temp_c": 55.0,
            "timestamp": "2026-11-24T18:00:00Z",
            "configured_kem": "ML-KEM-768", "runtime_kem": "ML-KEM-768",
            "runtime_kem_verified": runtime_verified,
        },
    })


def _captured_outputs(monkeypatch, pulse):
    conn = _FakeConn()
    sent = []
    monkeypatch.setattr(kafka_consumer, "get_amara_connection", lambda: conn)
    monkeypatch.setattr(kafka_consumer, "push_to_athena", lambda payload: sent.append(payload) or {"status": "ingested"})
    assert kafka_consumer.process_pulse(pulse) is True
    return " ".join(repr(x) for x in conn.cursor_obj.executed), sent[0]["text"]


def test_kem_is_read_from_the_real_producer_schema(monkeypatch):
    """2026-11-24: every AMARA note and Athena narrative said 'KEM NULL' because the
    consumer read 'active_kem', a field the forwarder no longer sends."""
    sql, narrative = _captured_outputs(monkeypatch, _producer_shaped_pulse(True))
    assert "ML-KEM-768" in narrative and "NULL" not in narrative
    assert "ML-KEM-768" in sql


def test_unverified_runtime_kem_is_labelled_honestly(monkeypatch):
    """runtime_kem_verified=False must not be reported as if it were verified."""
    sql, narrative = _captured_outputs(monkeypatch, _producer_shaped_pulse(False))
    assert "ML-KEM-768 (configured, runtime unverified)" in narrative


# ---- Athena ingest outbox: a busy model must not silently drop index entries -----------------

def test_failed_athena_ingest_is_queued_not_lost(monkeypatch, tmp_path):
    monkeypatch.setattr(kafka_consumer, "ATHENA_OUTBOX", tmp_path / "outbox.jsonl")
    monkeypatch.setattr(kafka_consumer, "push_to_athena", lambda p: None)
    kafka_consumer.deliver_to_athena({"text": "pulse 1", "source": "qf-telemetry-stream"})
    lines = (tmp_path / "outbox.jsonl").read_text().splitlines()
    assert [json.loads(l)["text"] for l in lines] == ["pulse 1"]
    assert oct((tmp_path / "outbox.jsonl").stat().st_mode & 0o777) == "0o600"


def test_success_drains_queue_oldest_first_and_stops_at_first_failure(monkeypatch, tmp_path):
    box = tmp_path / "outbox.jsonl"
    box.write_text("".join(json.dumps({"text": f"old {i}"}) + "\n" for i in range(3)))
    monkeypatch.setattr(kafka_consumer, "ATHENA_OUTBOX", box)
    sent = []
    def push(p):
        if p["text"] == "old 1":
            return None  # model busy again
        sent.append(p["text"]); return {"status": "ingested"}
    monkeypatch.setattr(kafka_consumer, "push_to_athena", push)
    assert kafka_consumer.deliver_to_athena({"text": "new"}) is True
    assert sent == ["new", "old 0"]
    assert [json.loads(l)["text"] for l in box.read_text().splitlines()] == ["old 1", "old 2"]


def test_outbox_is_capped(monkeypatch, tmp_path):
    monkeypatch.setattr(kafka_consumer, "ATHENA_OUTBOX", tmp_path / "outbox.jsonl")
    monkeypatch.setattr(kafka_consumer, "ATHENA_OUTBOX_MAX", 3)
    monkeypatch.setattr(kafka_consumer, "push_to_athena", lambda p: None)
    for i in range(5):
        kafka_consumer.deliver_to_athena({"text": f"p{i}"})
    assert [json.loads(l)["text"] for l in (tmp_path / "outbox.jsonl").read_text().splitlines()] == ["p2", "p3", "p4"]


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_athena_outbox(monkeypatch, tmp_path):
    """No test may touch the real ~/.local/state outbox."""
    monkeypatch.setattr(kafka_consumer, "ATHENA_OUTBOX", tmp_path / "athena_outbox.jsonl")


# ---- 010: signed envelopes stored atomically with the telemetry row --------------------------

def test_envelope_stored_in_same_transaction_before_the_row(tkey, monkeypatch):
    monkeypatch.setattr(kafka_consumer, "STORE_ENVELOPES", True)
    conn = _FakeConn(); _wire(monkeypatch, conn)
    assert kafka_consumer.process_pulse(_signed(tkey, "ev-env")) is True
    sqls = [s for s, _ in conn.cursor_obj.executed]
    assert "telemetry_envelopes" in sqls[0] and "telemetry_log" in sqls[1] and conn.committed
    eid, kid, signed, sig, sha = conn.cursor_obj.executed[0][1]
    assert eid == "ev-env" and kid == _KID and len(sig) == 128 and len(sha) == 64


def test_envelope_flag_off_writes_only_the_row(tkey, monkeypatch):
    monkeypatch.setattr(kafka_consumer, "STORE_ENVELOPES", False)
    conn = _FakeConn(); _wire(monkeypatch, conn)
    assert kafka_consumer.process_pulse(_signed(tkey, "ev-off")) is True
    assert all("telemetry_envelopes" not in s for s, _ in conn.cursor_obj.executed)


def test_envelope_failure_rolls_back_and_retries(tkey, monkeypatch):
    monkeypatch.setattr(kafka_consumer, "STORE_ENVELOPES", True)
    conn = _FakeConn(fail=True); _wire(monkeypatch, conn)
    assert kafka_consumer.process_pulse(_signed(tkey, "ev-fail")) is False  # offset not committed
    assert conn.committed is False


def test_conflicting_envelope_is_security_event_not_stored(tkey, monkeypatch, caplog):
    monkeypatch.setattr(kafka_consumer, "STORE_ENVELOPES", True)
    conn = _FakeConn(); embeds = _wire(monkeypatch, conn)
    conn.notices = ["WARNING:  [QF-ENVELOPE-CONFLICT] event_id ev-x offered different signed content\n"]
    with caplog.at_level("WARNING"):
        assert kafka_consumer.process_pulse(_signed(tkey, "ev-x")) is True  # never succeeds; don't loop
    assert "[SECURITY]" in caplog.text and "ev-x" in caplog.text
    assert all("telemetry_log" not in s for s, _ in conn.cursor_obj.executed)
    assert embeds == []


def test_unsigned_pulse_has_no_envelope_to_store(monkeypatch):
    monkeypatch.setattr(kafka_consumer, "STORE_ENVELOPES", True)
    conn = _FakeConn(); _wire(monkeypatch, conn)
    assert kafka_consumer.process_pulse(_pulse_with_event_id("ev-unsigned")) is True
    assert all("telemetry_envelopes" not in s for s, _ in conn.cursor_obj.executed)


def test_ledger_bridge_runs_before_the_athena_ingest(tkey, monkeypatch):
    order = []
    monkeypatch.setattr(kafka_consumer, "get_amara_connection", lambda: _FakeConn())
    monkeypatch.setattr(kafka_consumer, "_bridge", lambda env: order.append("ledger"))
    monkeypatch.setattr(kafka_consumer, "deliver_to_athena", lambda p: order.append("athena") or True)
    assert kafka_consumer.process_pulse(_signed(tkey, "ev-order")) is True
    assert order == ["ledger", "athena"]
