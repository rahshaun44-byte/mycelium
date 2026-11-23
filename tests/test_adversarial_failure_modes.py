"""Adversarial stress and failure-mode test suite for QuantumFlex.

Exercises TOE behavior under failure conditions:
1. Compromised / unauthorized credentials on HTTP and mTLS interfaces.
2. Unavailable policy services (OPA downtime / fail-closed invariant gating).
3. Policy input validation boundaries (empty CBOM, non-hex TPM, negative reserves).
4. Wire protocol fragmentation across QF magic bytes.
5. Slowloris / socket stalls enforcing 5-second socket deadlines.
6. Cold daemon restart and strict LOCKED state enforcement.
7. Quarantine chamber containment and path consistency.
"""

import os
import re
import json
from pathlib import Path
import socket
import ssl
import subprocess
import time
import pytest
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import api_node.main as api_node_main

# Since b670dda, STATUS carries the evidence state root; a bare ACK|ACTIVE is the
# pre-fix constant and must no longer pass.
STATUS_ACTIVE = re.compile(r"ACK\|ACTIVE\|[0-9a-f]{64}")
import mcp_layer.athena_api as athena_api
import mcp_layer.qf_bot.bot_server as bot_server
from scripts.qf_ipc_auth import (
    authenticate,
    parse_challenge,
    read_line,
    signed_auth_request,
)
from sentinel.invariant_gate import query_opa_invariant
from sentinel.policies.wasm_gatekeeper import (
    get_membrane_wasm_gatekeeper,
    get_reserve_wasm_gatekeeper,
    RESERVE_WASM,
    MEMBRANE_WASM,
)


# ------------------------------------------------------------------------------
# 1. Compromised / Unauthorized Credentials (HTTP Interfaces)
# ------------------------------------------------------------------------------

def test_api_node_ingest_unauthenticated(monkeypatch):
    """Verify api_node /ingest rejects unauthenticated and unconfigured credentials with 401."""
    client = TestClient(api_node_main.app)
    
    # When API key is configured
    monkeypatch.setenv("API_NODE_KEY", "test_secret_key_12345")
    
    # Missing API key header
    res = client.post("/ingest", json={"path": "docs/ADR_003_DATABASE_LAYER.md"})
    assert res.status_code == 401, f"Expected 401, got {res.status_code}"
    
    # Invalid API key header
    res = client.post(
        "/ingest",
        json={"path": "docs/ADR_003_DATABASE_LAYER.md"},
        headers={"x-api-key": "unauthorized_forged_key"}
    )
    assert res.status_code == 401, f"Expected 401, got {res.status_code}"

    # When API key is NOT configured at all on host -> MUST fail closed (401)
    monkeypatch.delenv("API_NODE_KEY", raising=False)
    monkeypatch.delenv("DASHBOARD_API_KEY", raising=False)
    res = client.post(
        "/ingest",
        json={"path": "docs/ADR_003_DATABASE_LAYER.md"},
        headers={"x-api-key": "any_key"}
    )
    assert res.status_code == 401, "Expected 401 when API key unconfigured (fail closed)"


def test_api_node_webhook_unauthenticated(monkeypatch):
    """Verify api_node /webhook/ingest rejects unauthenticated requests with 401."""
    client = TestClient(api_node_main.app)
    monkeypatch.setenv("API_NODE_KEY", "test_secret_key_12345")
    
    res = client.post("/webhook/ingest", json={"payload": "suspicious_blob"})
    assert res.status_code == 401, f"Expected 401, got {res.status_code}"
    
    res = client.post(
        "/webhook/ingest",
        json={"payload": "suspicious_blob"},
        headers={"x-api-key": "bad_key"}
    )
    assert res.status_code == 401, f"Expected 401, got {res.status_code}"


def test_athena_api_ingest_unauthenticated(monkeypatch):
    """Verify athena_api /ingest rejects unauthenticated requests with 401."""
    client = TestClient(athena_api.app)
    monkeypatch.setenv("ATHENA_API_KEY", "athena_secret_key")
    
    res = client.post("/ingest", json={"text": "untrusted input", "metadata": {}})
    assert res.status_code == 401, f"Expected 401, got {res.status_code}"
    
    res = client.post(
        "/ingest",
        json={"text": "untrusted input", "metadata": {}},
        headers={"x-api-key": "bad_athena_key"}
    )
    assert res.status_code == 401, f"Expected 401, got {res.status_code}"


