"""
QFSV-03: Policy Membrane Verification
=====================================
Exercises live OPA `0.68.0` servers loading:
  - `sentinel/policies/membrane_health.rego` (cryptographic compliance membrane)
  - `sentinel/policies/qsef_execution.rego` (execution authorization membrane)
paired with `PolicyEngine`, `MCPToolDispatcher`, and `AuditLogger` (zero mocked OPA).
"""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Iterator

import pytest

from mcp_layer.circuit_breaker import AgentCircuitBreaker, BreakerConfig
from mcp_layer.dispatcher import MCPToolDispatcher
from mcp_layer.security.audit_logger import AuditLogger
from mcp_layer.security.policy_engine import (
    AuthorizationRequest,
    ExecutionZone,
    PolicyDecision,
    PolicyEngine,
)

REPO_ROOT = Path("/home/quant/mycelium")
OPA_BIN = Path("/home/quant/.local/bin/opa")
MEMBRANE_REGO = REPO_ROOT / "sentinel" / "policies" / "membrane_health.rego"
QSEF_REGO = REPO_ROOT / "sentinel" / "policies" / "qsef_execution.rego"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_opa(rego_path: Path) -> tuple[subprocess.Popen[bytes], str]:
    if not OPA_BIN.exists():
        pytest.skip(f"OPA binary not found at {OPA_BIN}")
    if not rego_path.exists():
        pytest.skip(f"Rego policy not found at {rego_path}")

    port = _free_port()
    addr = f"127.0.0.1:{port}"
    proc = subprocess.Popen(
        [str(OPA_BIN), "run", "--server", "--addr", addr, str(rego_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(f"http://{addr}/health", timeout=0.5) as resp:
                if resp.status == 200:
                    return proc, f"http://{addr}"
        except Exception:
            time.sleep(0.1)
    proc.kill()
    proc.wait(timeout=3)
    raise RuntimeError(f"OPA server failed to start for {rego_path}")


def _stop_opa(proc: subprocess.Popen[bytes]) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3)


@pytest.fixture(scope="module")
def membrane_opa_base() -> Iterator[str]:
    proc, base_url = _start_opa(MEMBRANE_REGO)
    try:
        yield base_url
    finally:
        _stop_opa(proc)


@pytest.fixture(scope="module")
def qsef_opa_url() -> Iterator[str]:
    proc, base_url = _start_opa(QSEF_REGO)
    try:
        yield f"{base_url}/v1/data/quantumflex/qsef/allow"
    finally:
        _stop_opa(proc)


def _opa_put(url: str, payload: dict) -> None:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=2.0) as resp:
        assert resp.status in (200, 204)


def _opa_post(url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=2.0) as resp:
        assert resp.status == 200
        return json.loads(resp.read().decode("utf-8"))


def _healthy_cbom_input() -> dict:
    return {
        "requested_profile": "agility",
        "metadata": {"timestamp": "2026-11-17T04:56:00Z"},
        "components": [
            {
                "type": "crypto-asset",
                "cryptoProperties": {
                    "algorithmProperties": {"algorithm": "ML-KEM-768"},
                },
            }
        ],
    }


def test_qfsv03_1_valid_and_dynamic_policy_update_in_membrane_health(membrane_opa_base: str) -> None:
    """Valid CBOM passes when threat flags are safe, and immediately flips to TOXIC on policy update."""
    _opa_put(
        f"{membrane_opa_base}/v1/data/threat_flags",
        {"ML_KEM_COMPROMISED": False, "FRODOKEM_COMPROMISED": False},
    )
    verdict_ok = _opa_post(
        f"{membrane_opa_base}/v1/data/membrane/health/verdict",
        {"input": _healthy_cbom_input()},
    )["result"]
    assert verdict_ok["node_status"] == "COMPLIANT"
    assert verdict_ok["verification_state"] == "VERIFIED"

    # Dynamic policy update: mark ML-KEM compromised
    _opa_put(
        f"{membrane_opa_base}/v1/data/threat_flags",
        {"ML_KEM_COMPROMISED": True, "FRODOKEM_COMPROMISED": False},
    )
    verdict_compromised = _opa_post(
        f"{membrane_opa_base}/v1/data/membrane/health/verdict",
        {"input": _healthy_cbom_input()},
    )["result"]
    assert verdict_compromised["node_status"] == "TOXIC"
    assert verdict_compromised["recommended_fallback"] == "FrodoKEM-976-AES"


def test_qfsv03_2_malformed_and_missing_inputs_never_admitted(membrane_opa_base: str) -> None:
    """Missing profile, empty components, and malformed non-object inputs never become VERIFIED/COMPLIANT."""
    for bad_input in [
        {},
        {"requested_profile": "unknown_profile", "components": []},
        "malformed-string-input",
        None,
    ]:
        body = _opa_post(
            f"{membrane_opa_base}/v1/data/membrane/health/verdict",
            {"input": bad_input},
        )
        res = body.get("result")
        assert res is None or (
            res.get("node_status") != "COMPLIANT"
            and res.get("verification_state") != "VERIFIED"
        )


def test_qfsv03_3_opa_unavailable_denies_execution(tmp_path: Path) -> None:
    """Unreachable OPA membrane fails closed with RULE_06_OPA_FAIL_CLOSED."""
    dead_url = f"http://127.0.0.1:{_free_port()}/v1/data/quantumflex/qsef/allow"
    engine = PolicyEngine(workspace_root=REPO_ROOT, opa_url=dead_url, enforce_opa=True)
    res = engine.authorize(
        AuthorizationRequest(
            agent_id="dev-1",
            zone=ExecutionZone.DEVELOPER,
            tool_name="create_workspace_file",
            target_resource="docs/test.md",
            arguments={"path": "docs/test.md"},
            task_id="qfsv03-3",
        )
    )
    assert res.decision == PolicyDecision.DENIED
    assert res.policy_rule == "RULE_06_OPA_FAIL_CLOSED"


def test_qfsv03_4_mcp_dispatcher_cannot_override_opa_denial_and_logs_audit(
    tmp_path: Path, qsef_opa_url: str
) -> None:
    """MCPToolDispatcher + PolicyEngine + AuditLogger blocks execution on OPA denial and records intact chain."""
    engine = PolicyEngine(workspace_root=REPO_ROOT, opa_url=qsef_opa_url, enforce_opa=True)
    audit = AuditLogger(ledger_path=tmp_path / "qfsv03_audit.ledger")
    dispatcher = MCPToolDispatcher(breaker=AgentCircuitBreaker(BreakerConfig()))
    executed_calls: list[str] = []

    def gated_create_file(agent_id: str, zone: str, path: str) -> dict:
        req = AuthorizationRequest(
            agent_id=agent_id,
            zone=ExecutionZone(zone),
            tool_name="create_workspace_file",
            target_resource=path,
            arguments={"path": path},
            task_id="qfsv03-4",
        )
        verdict = engine.authorize(req)
        audit.log_event(
            agent_id, "qfsv03-4", "create_workspace_file", zone,
            verdict.decision.value, req.arguments, result_status=verdict.policy_rule,
        )
        if verdict.decision != PolicyDecision.PERMITTED:
            raise PermissionError(verdict.reason)
        executed_calls.append(path)
        return {"created": path}

    dispatcher.register_tool("create_workspace_file", gated_create_file)

    # Denied: OBSERVER attempting mutation cannot bypass OPA via MCPToolDispatcher
    with pytest.raises(PermissionError):
        asyncio.run(
            dispatcher.dispatch_async(
                "athena-agent",
                "create_workspace_file",
                {"agent_id": "athena-agent", "zone": "OBSERVER", "path": "docs/unauth.md"},
            )
        )
    assert executed_calls == []

    # Denied: DEVELOPER attempting protected path (mcp_layer/security) is blocked by OPA
    with pytest.raises(PermissionError):
        asyncio.run(
            dispatcher.dispatch_async(
                "dev-agent",
                "create_workspace_file",
                {"agent_id": "dev-agent", "zone": "DEVELOPER", "path": "mcp_layer/security/hack.py"},
            )
        )
    assert executed_calls == []

    # Permitted: DEVELOPER creating a normal workspace doc passes OPA & executes
    ok_res = asyncio.run(
        dispatcher.dispatch_async(
            "dev-agent",
            "create_workspace_file",
            {"agent_id": "dev-agent", "zone": "DEVELOPER", "path": "docs/allowed_doc.md"},
        )
    )
    assert ok_res["status"] == "OK"
    assert executed_calls == ["docs/allowed_doc.md"]

    ok, count, _ = audit.verify_chain_integrity()
    assert ok and count == 3
