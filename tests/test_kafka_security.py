"""Kafka hardening Phase 1: client transport settings shared by the forwarder and the consumer."""

import ssl

import pytest

from src.kafka_security import KafkaSecurityError, kafka_security_kwargs


@pytest.fixture
def ca_file(tmp_path):
    # A real CA cert is not needed to build the context; any readable PEM path is checked
    # for existence before load, so use the system bundle when present.
    import certifi
    return certifi.where()


def _env(**kw):
    return {k: v for k, v in kw.items() if v is not None}


def test_sasl_ssl_when_credentials_present(ca_file):
    kw = kafka_security_kwargs(_env(
        QF_KAFKA_SASL_USERNAME="qf-telemetry-producer",
        QF_KAFKA_SASL_PASSWORD="x" * 44,
        QF_KAFKA_SSL_CAFILE=ca_file,
    ))
    assert kw["security_protocol"] == "SASL_SSL"
    assert kw["sasl_mechanism"] == "SCRAM-SHA-512"
    assert kw["sasl_plain_username"] == "qf-telemetry-producer"
    ctx = kw["ssl_context"]
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3
    assert ctx.check_hostname is True
    assert ctx.verify_mode == ssl.CERT_REQUIRED


@pytest.mark.parametrize("missing", ["QF_KAFKA_SASL_PASSWORD", "QF_KAFKA_SSL_CAFILE"])
def test_partial_credentials_fail_closed(ca_file, missing):
    env = _env(QF_KAFKA_SASL_USERNAME="qf-telemetry-producer",
               QF_KAFKA_SASL_PASSWORD="x" * 44, QF_KAFKA_SSL_CAFILE=ca_file)
    env.pop(missing)
    with pytest.raises(KafkaSecurityError):
        kafka_security_kwargs(env)


def test_unreadable_ca_fails_closed(tmp_path):
    with pytest.raises(KafkaSecurityError):
        kafka_security_kwargs(_env(QF_KAFKA_SASL_USERNAME="u", QF_KAFKA_SASL_PASSWORD="x" * 44,
                                   QF_KAFKA_SSL_CAFILE=str(tmp_path / "absent.pem")))


def test_require_sasl_without_credentials_fails_closed():
    with pytest.raises(KafkaSecurityError):
        kafka_security_kwargs(_env(QF_KAFKA_REQUIRE_SASL="1"))


def test_plaintext_only_when_nothing_is_configured():
    assert kafka_security_kwargs({}) == {}


def test_error_never_contains_the_password(ca_file, tmp_path):
    secret = "S3cr3t-should-never-appear-in-an-error-message-xx"
    with pytest.raises(KafkaSecurityError) as exc:
        kafka_security_kwargs(_env(QF_KAFKA_SASL_USERNAME="u", QF_KAFKA_SASL_PASSWORD=secret,
                                   QF_KAFKA_SSL_CAFILE=str(tmp_path / "absent.pem")))
    assert secret not in str(exc.value)