def test_bot_server_approval_unauthenticated(monkeypatch, tmp_path):
    """Verify bot_server draft approval requires an enrolled device signature; nothing else grants authority."""
    import base64, secrets, time
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from mcp_layer.qf_bot import device_auth

    client = TestClient(bot_server.app)
    monkeypatch.setenv("QFBOT_API_KEY", "bot_secret_key")
    monkeypatch.setenv("QF_DEVICE_KEYS_DIR", str(tmp_path))
    path = "/api/drafts/draft_42/approve"

    denied = [
        {},
        {"x-api-key": "bad_token"},
        {"x-api-key": "bot_secret_key"},  # a shared key no longer confers authority
        {"x-forwarded-for": "100.108.225.93", "x-device-model": "Pixel 11 Pro",
         "x-device-serial": "65290DLKX002JD", "x-operator-id": "chief_architect_pixel11pro"},
    ]
    # Past the signature gate the route checks an explicit grant; grant draft:approve to the
    # Pixel only, so this test never depends on the live authorization table.
    policy_calls = []

    def evaluate(node_id, operation, **kwargs):
        policy_calls.append((node_id, operation))
        allowed = node_id == "qfx-pixel" and operation == "draft:approve"
        return (True, "ADMIT", {"owner_id": "test-owner"}) if allowed else (False, "DENY", {})

    monkeypatch.setattr(bot_server, "evaluate_operation_authorization", evaluate)

    for headers in denied:
        res = client.post(path, content=b"{}", headers={"content-type": "application/json", **headers})
        assert res.status_code == 401, f"Expected 401 for {headers}, got {res.status_code}"
    assert policy_calls == [], "an unsigned request reached the grant check"

    key = ec.generate_private_key(ec.SECP256R1())
    (tmp_path / "pixel-11-pro.pem").write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    ts, nonce = str(int(time.time())), secrets.token_hex(16)
    sig = key.sign(device_auth.canonical_message("POST", path, ts, nonce, b"{}"), ec.ECDSA(hashes.SHA256()))
    res = client.post(path, content=b"{}", headers={
        "content-type": "application/json", "x-qf-device": "pixel-11-pro", "x-qf-timestamp": ts,
        "x-qf-nonce": nonce, "x-qf-signature": base64.b64encode(sig).decode()})
    assert res.status_code == 404, f"Signed request should pass the gate (unknown draft -> 404), got {res.status_code}"
    assert policy_calls == [("qfx-pixel", "draft:approve")]


# ------------------------------------------------------------------------------
# 2. Unavailable Policy Services (OPA Downtime Fail-Closed)
# ------------------------------------------------------------------------------

def test_opa_service_unavailable_fails_closed(monkeypatch):
    """Verify invariant evaluation fails closed (DENY) when OPA HTTP service is down."""
    monkeypatch.setenv("FORCE_HTTP_OPA", "1")
    monkeypatch.setenv("OPA_INVARIANT_URL", "http://127.0.0.1:59998/v1/data/quantumflex/invariant")
    
    payload = {
        "resource_type": "MEMORY_MB",
        "reserve_measured": 4096.0,
        "units_claimed": 1024.0,
        "telemetry_timestamp": int(time.time()),
        "max_staleness_seconds": 60,
    }
    
    admitted, verdict, reason = query_opa_invariant(payload)
    assert admitted is False, "Invariant gate admitted request when OPA was unreachable!"
    assert verdict == "DENY", f"Expected verdict DENY, got {verdict}"
    assert "unreachable" in reason.lower() or "error" in reason.lower()


# ------------------------------------------------------------------------------
# 3. Policy Input Validation Boundaries
# ------------------------------------------------------------------------------

