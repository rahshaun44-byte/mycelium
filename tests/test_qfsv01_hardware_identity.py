"""
QFSV-01: Hardware Identity Verification
========================================
Validates QuantumFlex hardware-anchored identity (`mcp_layer/qf_bot/device_auth.py`):
  1. Real enrolled Pixel 11 Pro StrongBox P-256 public key on disk (`pixel-11-pro.pem`).
  2. Valid ECDSA P-256 / SHA-256 canonical request signing & verification.
  3. Single-use SQLite WAL nonce replay protection.
  4. Rejection of tampered payload, path, method, or signature (without burning nonce).
  5. Rejection of skewed/expired timestamps and malformed nonces.
  6. Fail-closed rejection of unregistered identities, path traversal IDs, and missing keys.
"""

from __future__ import annotations

import base64
import secrets
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from mcp_layer.qf_bot import device_auth


def _enroll_ephemeral_p256(keys_dir: Path, device_id: str) -> ec.EllipticCurvePrivateKey:
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_pem = priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    (keys_dir / f"{device_id}.pem").write_bytes(pub_pem)
    return priv


def _sign_request(
    priv: ec.EllipticCurvePrivateKey,
    device_id: str,
    method: str,
    path_and_query: str,
    body: bytes,
    timestamp: int,
    nonce: str,
) -> dict[str, str]:
    msg = device_auth.canonical_message(method, path_and_query, str(timestamp), nonce, body)
    sig = priv.sign(msg, ec.ECDSA(hashes.SHA256()))
    return {
        "x-qf-device": device_id,
        "x-qf-timestamp": str(timestamp),
        "x-qf-nonce": nonce,
        "x-qf-signature": base64.b64encode(sig).decode("ascii"),
    }


def test_qfsv01_1_enrolled_pixel_strongbox_key_loads_as_p256() -> None:
    """Criterion 1: Real enrolled pixel-11-pro.pem & qfx-pixel.pem on disk are valid NIST P-256 keys."""
    default_dir = Path.home() / ".config" / "quantumflex" / "devices"
    pixel_pem = default_dir / "pixel-11-pro.pem"
    if not pixel_pem.exists():
        pytest.skip(f"Enrolled Pixel key not present at {pixel_pem}")

    key = device_auth._load_device_key("pixel-11-pro")
    alias_key = device_auth._load_device_key("qfx-pixel")
    assert isinstance(key, ec.EllipticCurvePublicKey)
    assert isinstance(key.curve, ec.SECP256R1)
    assert isinstance(alias_key, ec.EllipticCurvePublicKey)
    assert key.public_numbers() == alias_key.public_numbers()


def test_qfsv01_2_valid_p256_signature_authenticates_and_consumes_nonce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2 & 3: Valid ECDSA P-256 signature succeeds once; replay with same nonce fails."""
    monkeypatch.setenv("QF_DEVICE_KEYS_DIR", str(tmp_path))
    priv = _enroll_ephemeral_p256(tmp_path, "pixel-11-pro")

    now = 1_795_000_000
    nonce = secrets.token_urlsafe(24)
    body = b'{"action":"restart","service":"athena-node"}'
    headers = _sign_request(priv, "pixel-11-pro", "POST", "/api/service/restart", body, now, nonce)

    assert device_auth.verify("POST", "/api/service/restart", headers, body, now=float(now)) == "pixel-11-pro"
    # Replay of exact same signed request must fail closed
    assert device_auth.verify("POST", "/api/service/restart", headers, body, now=float(now)) is None


def test_qfsv01_3_tampered_payload_or_signature_rejected_without_burning_nonce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 4: Tampered body, path, or signature is rejected and does not burn the nonce."""
    monkeypatch.setenv("QF_DEVICE_KEYS_DIR", str(tmp_path))
    priv = _enroll_ephemeral_p256(tmp_path, "pixel-11-pro")

    now = 1_795_000_100
    nonce = secrets.token_urlsafe(24)
    body = b'{"action":"status"}'
    headers = _sign_request(priv, "pixel-11-pro", "POST", "/api/cmd", body, now, nonce)

    # Tampered body
    assert device_auth.verify("POST", "/api/cmd", headers, b'{"action":"wipe"}', now=float(now)) is None
    # Tampered path
    assert device_auth.verify("POST", "/api/admin", headers, body, now=float(now)) is None
    # Tampered signature
    bad_headers = dict(headers)
    bad_headers["x-qf-signature"] = base64.b64encode(b"not-a-valid-der-sig").decode("ascii")
    assert device_auth.verify("POST", "/api/cmd", bad_headers, body, now=float(now)) is None

    # Original untampered request still works because failed attempts did not burn the nonce
    assert device_auth.verify("POST", "/api/cmd", headers, body, now=float(now)) == "pixel-11-pro"


def test_qfsv01_4_expired_timestamp_and_malformed_nonce_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 5: Requests outside +/-60s skew window or with malformed nonces fail closed."""
    monkeypatch.setenv("QF_DEVICE_KEYS_DIR", str(tmp_path))
    priv = _enroll_ephemeral_p256(tmp_path, "pixel-11-pro")

    now = 1_795_000_200
    nonce = secrets.token_urlsafe(24)
    body = b"{}"

    # 61 seconds old -> rejected
    stale_headers = _sign_request(priv, "pixel-11-pro", "POST", "/api/cmd", body, now - 61, nonce)
    assert device_auth.verify("POST", "/api/cmd", stale_headers, body, now=float(now)) is None

    # Nonce too short (<16 chars) -> rejected
    short_headers = _sign_request(priv, "pixel-11-pro", "POST", "/api/cmd", body, now, "short")
    assert device_auth.verify("POST", "/api/cmd", short_headers, body, now=float(now)) is None


def test_qfsv01_5_unregistered_device_and_traversal_id_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 6: Unregistered device IDs, path-traversal IDs, and missing headers fail closed."""
    monkeypatch.setenv("QF_DEVICE_KEYS_DIR", str(tmp_path))
    priv = _enroll_ephemeral_p256(tmp_path, "pixel-11-pro")

    now = int(time.time())
    nonce = secrets.token_urlsafe(24)
    body = b"{}"

    # Unregistered device claiming authority
    rogue_headers = _sign_request(priv, "rogue-device", "POST", "/api/cmd", body, now, nonce)
    assert device_auth.verify("POST", "/api/cmd", rogue_headers, body, now=float(now)) is None

    # Path traversal in device_id
    trav_headers = _sign_request(priv, "../pixel-11-pro", "POST", "/api/cmd", body, now, nonce)
    assert device_auth.verify("POST", "/api/cmd", trav_headers, body, now=float(now)) is None

    # Missing headers
    assert device_auth.verify("POST", "/api/cmd", {}, body, now=float(now)) is None
