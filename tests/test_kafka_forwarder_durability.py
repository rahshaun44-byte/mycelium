"""Kafka hardening Phase 0, item 6: producer durability settings.

acks='all' with real retries and a single in-flight request, so a transient
broker hiccup is retried in order instead of spooled after one attempt.
"""

from scripts import qf_kafka_telemetry_forwarder as fwd


def test_producer_waits_for_full_ack_and_retries_in_order(monkeypatch):
    captured = {}

    class _FakeKafkaProducer:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(fwd, "KafkaProducer", _FakeKafkaProducer, raising=False)
    fwd._build_producer()
    assert captured["acks"] == "all"
    assert captured["retries"] >= 5
    assert captured["max_in_flight_requests_per_connection"] == 1


def test_producer_uses_sasl_ssl_when_credentials_configured(monkeypatch):
    import certifi
    captured = {}

    class _FakeKafkaProducer:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(fwd, "KafkaProducer", _FakeKafkaProducer, raising=False)
    monkeypatch.setenv("QF_KAFKA_SASL_USERNAME", "qf-telemetry-producer")
    monkeypatch.setenv("QF_KAFKA_SASL_PASSWORD", "x" * 44)
    monkeypatch.setenv("QF_KAFKA_SSL_CAFILE", certifi.where())
    fwd._build_producer()
    assert captured["security_protocol"] == "SASL_SSL"
    assert captured["sasl_mechanism"] == "SCRAM-SHA-512"
    assert captured["acks"] == "all"


# ---- Phase 2: signing and reconnect backoff --------------------------------------------

def test_seal_signs_when_a_key_is_configured(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from src.telemetry_signing import verify_envelope
    key = Ed25519PrivateKey.generate()
    p = tmp_path / "k.pem"
    p.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    signer = fwd._load_signer({"QF_TELEMETRY_SIGNING_KEY": str(p), "QF_TELEMETRY_KEY_ID": "kid"})
    payload = {"event_id": "e-1", "data": {"ram_used_pct": 1.0}}
    env = fwd._seal(payload, signer)
    assert env["event_id"] == "e-1"
    assert verify_envelope(env, {"kid": key.public_key()}).pulse == payload


def test_no_key_configured_means_unsigned_legacy():
    assert fwd._load_signer({}) is None
    assert fwd._seal({"event_id": "e"}, None) == {"event_id": "e"}


def test_configured_but_unreadable_key_fails_closed(tmp_path):
    import pytest
    with pytest.raises(SystemExit):
        fwd._load_signer({"QF_TELEMETRY_SIGNING_KEY": str(tmp_path / "absent.pem")})


def test_reconnect_backoff_is_time_based_and_capped():
    b = fwd.ReconnectBackoff(initial=15, cap=120)
    assert b.due(0)                      # first attempt immediately
    b.failed(0)
    assert not b.due(10) and b.due(15)   # 15 s
    b.failed(15)
    assert not b.due(40) and b.due(45)   # 30 s
    for t in (45, 105, 225, 345):
        b.failed(t)
    assert b.delay == 120                # capped
    b.succeeded()
    assert b.delay == 15


def test_ack_timeouts_leave_room_for_a_slow_link(monkeypatch):
    """2026-11-24: request_timeout_ms=1500 expired while g6pro was still acknowledging
    over Wi-Fi/Tailscale; the client retried an already-written record, duplicating
    ~0.7% of pulses (offsets 10970/10971). The request timeout must allow a slow ack,
    and each send's future.get() wait must outlast it so a late ack is not spooled
    and replayed later by a new producer (which idempotence could not dedupe either)."""
    captured = {}

    class _FakeKafkaProducer:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(fwd, "KafkaProducer", _FakeKafkaProducer, raising=False)
    fwd._build_producer()
    assert captured["request_timeout_ms"] >= 10000
    assert fwd.SEND_WAIT_S * 1000 > captured["request_timeout_ms"]
    assert fwd.SEND_WAIT_S < 15  # still inside one 15 s telemetry interval