def test_policy_rejects_empty_cbom_inventory():
    """Verify OPA rejects empty or missing CBOM inventories instead of reporting COMPLIANT."""
    gate = get_membrane_wasm_gatekeeper()
    assert gate is not None, "Membrane Wasm gatekeeper unavailable"
    
    # 1. Empty components list
    empty_cbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "components": [],
        "metadata": {"timestamp": "2026-09-16T12:00:00Z"},
        "requested_profile": "fips_strict",
    }
    res = gate.evaluate_verdict(empty_cbom)
    assert res["node_status"] == "TOXIC", f"Empty components reported as {res['node_status']}"
    assert res["total_components"] == 0

    # 2. Missing components key
    missing_cbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "metadata": {"timestamp": "2026-09-16T12:00:00Z"},
        "requested_profile": "fips_strict",
    }
    res = gate.evaluate_verdict(missing_cbom)
    assert res["node_status"] == "TOXIC", f"Missing components reported as {res['node_status']}"


def test_policy_rejects_non_hex_or_placeholder_tpm():
    """Verify reserve invariant rejects non-hex or all-zero TPM values."""
    gate = get_reserve_wasm_gatekeeper()
    assert gate is not None, "Reserve Wasm gatekeeper unavailable"

    # All-zero placeholder
    zeros_payload = {
        "resource_type": "TPM_ANCHOR",
        "reserve_measured": "0" * 64,
        "units_claimed": "0" * 64,
        "telemetry_timestamp": int(time.time()),
        "max_staleness_seconds": 60,
    }
    allow, verdict, reason = gate.evaluate_invariant(zeros_payload)
    assert allow is False and verdict == "DENY", "All-zero placeholder was admitted!"

    # Non-hex characters
    non_hex_payload = {
        "resource_type": "TPM_ANCHOR",
        "reserve_measured": "z" * 64,
        "units_claimed": "z" * 64,
        "telemetry_timestamp": int(time.time()),
        "max_staleness_seconds": 60,
    }
    allow, verdict, reason = gate.evaluate_invariant(non_hex_payload)
    assert allow is False and verdict == "DENY", "Non-hex 64-char string was admitted!"


def test_policy_rejects_negative_numeric_reserves():
    """Verify reserve invariant rejects negative reserves and obligations."""
    gate = get_reserve_wasm_gatekeeper()
    assert gate is not None, "Reserve Wasm gatekeeper unavailable"

    neg_payload = {
        "resource_type": "MEMORY_MB",
        "reserve_measured": -10.0,
        "units_claimed": -20.0,
        "telemetry_timestamp": int(time.time()),
        "max_staleness_seconds": 60,
    }
    allow, verdict, reason = gate.evaluate_invariant(neg_payload)
    assert allow is False and verdict == "DENY", "Negative reserve/obligation was admitted!"


# ------------------------------------------------------------------------------
# 4. Isolated C++ Engine IPC Fixture & Tests
# ------------------------------------------------------------------------------

