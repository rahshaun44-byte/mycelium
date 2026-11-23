"""Kafka client transport settings (Kafka hardening Phase 1).

One source for both the Yoga forwarder (scripts/qf_kafka_telemetry_forwarder.py) and the
consumer (api_node/kafka_consumer.py), so the two cannot drift.

- Credentials present  -> SASL_SSL + SCRAM-SHA-512, TLS 1.3 minimum, hostname/IP verified
  against the dedicated Kafka CA (not the system store, not the engine mTLS CA).
- Credentials partial  -> refuse (KafkaSecurityError). Never fall back to plaintext.
- QF_KAFKA_REQUIRE_SASL=1 without credentials -> refuse.
- Nothing configured   -> {} (legacy PLAINTEXT, only until the cutover removes 9092).

Environment (from the unit's EnvironmentFile, mode 0600):
  QF_KAFKA_SASL_USERNAME, QF_KAFKA_SASL_PASSWORD, QF_KAFKA_SSL_CAFILE, QF_KAFKA_REQUIRE_SASL
"""

from __future__ import annotations

import os
import ssl
from typing import Any, Mapping


class KafkaSecurityError(RuntimeError):
    """Kafka transport security is misconfigured; the client must not connect."""


def kafka_security_kwargs(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    env = os.environ if env is None else env
    user = env.get("QF_KAFKA_SASL_USERNAME", "").strip()
    password = env.get("QF_KAFKA_SASL_PASSWORD", "")
    cafile = env.get("QF_KAFKA_SSL_CAFILE", "").strip()
    required = env.get("QF_KAFKA_REQUIRE_SASL", "").strip() in {"1", "true", "yes"}

    if not (user or password or cafile):
        if required:
            raise KafkaSecurityError("QF_KAFKA_REQUIRE_SASL is set but no Kafka credentials are configured")
        return {}

    missing = [name for name, value in (
        ("QF_KAFKA_SASL_USERNAME", user),
        ("QF_KAFKA_SASL_PASSWORD", password),
        ("QF_KAFKA_SSL_CAFILE", cafile),
    ) if not value]
    if missing:
        raise KafkaSecurityError(f"incomplete Kafka credentials; missing {', '.join(missing)}")
    if not os.path.isfile(cafile) or not os.access(cafile, os.R_OK):
        raise KafkaSecurityError(f"Kafka CA file is not readable: {cafile}")

    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=cafile)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED

    return {
        "security_protocol": "SASL_SSL",
        "sasl_mechanism": "SCRAM-SHA-512",
        "sasl_plain_username": user,
        "sasl_plain_password": password,
        "ssl_context": ctx,
    }
