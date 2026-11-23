"""Signed telemetry pulses (Kafka hardening Phase 2).

Transport auth (Phase 1, SASL_SSL) proves which client published; it does not prove what the
pulse says. Each pulse is therefore signed by a dedicated Yoga telemetry key and verified by
the consumer before it reaches AMARA or Athena.

The signed string is exactly what the C++ evidence engine verifies on its TELEMETRY| line
(src/core/ipc_server.cpp + LocalNode::append_evidence):

    signed = "<event_id>|<canonical JSON of the pulse>"
    engine line = "TELEMETRY|" + signed + "|" + <ed25519 signature hex>

so one signature is checked twice, independently: by the consumer now and by the engine when
the ledger bridge forwards the pulse. Ed25519 over the raw bytes (RFC 8032), as OpenSSL EVP does.

Kafka value (JSON):
    {"v": 1, "key_id": "...", "event_id": "...", "signed": "<signed>", "sig": "<hex>"}
The top-level event_id is a convenience for spool de-duplication only; the trusted event_id is
the one inside the verified `signed` string.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ENVELOPE_VERSION = 1


class TelemetrySignatureError(ValueError):
    """The pulse is unsigned, malformed, from an unknown key, or does not verify."""


@dataclass(frozen=True)
class VerifiedPulse:
    event_id: str
    pulse: dict[str, Any]
    signed: str
    sig: str
    key_id: str


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def load_private_key(path: str | Path) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise TelemetrySignatureError("telemetry key is not Ed25519")
    return key


def load_public_key(path: str | Path) -> Ed25519PublicKey:
    key = serialization.load_pem_public_key(Path(path).read_bytes())
    if not isinstance(key, Ed25519PublicKey):
        raise TelemetrySignatureError("telemetry public key is not Ed25519")
    return key


def sign_pulse(pulse: Mapping[str, Any], key: Ed25519PrivateKey, key_id: str) -> dict[str, Any]:
    event_id = str(pulse.get("event_id") or "")
    if not event_id or "|" in event_id:
        raise TelemetrySignatureError("pulse needs an event_id without '|'")
    signed = f"{event_id}|{canonical_json(pulse)}"
    return {
        "v": ENVELOPE_VERSION,
        "key_id": key_id,
        "event_id": event_id,
        "signed": signed,
        "sig": key.sign(signed.encode("utf-8")).hex(),
    }


def verify_envelope(envelope: Any, pinned: Mapping[str, Ed25519PublicKey]) -> VerifiedPulse:
    if not isinstance(envelope, Mapping) or envelope.get("v") != ENVELOPE_VERSION:
        raise TelemetrySignatureError("not a signed telemetry envelope")
    key_id, signed, sig = envelope.get("key_id"), envelope.get("signed"), envelope.get("sig")
    if not all(isinstance(x, str) and x for x in (key_id, signed, sig)):
        raise TelemetrySignatureError("envelope is missing key_id, signed or sig")
    pub = pinned.get(key_id)
    if pub is None:
        raise TelemetrySignatureError(f"unknown telemetry key_id {key_id!r}")
    try:
        pub.verify(bytes.fromhex(sig), signed.encode("utf-8"))
    except (InvalidSignature, ValueError) as exc:
        raise TelemetrySignatureError("signature does not verify") from exc

    if "|" not in signed:
        raise TelemetrySignatureError("signed body has no event_id prefix")
    event_id, body = signed.split("|", 1)
    try:
        pulse = json.loads(body)
    except json.JSONDecodeError as exc:
        raise TelemetrySignatureError("signed body is not JSON") from exc
    if not isinstance(pulse, dict) or str(pulse.get("event_id")) != event_id:
        raise TelemetrySignatureError("event_id prefix does not match the signed pulse")
    return VerifiedPulse(event_id=event_id, pulse=pulse, signed=signed, sig=sig, key_id=key_id)


def engine_line(envelope: Mapping[str, Any]) -> str:
    """The evidence engine's IPC line for an already verified envelope."""
    line = f"TELEMETRY|{envelope['signed']}|{envelope['sig']}"
    if "\n" in line or "\r" in line:
        raise TelemetrySignatureError("engine line must be a single line")
    return line