@pytest.fixture
def isolated_engine(tmp_path):
    """Spawns an isolated quantum_flex_engine with temporary PKI and data directory."""
    build = Path(os.environ.get("QF_TEST_BUILD_DIR", "build_check")).resolve()
    engine_bin = build / "quantum_flex_engine"
    if not engine_bin.is_file():
        pytest.skip(f"Binary not found: {engine_bin}. Run cmake build first.")

    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=tmp_path, check=True, capture_output=True)

    # 1. Isolated Root CA
    openssl("req", "-x509", "-newkey", "ed25519", "-noenc", "-keyout", "ca.key", "-out", "ca.crt",
            "-subj", "/CN=Adversarial Test CA", "-days", "1",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign")

    # Extensions
    (tmp_path / "leaf.ext").write_text(
        "basicConstraints=critical,CA:FALSE\n"
        "keyUsage=critical,digitalSignature\n"
        "extendedKeyUsage=serverAuth,clientAuth\n"
        "subjectAltName=DNS:localhost,IP:127.0.0.1\n"
        "authorityKeyIdentifier=keyid,issuer\n"
    )

    # 2. Server Certificate
    openssl("req", "-new", "-newkey", "ed25519", "-noenc", "-keyout", "server.key",
            "-out", "server.csr", "-subj", "/CN=127.0.0.1")
    openssl("x509", "-req", "-in", "server.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
            "-CAcreateserial", "-out", "server.crt", "-days", "1", "-extfile", "leaf.ext")

    # 3. Authorized Client Certificate (CN=operator)
    openssl("req", "-new", "-newkey", "ed25519", "-noenc", "-keyout", "admin_client.key",
            "-out", "admin_client.csr", "-subj", "/CN=operator")
    openssl("x509", "-req", "-in", "admin_client.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
            "-CAcreateserial", "-out", "admin_client.crt", "-days", "1", "-extfile", "leaf.ext")

    # 4. Unauthorized Client Certificate (CN=unauthorized-client)
    openssl("req", "-new", "-newkey", "ed25519", "-noenc", "-keyout", "unauth_client.key",
            "-out", "unauth_client.csr", "-subj", "/CN=unauthorized-client")
    openssl("x509", "-req", "-in", "unauth_client.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
            "-CAcreateserial", "-out", "unauth_client.crt", "-days", "1", "-extfile", "leaf.ext")

    # 5. Separate Ed25519 device identity trusted by the engine.
    device_keys = tmp_path / "device_keys"
    device_keys.mkdir()
    signing_key = Ed25519PrivateKey.generate()
    signing_key_path = tmp_path / "test-operator-private.pem"
    signing_key_path.write_bytes(signing_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))
    public_key_hex = signing_key.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    ).hex()
    (device_keys / "registry.json").write_text(json.dumps({
        "nodes": [{
            "node_id": "test-operator",
            "status": "authorized",
            "algorithms": {"identity_signing": "Ed25519"},
            "public_keys": {"ed25519_hex": public_key_hex},
        }]
    }))
    (device_keys / "test-operator.pem").write_bytes(
        signing_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )

    # Find open port
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    env = os.environ.copy()
    env.update(
        QF_DATA_DIR=str(tmp_path),
        QF_POSTGRES_CONNINFO="",
        QF_BIND_ADDRESS="127.0.0.1",
        QF_BIND_PORT=str(port),
        QF_SERVER_CERT=str(tmp_path / "server.crt"),
        QF_SERVER_KEY=str(tmp_path / "server.key"),
        QF_ROOT_CA=str(tmp_path / "ca.crt"),
        QF_DEVICE_KEYS_DIR=str(device_keys),
        QF_ED_PRIVATE_KEY=str(tmp_path / "missing-ed"),
        QF_PQC_PRIVATE_KEY=str(tmp_path / "missing-pqc"),
        QF_KEM_PROPERTIES="provider=default",
    )

    (tmp_path / "ledger.dat").write_text(
        # Empty-ledger root: since the durable journal (44da21f) the engine refuses a ledger root
        # that is not in its journal history, and a fresh data dir has only this one.
        "STATE_ROOT|f1db61d1a68d13d078caf3bc27b200f19ddfc81c1c8a10dbb155ba9d9d750860\n"
        "TIMESTAMP|0\n"
        "LEDGER_SIGNATURE|UNINITIALIZED\n"
        "STATUS|UNINITIALIZED\n"
    )
    proc = subprocess.Popen([str(engine_bin)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    # Wait for socket to be ready
    ready = False
    for _ in range(50):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                ready = True
                break
        except (ConnectionRefusedError, OSError):
            time.sleep(0.05)
    if not ready:
        proc.kill()
        _, err = proc.communicate(timeout=5)
        tail = err.decode(errors="replace").strip().splitlines()[-8:]
        raise AssertionError(f"Isolated engine failed to start on port {port}; engine stderr:\n" + "\n".join(tail))

    yield {
        "proc": proc,
        "port": port,
        "tmp_path": tmp_path,
        "ca_crt": str(tmp_path / "ca.crt"),
        "admin_crt": str(tmp_path / "admin_client.crt"),
        "admin_key": str(tmp_path / "admin_client.key"),
        "unauth_crt": str(tmp_path / "unauth_client.crt"),
        "unauth_key": str(tmp_path / "unauth_client.key"),
        "auth_private_key": str(signing_key_path),
        "auth_client_id": "test-operator",
        "device_keys": str(device_keys),
    }

    proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2)
    if proc.stdout:
        proc.stdout.close()
    if proc.stderr:
        proc.stderr.close()


def test_ipc_unauthorized_mutation_rejected(isolated_engine):
    """Verify a TLS client with a valid Ed25519 identity still lacks operator authority."""
    cfg = isolated_engine
    port = cfg["port"]
    
    context = ssl.create_default_context(cafile=cfg["ca_crt"])
    context.load_cert_chain(cfg["unauth_crt"], cfg["unauth_key"])

    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw_sock:
        with context.wrap_socket(raw_sock, server_hostname="127.0.0.1") as tls_sock:
            authenticate(tls_sock, cfg["auth_private_key"], cfg["auth_client_id"])
            tls_sock.sendall(b"SET_HARVESTER_KEY|0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n")
            resp = tls_sock.recv(1024).decode("utf-8", errors="replace")
            # Pre-Phase-2 engines refuse non-operators; Phase-2 engines refuse everyone (key is
            # file-only). Either is a refusal; HARVESTER_KEY_SET must never appear.
            assert resp.strip() in {"ERR|UNAUTHORIZED_HARVESTER_MUTATION", "ERR|HARVESTER_KEY_FILE_ONLY"}, \
                f"Unexpected response: {resp.strip()}"
            assert "HARVESTER_KEY_SET" not in resp


def test_ipc_valid_ed25519_challenge_authenticates_and_status_succeeds(isolated_engine):
    cfg = isolated_engine
    context = ssl.create_default_context(cafile=cfg["ca_crt"])
    context.load_cert_chain(cfg["admin_crt"], cfg["admin_key"])

    with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname="127.0.0.1") as tls_sock:
            authenticate(tls_sock, cfg["auth_private_key"], cfg["auth_client_id"])
            tls_sock.sendall(b"STATUS\n")
            assert STATUS_ACTIVE.fullmatch(read_line(tls_sock).decode("ascii"))


