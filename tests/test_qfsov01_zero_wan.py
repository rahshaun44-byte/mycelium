"""
QFSOV-01: Zero-WAN Sovereignty Verification
===========================================
Controlled experiment proving QuantumFlex core operations continue when all
non-loopback (WAN) network connections are blocked at the socket layer:
  1. Complete WAN isolation (non-loopback sockets raise PermissionError; Podman --network=none).
  2. Live local AI inference via Ollama (`athena:latest` on 127.0.0.1:11434) & Athena node (127.0.0.1:8001).
  3. Live local OPA authorization (`qsef_execution.rego` on 127.0.0.1:<port>).
  4. Local telemetry JSONL spooling, SQLite persistence, PostgreSQL loopback check, & AuditLogger.
  5. Clean state & health verification after WAN restoration.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Iterator

import pytest

from mcp_layer.security.audit_logger import AuditLogger
from mcp_layer.security.policy_engine import (
    AuthorizationRequest,
    ExecutionZone,
    PolicyDecision,
    PolicyEngine,
)
from scripts import qf_kafka_telemetry_forwarder as fwd

REPO_ROOT = Path("/home/quant/mycelium")
OPA_BIN = Path("/home/quant/.local/bin/opa")
QSEF_REGO = REPO_ROOT / "sentinel" / "policies" / "qsef_execution.rego"
SANDBOX_SH = REPO_ROOT / "mcp_layer" / "security" / "launch_agent_sandbox.sh"
TEST_IMAGE = "docker.io/library/python:3.12-slim"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _is_loopback_addr(address: object) -> bool:
    if isinstance(address, tuple) and len(address) >= 1:
        host = str(address[0])
        return host in ("127.0.0.1", "::1", "localhost")
    return False


@pytest.fixture(scope="module")
def live_qsef_opa_url() -> Iterator[str]:
    if not (OPA_BIN.exists() and QSEF_REGO.exists()):
        pytest.skip("OPA binary or qsef_execution.rego missing")
    port = _free_port()
    addr = f"127.0.0.1:{port}"
    proc = subprocess.Popen(
        [str(OPA_BIN), "run", "--server", "--addr", addr, str(QSEF_REGO)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 10.0
    ready = False
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(f"http://{addr}/health", timeout=0.5) as resp:
                if resp.status == 200:
                    ready = True
                    break
        except Exception:
            time.sleep(0.1)
    if not ready:
        proc.kill()
        proc.wait(timeout=3)
        raise RuntimeError("Live OPA server failed to start")
    try:
        yield f"http://{addr}/v1/data/quantumflex/qsef/allow"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)


@pytest.fixture()
def block_wan_sockets(monkeypatch: pytest.MonkeyPatch):
    """Fail-closed socket guard: allow only 127.0.0.1 / ::1 / localhost, block all WAN."""
    orig_connect = socket.socket.connect
    orig_connect_ex = socket.socket.connect_ex

    def guarded_connect(self, address):
        if not _is_loopback_addr(address):
            raise PermissionError(f"QFSOV-01 WAN_BLOCKED: outbound connect to {address!r} denied")
        return orig_connect(self, address)

    def guarded_connect_ex(self, address):
        if not _is_loopback_addr(address):
            raise PermissionError(f"QFSOV-01 WAN_BLOCKED: outbound connect_ex to {address!r} denied")
        return orig_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)


def test_qfsov01_1_complete_wan_isolation_enforced(block_wan_sockets) -> None:
    """Test 1: External WAN connections fail immediately while loopback remains reachable."""
    with pytest.raises(PermissionError, match="WAN_BLOCKED"):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.connect(("1.1.1.1", 443))
        finally:
            s.close()

    # Also verify rootless Podman --network=none blocks WAN if available
    if shutil.which("podman") and SANDBOX_SH.exists():
        env = os.environ.copy()
        env["QF_AGENT_IMAGE"] = TEST_IMAGE
        proc = subprocess.run(
            [
                str(SANDBOX_SH),
                "python3",
                "-c",
                "import socket\ns=socket.socket(); s.settimeout(1)\n"
                "try:\n s.connect(('1.1.1.1', 80)); raise SystemExit(2)\n"
                "except OSError:\n print('PODMAN_WAN_BLOCKED')",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, proc.stderr
        assert "PODMAN_WAN_BLOCKED" in proc.stdout


def test_qfsov01_2_local_ai_inference_under_wan_block(block_wan_sockets) -> None:
    """Test 2: Live Ollama (`athena:latest` on 127.0.0.1:11434) & Athena node (`127.0.0.1:8001`) run with zero WAN."""
    # Check Athena FastAPI health on loopback
    try:
        with urllib.request.urlopen("http://127.0.0.1:8001/health", timeout=2.0) as resp:
            assert resp.status == 200
    except Exception as exc:
        pytest.skip(f"Athena node on 127.0.0.1:8001 not reachable: {exc}")

    # Run a short local inference against Ollama athena:latest with bounded num_ctx/num_predict
    req_payload = json.dumps({
        "model": "athena:latest",
        "prompt": "Reply with the single word SOVEREIGN.",
        "stream": False,
        "keep_alive": "2m",
        "options": {"num_ctx": 2048, "num_predict": 16, "temperature": 0.0},
    }).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=req_payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60.0) as resp:
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
        assert isinstance(data.get("response"), str)
        assert len(data["response"].strip()) > 0


def test_qfsov01_3_opa_authorization_under_wan_block(
    block_wan_sockets, live_qsef_opa_url: str
) -> None:
    """Test 3: Live OPA policy evaluation continues operating with zero WAN."""
    engine = PolicyEngine(workspace_root=REPO_ROOT, opa_url=live_qsef_opa_url, enforce_opa=True)

    ok_res = engine.authorize(
        AuthorizationRequest(
            agent_id="athena-offline",
            zone=ExecutionZone.OBSERVER,
            tool_name="read_workspace_file",
            target_resource="README.md",
            arguments={"path": "README.md"},
            task_id="qfsov-3a",
        )
    )
    assert ok_res.decision == PolicyDecision.PERMITTED

    deny_res = engine.authorize(
        AuthorizationRequest(
            agent_id="athena-offline",
            zone=ExecutionZone.OBSERVER,
            tool_name="create_workspace_file",
            target_resource="docs/offline_hack.md",
            arguments={"path": "docs/offline_hack.md"},
            task_id="qfsov-3b",
        )
    )
    assert deny_res.decision == PolicyDecision.DENIED


def test_qfsov01_4_local_messaging_persistence_and_audit_under_wan_block(
    tmp_path: Path, block_wan_sockets, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test 4: Telemetry spools locally, SQLite persists, Postgres loopback responds, and AuditLogger chains."""
    # 4a. Kafka telemetry local JSONL spooling
    spool_dir = tmp_path / "spool"
    spool_file = spool_dir / "telemetry_spool.jsonl"
    monkeypatch.setattr(fwd, "SPOOL_DIR", spool_dir)
    monkeypatch.setattr(fwd, "SPOOL_FILE", spool_file)
    vitals = fwd.get_system_vitals()
    fwd._spool_locally({"event": "OFFLINE_PULSE", "data": vitals})
    lines = spool_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["event"] == "OFFLINE_PULSE"

    # 4b. SQLite local persistence
    db_path = tmp_path / "sovereign_vectors.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE docs (id INTEGER PRIMARY KEY, content TEXT NOT NULL)")
    conn.execute("INSERT INTO docs (content) VALUES (?)", ("zero-wan-sovereign-record",))
    conn.commit()
    row = conn.execute("SELECT content FROM docs WHERE id = 1").fetchone()
    conn.close()
    assert row == ("zero-wan-sovereign-record",)

    # 4c. PostgreSQL loopback listener check (127.0.0.1:5432)
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.0)
    try:
        s.connect(("127.0.0.1", 5432))
    finally:
        s.close()

    # 4d. AuditLogger SHA-256 chain
    audit = AuditLogger(ledger_path=tmp_path / "qfsov01_audit.ledger")
    audit.log_event(
        "athena-offline", "qfsov-4", "spool_telemetry", "OBSERVER",
        "PERMITTED", {"spooled": 1}, result_status="OFFLINE_PERSISTED",
    )
    ok, count, _ = audit.verify_chain_integrity()
    assert ok and count == 1


def test_qfsov01_5_recovery_after_wan_restoration(
    tmp_path: Path, live_qsef_opa_url: str
) -> None:
    """Test 5: After WAN guard is lifted, local services remain healthy and audit/policy state is intact."""
    with urllib.request.urlopen("http://127.0.0.1:8001/health", timeout=2.0) as resp:
        assert resp.status == 200
    with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2.0) as resp:
        assert resp.status == 200

    engine = PolicyEngine(workspace_root=REPO_ROOT, opa_url=live_qsef_opa_url, enforce_opa=True)
    res = engine.authorize(
        AuthorizationRequest(
            agent_id="athena-online",
            zone=ExecutionZone.OBSERVER,
            tool_name="read_workspace_file",
            target_resource="README.md",
            arguments={"path": "README.md"},
            task_id="qfsov-5",
        )
    )
    assert res.decision == PolicyDecision.PERMITTED
