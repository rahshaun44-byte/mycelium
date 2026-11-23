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