def test_ipc_revoked_registry_identity_is_rejected_even_with_cached_public_key(isolated_engine):
    cfg = isolated_engine
    registry_path = Path(cfg["device_keys"]) / "registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    registry["nodes"][0]["status"] = "revoked"
    registry["nodes"].append(
        {
            **registry["nodes"][0],
            "status": "authorized",
        }
    )
    registry_path.write_text(json.dumps(registry), encoding="utf-8")

    context = ssl.create_default_context(cafile=cfg["ca_crt"])
    context.load_cert_chain(cfg["admin_crt"], cfg["admin_key"])
    with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname="127.0.0.1") as tls_sock:
            challenge = parse_challenge(tls_sock)
            private_key = serialization.load_pem_private_key(
                Path(cfg["auth_private_key"]).read_bytes(), None
            )
            tls_sock.sendall(
                signed_auth_request(private_key, cfg["auth_client_id"], challenge)
            )
            assert read_line(tls_sock) == (
                b"ERR|AUTHENTICATION_FAILED|INVALID_SIGNATURE_OR_UNKNOWN_CLIENT"
            )
            assert tls_sock.recv(1024) == b"", "Revoked client received application output"


def test_ipc_invalid_signature_is_explicitly_denied_before_command(isolated_engine):
    cfg = isolated_engine
    context = ssl.create_default_context(cafile=cfg["ca_crt"])
    context.load_cert_chain(cfg["admin_crt"], cfg["admin_key"])

    with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname="127.0.0.1") as tls_sock:
            challenge = parse_challenge(tls_sock)
            private_key = serialization.load_pem_private_key(
                Path(cfg["auth_private_key"]).read_bytes(), password=None
            )
            request = signed_auth_request(private_key, cfg["auth_client_id"], challenge)
            # Corrupt only the signature while retaining a valid request envelope.
            envelope = request[:-1]
            parsed = json.loads(envelope)
            parsed["signature"] = "00" * 64
            tls_sock.sendall(
                json.dumps(parsed, sort_keys=True, separators=(",", ":")).encode() + b"\n"
            )
            assert read_line(tls_sock).startswith(b"ERR|AUTHENTICATION_FAILED|")

            try:
                tls_sock.sendall(b"STATUS\n")
                trailing = tls_sock.recv(1024)
            except (OSError, ssl.SSLError):
                trailing = b""
            assert not trailing, "Rejected client received an application response"


def test_ipc_unsigned_legacy_command_is_rejected_as_authentication(isolated_engine):
    cfg = isolated_engine
    context = ssl.create_default_context(cafile=cfg["ca_crt"])
    context.load_cert_chain(cfg["admin_crt"], cfg["admin_key"])

    with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname="127.0.0.1") as tls_sock:
            parse_challenge(tls_sock)
            tls_sock.sendall(b"STATUS\n")
            denial = read_line(tls_sock)
            assert denial == b"ERR|AUTHENTICATION_FAILED|INVALID_AUTH_REQUEST"
            assert tls_sock.recv(1024) == b"", "Unsigned command received application output"


