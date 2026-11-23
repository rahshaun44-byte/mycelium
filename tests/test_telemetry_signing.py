"""Kafka hardening Phase 2: signed telemetry pulses."""

import json
import subprocess

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from src.telemetry_signing import (
    TelemetrySignatureError,
    engine_line,
    sign_pulse,
    verify_envelope,
)

KEY_ID = "qfx-yoga-telemetry-v1"


@pytest.fixture
def key():
    return Ed25519PrivateKey.generate()


@pytest.fixture
def pins(key):
    return {KEY_ID: key.public_key()}


def _pulse(event_id="0f8e7a1c-1111-4222-8333-444455556666"):
    return {"schema_version": "1.0.0", "event_id": event_id, "sequence_id": 7,
            "source": "yoga7-master", "event": "NODE_TELEMETRY_PULSE",
            "timestamp": "2026-11-23T10:00:00+00:00",
            "data": {"hostname": "qfx-yoga", "ram_used_pct": 41.2, "note": "a|b"}}


def test_round_trip(key, pins):
    env = sign_pulse(_pulse(), key, KEY_ID)
    assert env["key_id"] == KEY_ID and env["event_id"] == _pulse()["event_id"]
    v = verify_envelope(env, pins)
    assert v.event_id == _pulse()["event_id"]
    assert v.pulse == _pulse()
    assert v.signed.startswith(v.event_id + "|")


def test_survives_kafka_json_round_trip(key, pins):
    env = json.loads(json.dumps(sign_pulse(_pulse(), key, KEY_ID)))
    assert verify_envelope(env, pins).pulse == _pulse()


@pytest.mark.parametrize("mutate", [
    lambda e: e.__setitem__("signed", e["signed"].replace("41.2", "99.9")),
    lambda e: e.__setitem__("sig", ("00" if e["sig"][:2] != "00" else "11") + e["sig"][2:]),
    lambda e: e.__setitem__("key_id", "someone-else"),
    lambda e: e.pop("sig"),
    lambda e: e.__setitem__("signed", "no-pipe-here"),
])
def test_tampering_is_refused(key, pins, mutate):
    env = sign_pulse(_pulse(), key, KEY_ID)
    mutate(env)
    with pytest.raises(TelemetrySignatureError):
        verify_envelope(env, pins)


def test_event_id_must_match_signed_prefix(key, pins):
    p = _pulse()
    env = sign_pulse(p, key, KEY_ID)
    # Re-sign a body whose prefix and inner event_id disagree.
    eid, body = env["signed"].split("|", 1)
    forged = "ffffffff-0000-4000-8000-000000000000|" + body
    env["signed"] = forged
    env["sig"] = key.sign(forged.encode()).hex()
    with pytest.raises(TelemetrySignatureError):
        verify_envelope(env, pins)


def test_unsigned_legacy_pulse_is_refused(pins):
    with pytest.raises(TelemetrySignatureError):
        verify_envelope(_pulse(), pins)


def test_engine_line_is_one_line_and_matches_ipc_parse(key):
    env = sign_pulse(_pulse(), key, KEY_ID)
    line = engine_line(env)
    assert "\n" not in line and "\r" not in line
    assert line.startswith("TELEMETRY|")
    block = line[len("TELEMETRY|"):]
    base, sig = block.rsplit("|", 1)          # ipc_server.cpp: rfind('|')
    assert base == env["signed"] and sig == env["sig"]
    assert base.split("|", 1)[0] == env["event_id"]   # ipc_server.cpp: find('|') -> t_id


def test_openssl_verifies_like_the_engine(key, tmp_path):
    """The engine verifies with OpenSSL EVP Ed25519 over the raw bytes; so must this."""
    env = sign_pulse(_pulse(), key, KEY_ID)
    pub = tmp_path / "pub.pem"
    pub.write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    msg = tmp_path / "msg"
    msg.write_bytes(env["signed"].encode())
    sig = tmp_path / "sig"
    sig.write_bytes(bytes.fromhex(env["sig"]))
    r = subprocess.run(["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", str(pub),
                        "-in", str(msg), "-sigfile", str(sig)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
