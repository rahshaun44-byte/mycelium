# tests/test_api_node_forwarded_ip_not_trusted.py
"""
Regression: api-node never takes the heartbeat transport address from forwarding headers.

api-node is reachable on the tailnet through `tailscale serve` as a raw TCP forward
(tailnet :8080 -> 127.0.0.1:8080). Every tailnet caller therefore arrives from loopback,
and a raw TCP forward adds no X-Forwarded-For of its own, so any such header was written by
the caller. Trusting X-Forwarded-For / X-Real-IP "from loopback" let a caller choose the
transport_ip used by the per-node IP allowlist, the hardware_verified decision for
qfx-yoga, and the transport_peer_ip recorded in node_registry.

The transport address must be the socket peer and nothing else.
"""

import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from api_node.main import app
from src.edge_verification import sign_heartbeat_v2

# Snapshot/restore of the node_registry rows these heartbeats overwrite.
from tests.test_edge_telemetry_heartbeat import preserve_live_node_registry  # noqa: F401

HEARTBEAT = "/api/v1/telemetry/heartbeat"
PIXEL_TAILNET_IP = "100.108.225.93"
UNLISTED_IP = "198.51.100.42"


@pytest.fixture
def pixel_key(tmp_path, monkeypatch):
    keys_dir = tmp_path / "devices"
    keys_dir.mkdir()
    monkeypatch.setenv("QF_DEVICE_KEYS_DIR", str(keys_dir))
    priv = ec.generate_private_key(ec.SECP256R1())
    (keys_dir / "qfx-pixel.pem").write_bytes(
        priv.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return priv


def _signed_pixel_heartbeat(priv, nonce):
    now = int(time.time())
    payload = {
        "node_id": "qfx-pixel",
        "timestamp": now,
        "nonce": nonce,
        "hardware_claim": "Titan-M3",
        "tailscale_ip": PIXEL_TAILNET_IP,
    }
    sig, _, _ = sign_heartbeat_v2("qfx-pixel", priv, payload, timestamp=now, nonce=nonce)
    payload["pqc_signature"] = sig
    return payload


@pytest.mark.parametrize(
    "header",
    ["x-forwarded-for", "x-real-ip"],
)
def test_loopback_peer_cannot_choose_transport_ip(pixel_key, header):
    """A caller arriving via the serve forward (socket peer 127.0.0.1) keeps transport_ip 127.0.0.1."""
    loopback = TestClient(app, client=("127.0.0.1", 50123))
    payload = _signed_pixel_heartbeat(pixel_key, f"fwd_loopback_{header}_{time.time_ns()}")

    res = loopback.post(HEARTBEAT, json=payload, headers={header: UNLISTED_IP})

    assert res.status_code == 202, res.text
    data = res.json()
    assert data["transport_ip"] == "127.0.0.1"
    assert data["node_status"] == "ACTIVE"


def test_unlisted_peer_cannot_borrow_an_allowlisted_ip(pixel_key):
    """A non-loopback peer claiming the Pixel's tailnet IP in a header is still judged by its socket."""
    outsider = TestClient(app, client=(UNLISTED_IP, 50124))
    payload = _signed_pixel_heartbeat(pixel_key, f"fwd_outsider_{time.time_ns()}")

    res = outsider.post(
        HEARTBEAT,
        json=payload,
        headers={"x-forwarded-for": PIXEL_TAILNET_IP, "x-real-ip": PIXEL_TAILNET_IP},
    )

    assert res.status_code == 202, res.text
    data = res.json()
    assert data["transport_ip"] == UNLISTED_IP
    assert data["node_status"] == "QUARANTINED"
    assert data["hardware_verified"] is False


def test_forwarding_headers_are_never_read_by_heartbeat():
    """Structural guard: the heartbeat handler does not consult the header-trusting helper."""
    import inspect
    import re

    import api_node.main as main

    src = inspect.getsource(main.ingest_edge_heartbeat)
    assert "extract_trusted_transport_ip" not in src
    assert not re.search(r"headers\b[^\n]*(forwarded|real-ip)", src, re.IGNORECASE)