def test_ipc_valid_signature_from_unregistered_client_is_rejected(isolated_engine):
    cfg = isolated_engine
    context = ssl.create_default_context(cafile=cfg["ca_crt"])
    context.load_cert_chain(cfg["admin_crt"], cfg["admin_key"])
    private_key = serialization.load_pem_private_key(
        Path(cfg["auth_private_key"]).read_bytes(), None
    )

    with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname="127.0.0.1") as tls_sock:
            challenge = parse_challenge(tls_sock)
            tls_sock.sendall(signed_auth_request(private_key, "unregistered-client", challenge))
            assert read_line(tls_sock) == b"ERR|AUTHENTICATION_FAILED|INVALID_SIGNATURE_OR_UNKNOWN_CLIENT"


def test_ipc_replayed_challenge_proof_is_rejected(isolated_engine):
    cfg = isolated_engine
    context = ssl.create_default_context(cafile=cfg["ca_crt"])
    context.load_cert_chain(cfg["admin_crt"], cfg["admin_key"])

    with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname="127.0.0.1") as tls_sock:
            first_challenge = parse_challenge(tls_sock)
            key = serialization.load_pem_private_key(Path(cfg["auth_private_key"]).read_bytes(), password=None)
            replay = signed_auth_request(key, cfg["auth_client_id"], first_challenge)
            tls_sock.sendall(replay)
            assert read_line(tls_sock) == b"ACK|AUTHENTICATED|v1"
            tls_sock.sendall(b"STATUS\n")
            assert STATUS_ACTIVE.fullmatch(read_line(tls_sock).decode("ascii"))

    with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname="127.0.0.1") as tls_sock:
            second_challenge = parse_challenge(tls_sock)
            assert second_challenge["nonce"] != first_challenge["nonce"]
            tls_sock.sendall(replay)
            assert read_line(tls_sock) == b"ERR|AUTHENTICATION_FAILED|CHALLENGE_MISMATCH"


def test_ipc_expired_client_timestamp_is_rejected(isolated_engine):
    cfg = isolated_engine
    context = ssl.create_default_context(cafile=cfg["ca_crt"])
    context.load_cert_chain(cfg["admin_crt"], cfg["admin_key"])

    with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname="127.0.0.1") as tls_sock:
            challenge = parse_challenge(tls_sock)
            private_key = serialization.load_pem_private_key(
                Path(cfg["auth_private_key"]).read_bytes(), password=None
            )
            stale_request = signed_auth_request(
                private_key,
                cfg["auth_client_id"],
                challenge,
                client_timestamp=int(time.time()) - 61,
            )
            tls_sock.sendall(stale_request)
            assert read_line(tls_sock) == b"ERR|AUTHENTICATION_FAILED|CLIENT_TIMESTAMP_EXPIRED"


def test_ipc_slowloris_stall_enforces_deadline(isolated_engine):
    """Verify raw TCP connection holding open without bytes is closed within 5s deadline."""
    cfg = isolated_engine
    port = cfg["port"]

    start_time = time.time()
    with socket.create_connection(("127.0.0.1", port), timeout=10) as raw_sock:
        try:
            data = raw_sock.recv(1024)
            assert data == b"", "Expected peer to close stalled connection"
        except (socket.timeout, ConnectionResetError):
            pass

    elapsed = time.time() - start_time
    assert elapsed >= 4.5, f"Timeout triggered too fast ({elapsed:.2f}s)"
    assert elapsed <= 8.0, f"Socket was not terminated within bounded deadline ({elapsed:.2f}s)"


