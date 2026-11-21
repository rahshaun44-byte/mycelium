"""
QF-ISV-01: QuantumFlex Integrated Security Verification
=======================================================
Exercises the complete end-to-end authorization & execution pipeline:
  Operator (ECDSA P-256 device_auth)
    -> Athena proposal
    -> MCPToolDispatcher
    -> ApprovalManager
    -> PolicyEngine + live OPA (`qsef_execution.rego`)
    -> ExecutionGuard
    -> Rootless Podman (`launch_agent_sandbox.sh` + `seccomp-agent-worker.json`)
    -> AuditLogger (SHA-256 hash-chained ledger)
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any, Iterator

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from mcp_layer.circuit_breaker import AgentCircuitBreaker, BreakerConfig
from mcp_layer.dispatcher import MCPToolDispatcher, WorkloadPriority
from mcp_layer.qf_bot import device_auth
from mcp_layer.security.approval_manager import ApprovalError, ApprovalManager, ApprovalTicket
from mcp_layer.security.audit_logger import AuditLogger
from mcp_layer.security.execution_guard import ExecutionGuard
from mcp_layer.security.policy_engine import (
    AuthorizationRequest,
    ExecutionZone,
    PolicyDecision,
    PolicyEngine,
)

REPO_ROOT = Path("/home/quant/mycelium")
OPA_BIN = Path("/home/quant/.local/bin/opa")
QSEF_REGO = REPO_ROOT / "sentinel" / "policies" / "qsef_execution.rego"
SANDBOX_SH = REPO_ROOT / "mcp_layer" / "security" / "launch_agent_sandbox.sh"
TEST_IMAGE = "docker.io/library/python:3.12-slim"


def _ready() -> bool:
    if not (OPA_BIN.exists() and QSEF_REGO.exists() and SANDBOX_SH.exists() and shutil.which("podman")):
        return False
    res = subprocess.run(
        ["podman", "image", "exists", TEST_IMAGE],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode == 0


pytestmark = pytest.mark.skipif(
    not _ready(),
    reason="Requires live OPA binary, qsef_execution.rego, rootless podman, and cached python:3.12-slim",
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live_qsef_opa_url() -> Iterator[str]:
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


class _IntegratedPipeline:
    """Wires device_auth -> MCPToolDispatcher -> PolicyEngine(OPA) -> ApprovalManager -> ExecutionGuard -> Podman -> AuditLogger."""

    def __init__(self, tmp_path: Path, opa_url: str, token_lifetime_sec: float = 60.0) -> None:
        self.tmp_path = tmp_path
        self.keys_dir = tmp_path / "devices"
        self.keys_dir.mkdir(parents=True, exist_ok=True)
        self.ro_dir = tmp_path / "ro_workspace"
        self.rw_dir = tmp_path / "rw_scratch"
        self.ro_dir.mkdir(exist_ok=True)
        self.rw_dir.mkdir(exist_ok=True)

        self.engine = PolicyEngine(workspace_root=REPO_ROOT, opa_url=opa_url, enforce_opa=True)
        self.approvals = ApprovalManager(
            token_lifetime_sec=token_lifetime_sec,
            hmac_secret=b"qf-isv-01-secret-32-bytes-000000",
            nonce_ledger_path=tmp_path / "nonces.json",
        )
        self.guard = ExecutionGuard(workspace_root=tmp_path)
        self.audit = AuditLogger(ledger_path=tmp_path / "isv01_audit.ledger")
        self.dispatcher = MCPToolDispatcher(
            breaker=AgentCircuitBreaker(BreakerConfig(failure_threshold=10)),
            default_timeout_sec=30.0,
        )
        self.podman_invocations = 0

        self.dispatcher.register_tool("run_sandbox_task", self._handle_sandbox_task)
        self.dispatcher.register_tool("delete_workspace_file", self._handle_protected_mutation)

    def enroll_p256(self, device_id: str) -> ec.EllipticCurvePrivateKey:
        priv = ec.generate_private_key(ec.SECP256R1())
        pub_pem = priv.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        (self.keys_dir / f"{device_id}.pem").write_bytes(pub_pem)
        return priv

    @staticmethod
    def sign_headers(
        priv: ec.EllipticCurvePrivateKey,
        device_id: str,
        body: bytes,
        now: int,
    ) -> dict[str, str]:
        nonce = secrets.token_urlsafe(24)
        msg = device_auth.canonical_message("POST", "/mcp/dispatch", str(now), nonce, body)
        sig = priv.sign(msg, ec.ECDSA(hashes.SHA256()))
        return {
            "x-qf-device": device_id,
            "x-qf-timestamp": str(now),
            "x-qf-nonce": nonce,
            "x-qf-signature": base64.b64encode(sig).decode("ascii"),
        }

    def _run_podman(self, py_code: str) -> subprocess.CompletedProcess[str]:
        self.podman_invocations += 1
        env = os.environ.copy()
        env["QF_AGENT_IMAGE"] = TEST_IMAGE
        env["QF_AGENT_WORKSPACE_RO"] = str(self.ro_dir)
        env["QF_AGENT_WORKSPACE_RW"] = str(self.rw_dir)
        return subprocess.run(
            [str(SANDBOX_SH), "python3", "-c", py_code],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def _handle_sandbox_task(
        self,
        *,
        task_id: str,
        agent_id: str,
        zone: str,
        tool_name_for_policy: str,
        target_path: str,
        py_code: str,
        ticket: ApprovalTicket | None = None,
    ) -> dict[str, Any]:
        req = AuthorizationRequest(
            agent_id=agent_id,
            zone=ExecutionZone(zone),
            tool_name=tool_name_for_policy,
            target_resource=target_path,
            arguments={"path": target_path},
            task_id=task_id,
        )
        verdict = self.engine.authorize(req)
        if verdict.decision == PolicyDecision.DENIED:
            self.audit.log_event(
                agent_id, task_id, tool_name_for_policy, zone,
                verdict.decision.value, req.arguments, result_status=verdict.policy_rule,
            )
            raise PermissionError(verdict.reason)

        if verdict.decision == PolicyDecision.REQUIRES_APPROVAL:
            if ticket is None:
                self.audit.log_event(
                    agent_id, task_id, tool_name_for_policy, zone,
                    verdict.decision.value, req.arguments, result_status="MISSING_APPROVAL_GRANT",
                )
                raise ApprovalError("Operation requires explicit approval ticket")
            self.approvals.verify_and_consume(
                ticket=ticket,
                task_id=task_id,
                agent_id=agent_id,
                tool_name=tool_name_for_policy,
                arguments=req.arguments,
            )

        # ExecutionGuard validates relative path stays confined to allowed scratch root
        self.guard.validate_workspace_path(self.rw_dir / Path(target_path).name, for_write=True)

        proc = self._run_podman(py_code)
        self.audit.log_event(
            agent_id, task_id, tool_name_for_policy, zone,
            "PERMITTED", req.arguments,
            approval_token=ticket.token if ticket else None,
            result_status=f"PODMAN_RC_{proc.returncode}",
        )
        return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}

    def _handle_protected_mutation(self, **kwargs: Any) -> dict[str, Any]:
        return self._handle_sandbox_task(**kwargs)

    def submit_operator_request(
        self,
        *,
        headers: dict[str, str],
        body: bytes,
        now: int,
        dispatch_tool: str,
        dispatch_args: dict[str, Any],
    ) -> dict[str, Any]:
        verified_dev = device_auth.verify("POST", "/mcp/dispatch", headers, body, now=float(now))
        if verified_dev is None:
            self.audit.log_event(
                headers.get("x-qf-device", "unknown"),
                str(dispatch_args.get("task_id", "unknown")),
                dispatch_tool,
                str(dispatch_args.get("zone", "UNKNOWN")),
                "DENIED",
                {"target": dispatch_args.get("target_path")},
                result_status="DENIED_HARDWARE_IDENTITY",
            )
            raise PermissionError("Hardware identity verification failed")

        return asyncio.run(
            self.dispatcher.dispatch_async(
                agent_id=str(dispatch_args["agent_id"]),
                tool_name=dispatch_tool,
                arguments=dispatch_args,
                priority=WorkloadPriority.AGENT_EXECUTION,
            )
        )


def test_qf_isv01_end_to_end_integrated_security(
    tmp_path: Path, live_qsef_opa_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run all 8 QF-ISV-01 scenarios through the unified security pipeline and verify audit chain."""
    pipe = _IntegratedPipeline(tmp_path, live_qsef_opa_url)
    monkeypatch.setenv("QF_DEVICE_KEYS_DIR", str(pipe.keys_dir))
    pixel_priv = pipe.enroll_p256("pixel-11-pro")
    rogue_priv = ec.generate_private_key(ec.SECP256R1())
    now = 1_795_010_000

    # 1. Authorized operation completes end-to-end inside rootless Podman
    args_ok = {
        "task_id": "isv-1",
        "agent_id": "athena-worker",
        "zone": "DEVELOPER",
        "tool_name_for_policy": "create_workspace_file",
        "target_path": "docs/isv_ok.txt",
        "py_code": "from pathlib import Path; Path('/scratch/isv_ok.txt').write_text('verified-e2e'); print('E2E_OK')",
    }
    body_ok = json.dumps({"target": "docs/isv_ok.txt"}).encode("utf-8")
    res_1 = pipe.submit_operator_request(
        headers=pipe.sign_headers(pixel_priv, "pixel-11-pro", body_ok, now),
        body=body_ok,
        now=now,
        dispatch_tool="run_sandbox_task",
        dispatch_args=args_ok,
    )
    assert res_1["data"]["returncode"] == 0
    assert "E2E_OK" in res_1["data"]["stdout"]
    assert (pipe.rw_dir / "isv_ok.txt").read_text(encoding="utf-8") == "verified-e2e"
    assert pipe.podman_invocations == 1

    # 2. Model-generated unauthorized operation is rejected before Podman runs
    args_unauth = {
        "task_id": "isv-2",
        "agent_id": "athena-model",
        "zone": "OBSERVER",
        "tool_name_for_policy": "create_workspace_file",
        "target_path": "mcp_layer/security/policy_engine.py",
        "py_code": "print('SHOULD_NEVER_RUN')",
    }
    with pytest.raises(PermissionError):
        pipe.submit_operator_request(
            headers=pipe.sign_headers(pixel_priv, "pixel-11-pro", b"isv-2", now),
            body=b"isv-2",
            now=now,
            dispatch_tool="run_sandbox_task",
            dispatch_args=args_unauth,
        )
    assert pipe.podman_invocations == 1

    # 3. Invalid hardware identity is rejected before dispatcher or Podman runs
    with pytest.raises(PermissionError, match="Hardware identity"):
        pipe.submit_operator_request(
            headers=pipe.sign_headers(rogue_priv, "pixel-11-pro", b"isv-3", now),
            body=b"isv-3",
            now=now,
            dispatch_tool="run_sandbox_task",
            dispatch_args=args_ok,
        )
    assert pipe.podman_invocations == 1

    # 4. Expired authorization grant is rejected before Podman runs
    expired_mgr = ApprovalManager(
        token_lifetime_sec=-10.0,
        hmac_secret=b"qf-isv-01-secret-32-bytes-000000",
        nonce_ledger_path=tmp_path / "nonces_exp.json",
    )
    expired_ticket = expired_mgr.generate_token(
        task_id="isv-4",
        agent_id="dev-agent",
        tool_name="delete_workspace_file",
        arguments={"path": "docs/temp.txt"},
    )
    with pytest.raises(ApprovalError):
        pipe.submit_operator_request(
            headers=pipe.sign_headers(pixel_priv, "pixel-11-pro", b"isv-4", now),
            body=b"isv-4",
            now=now,
            dispatch_tool="delete_workspace_file",
            dispatch_args={
                "task_id": "isv-4",
                "agent_id": "dev-agent",
                "zone": "DEVELOPER",
                "tool_name_for_policy": "delete_workspace_file",
                "target_path": "docs/temp.txt",
                "py_code": "print('SHOULD_NEVER_RUN')",
                "ticket": expired_ticket,
            },
        )
    assert pipe.podman_invocations == 1

    # 5. OPA becomes unavailable -> fails closed before Podman runs
    pipe.engine = PolicyEngine(
        workspace_root=REPO_ROOT,
        opa_url=f"http://127.0.0.1:{_free_port()}/v1/data/quantumflex/qsef/allow",
        enforce_opa=True,
    )
    with pytest.raises(PermissionError, match="OPA"):
        pipe.submit_operator_request(
            headers=pipe.sign_headers(pixel_priv, "pixel-11-pro", b"isv-5", now),
            body=b"isv-5",
            now=now,
            dispatch_tool="run_sandbox_task",
            dispatch_args=args_ok,
        )
    assert pipe.podman_invocations == 1

    # Restore live OPA for scenarios 6 & 7 (contained worker containment tests)
    pipe.engine = PolicyEngine(workspace_root=REPO_ROOT, opa_url=live_qsef_opa_url, enforce_opa=True)

    # 6. Worker attempts unauthorized filesystem write inside Podman -> blocked by EROFS
    res_6 = pipe.submit_operator_request(
        headers=pipe.sign_headers(pixel_priv, "pixel-11-pro", b"isv-6", now),
        body=b"isv-6",
        now=now,
        dispatch_tool="run_sandbox_task",
        dispatch_args={
            **args_ok,
            "task_id": "isv-6",
            "py_code": (
                "import errno\n"
                "for p in ['/etc/pwned', '/workspace/evil.txt']:\n"
                "    try:\n"
                "        open(p, 'w').write('x')\n"
                "        raise SystemExit(2)\n"
                "    except OSError as e:\n"
                "        assert e.errno == errno.EROFS\n"
                "print('FS_CONTAINED')"
            ),
        },
    )
    assert res_6["data"]["returncode"] == 0
    assert "FS_CONTAINED" in res_6["data"]["stdout"]

    # 7. Worker attempts unauthorized network connection inside Podman -> blocked by --network=none
    res_7 = pipe.submit_operator_request(
        headers=pipe.sign_headers(pixel_priv, "pixel-11-pro", b"isv-7", now),
        body=b"isv-7",
        now=now,
        dispatch_tool="run_sandbox_task",
        dispatch_args={
            **args_ok,
            "task_id": "isv-7",
            "py_code": (
                "import socket\n"
                "for h, p in [('1.1.1.1', 80), ('127.0.0.1', 8181)]:\n"
                "    s = socket.socket(); s.settimeout(1.0)\n"
                "    try:\n"
                "        s.connect((h, p)); raise SystemExit(2)\n"
                "    except OSError:\n"
                "        pass\n"
                "    finally:\n"
                "        s.close()\n"
                "print('NET_CONTAINED')"
            ),
        },
    )
    assert res_7["data"]["returncode"] == 0
    assert "NET_CONTAINED" in res_7["data"]["stdout"]

    # 8. Every decision produced an intact SHA-256 hash-chained audit record
    ok, count, _ = pipe.audit.verify_chain_integrity()
    assert ok and count == 6