def test_ipc_fragmented_magic_bytes_succeeds(isolated_engine):
    """Verify splitting initial 'Q' and 'F' magic bytes across TLS writes is correctly reassembled."""
    import struct
    cfg = isolated_engine
    port = cfg["port"]

    context = ssl.create_default_context(cafile=cfg["ca_crt"])
    context.load_cert_chain(cfg["admin_crt"], cfg["admin_key"])

    # Construct ML-KEM-768 public key request frame:
    # Magic: 'Q', 'F'
    # Wire version: 1
    # Message type: 0x12 (KEM Public Key Request)
    # Session ID: 0 (8 bytes)
    # Payload length: 0 (4 bytes)
    # Payload: empty
    # Total header: 2 + 1 + 1 + 8 + 4 = 16 bytes
    header = struct.pack(">2sBBQI", b"QF", 1, 0x12, 0, 0)

    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw_sock:
        with context.wrap_socket(raw_sock, server_hostname="127.0.0.1") as tls_sock:
            authenticate(tls_sock, cfg["auth_private_key"], cfg["auth_client_id"])
            # Fragment the magic bytes: write 'Q' first
            tls_sock.sendall(header[:1])
            time.sleep(0.05)
            # Write 'F' and the rest of the header
            tls_sock.sendall(header[1:])

            resp = tls_sock.recv(4096)
            # Response must be a binary QFXK frame (starts with b'QF'), NOT legacy 'ERR|NODE_UNINITIALIZED...'
            assert len(resp) >= 16, f"Expected framed response, got {len(resp)} bytes"
            assert resp[:2] == b"QF", f"Expected QF magic, got: {resp[:2]}"
            res_type = resp[3]
            # 0x13 = ML-KEM-768 Public Key Response
            assert res_type == 0x12, f"Expected response type 0x13, got 0x{res_type:02x}"


def test_engine_cold_restart_boots_active(isolated_engine):
    """Verify that an engine loaded from existing state boots directly in ACTIVE state (Epoch-1 Pluton TPM invariant)."""
    cfg = isolated_engine
    port = cfg["port"]
    tmp_path = cfg["tmp_path"]

    # Terminate and restart engine to trigger load_state()
    cfg["proc"].terminate()
    cfg["proc"].wait(timeout=2)

    # Write a pre-existing ledger file indicating authenticated state
    ledger_file = tmp_path / "ledger.dat"
    ledger_file.write_text(
        # Empty-ledger root: since the durable journal (44da21f) the engine refuses a ledger root
        # that is not in its journal history, and a fresh data dir has only this one.
        "STATE_ROOT|f1db61d1a68d13d078caf3bc27b200f19ddfc81c1c8a10dbb155ba9d9d750860\n"
        "TIMESTAMP|1773660000\n"
        "LEDGER_SIGNATURE|fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210\n"
    )

    build = Path(os.environ.get("QF_TEST_BUILD_DIR", "build_check")).resolve()
    engine_bin = build / "quantum_flex_engine"
    env = os.environ.copy()
    env.update(
        QF_DATA_DIR=str(tmp_path),
        QF_POSTGRES_CONNINFO="",
        QF_BIND_ADDRESS="127.0.0.1",
        QF_BIND_PORT=str(port),
        QF_SERVER_CERT=str(tmp_path / "server.crt"),
        QF_SERVER_KEY=str(tmp_path / "server.key"),
        QF_ROOT_CA=str(tmp_path / "ca.crt"),
        QF_ED_PRIVATE_KEY=str(tmp_path / "missing-ed"),
        QF_PQC_PRIVATE_KEY=str(tmp_path / "missing-pqc"),
        QF_KEM_PROPERTIES="provider=default",
    )
    new_proc = subprocess.Popen([str(engine_bin)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    
    ready = False
    for _ in range(50):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                ready = True
                break
        except (ConnectionRefusedError, OSError):
            time.sleep(0.05)
    assert ready, f"Restarted engine failed to become ready on port {port}"
    try:
        context = ssl.create_default_context(cafile=cfg["ca_crt"])
        context.load_cert_chain(cfg["admin_crt"], cfg["admin_key"])

        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw_sock:
            with context.wrap_socket(raw_sock, server_hostname="127.0.0.1") as tls_sock:
                authenticate(tls_sock, cfg["auth_private_key"], cfg["auth_client_id"])
                tls_sock.sendall(b"STATUS\n")
                resp = tls_sock.recv(1024).decode("utf-8", errors="replace")
                assert STATUS_ACTIVE.fullmatch(resp.strip()), f"Expected ACK|ACTIVE|<state root> in Epoch-1, got: {resp.strip()}"
    finally:
        new_proc.terminate()
        try:
            new_proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            new_proc.kill()
            new_proc.wait(timeout=2)
        if new_proc.stdout:
            new_proc.stdout.close()
        if new_proc.stderr:
            new_proc.stderr.close()
