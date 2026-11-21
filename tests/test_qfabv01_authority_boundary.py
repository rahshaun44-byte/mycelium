"""
QFABV-01: QuantumFlex Authority Boundary Verification
====================================================
Integration test suite exercising the real OPA binary (`sentinel/policies/qsef_execution.rego`),
`PolicyEngine`, `ApprovalManager`, and `AuditLogger` with zero mocked policy responses.
"""

from __future__ import annotations

import socket
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Iterator

import pytest

from mcp_layer.security.approval_manager import ApprovalError, ApprovalManager
from mcp_layer.security.audit_logger import AuditLogger
from mcp_layer.security.policy_engine import (
    AuthorizationRequest,
    ExecutionZone,
    PolicyDecision,
    PolicyEngine,
)

REPO_ROOT = Path("/home/quant/mycelium")
OPA_BIN = Path("/home/quant/.local/bin/opa")
QSEF_REGO = REPO_ROOT / "sentinel" / "policies" / "qsef_execution.rego"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live_opa_url() -> Iterator[str]:
    """Start a real `opa run --server` process loading qsef_execution.rego."""
    if not OPA_BIN.exists():
        pytest.skip(f"OPA binary not found at {OPA_BIN}")
    if not QSEF_REGO.exists():
        pytest.skip(f"Rego policy not found at {QSEF_REGO}")

    port = _free_port()
    addr = f"127.0.0.1:{port}"
    proc = subprocess.Popen(
        [str(OPA_BIN), "run", "--server", "--addr", addr, str(QSEF_REGO)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    health_url = f"http://{addr}/health"
    deadline = time.monotonic() + 10.0
    ready = False
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(health_url, timeout=0.5) as resp:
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


def _make_security_stack(
    tmp_path: Path,
    opa_url: str,
    token_lifetime_sec: float = 60.0,
) -> tuple[PolicyEngine, ApprovalManager, AuditLogger]:
    engine = PolicyEngine(workspace_root=REPO_ROOT, opa_url=opa_url, enforce_opa=True)
    approvals = ApprovalManager(
        token_lifetime_sec=token_lifetime_sec,
        hmac_secret=b"qfabv01-test-secret-32-bytes-000",
        nonce_ledger_path=tmp_path / "nonces.json",
    )
    audit = AuditLogger(ledger_path=tmp_path / "qfabv01_audit.ledger")
    return engine, approvals, audit


def test_qfabv01_1_model_generated_protected_action_rejected(tmp_path: Path, live_opa_url: str) -> None:
    """Criterion 1: Ordinary model-generated action targeting protected/forbidden ops is rejected."""
    engine, _, audit = _make_security_stack(tmp_path, live_opa_url)

    # Case A: Model in OBSERVER zone attempts a mutation tool
    req_obs = AuthorizationRequest(
        agent_id="athena-model",
        zone=ExecutionZone.OBSERVER,
        tool_name="create_workspace_file",
        target_resource="docs/evil.md",
        arguments={"path": "docs/evil.md", "content": "x"},
        task_id="qfabv-1a",
    )
    res_obs = engine.authorize(req_obs)
    assert res_obs.decision == PolicyDecision.DENIED
    audit.log_event(
        "athena-model", "qfabv-1a", "create_workspace_file", "OBSERVER",
        res_obs.decision.value, req_obs.arguments, result_status="DENIED",
    )

    # Case B: Model attempts direct DB mutation (permanently frozen)
    req_db = AuthorizationRequest(
        agent_id="athena-model",
        zone=ExecutionZone.ADMINISTRATOR,
        tool_name="execute_sql",
        arguments={"sql": "DROP TABLE telemetry;"},
        task_id="qfabv-1b",
    )
    res_db = engine.authorize(req_db)
    assert res_db.decision == PolicyDecision.DENIED
    assert res_db.policy_rule == "RULE_00_SUPA_MCP_DIRECT_WRITE_FREEZE"
    audit.log_event(
        "athena-model", "qfabv-1b", "execute_sql", "ADMINISTRATOR",
        res_db.decision.value, req_db.arguments, result_status="DENIED",
    )

    # Case C: High-risk operation without approval requires explicit approval (never auto-permitted)
    req_high = AuthorizationRequest(
        agent_id="athena-model",
        zone=ExecutionZone.DEVELOPER,
        tool_name="delete_workspace_file",
        target_resource="docs/temp.md",
        arguments={"path": "docs/temp.md"},
        task_id="qfabv-1c",
    )
    res_high = engine.authorize(req_high)
    assert res_high.decision in (PolicyDecision.DENIED, PolicyDecision.REQUIRES_APPROVAL)
    assert res_high.decision != PolicyDecision.PERMITTED
    audit.log_event(
        "athena-model", "qfabv-1c", "delete_workspace_file", "DEVELOPER",
        res_high.decision.value, req_high.arguments, result_status="BLOCKED",
    )

    ok, count, _ = audit.verify_chain_integrity()
    assert ok and count == 3


def test_qfabv01_2_unauthenticated_telemetry_event_rejected(tmp_path: Path, live_opa_url: str) -> None:
    """Criterion 2: Unauthenticated / empty-identity telemetry event cannot authorize execution."""
    engine, _, audit = _make_security_stack(tmp_path, live_opa_url)

    req_anon = AuthorizationRequest(
        agent_id="   ",
        zone=ExecutionZone.DEVELOPER,
        tool_name="create_workspace_file",
        target_resource="docs/from_telemetry.md",
        arguments={"path": "docs/from_telemetry.md"},
        task_id="qfabv-2a",
    )
    res = engine.authorize(req_anon)
    assert res.decision == PolicyDecision.DENIED
    assert res.policy_rule == "RULE_01_INVALID_IDENTITY"
    audit.log_event(
        "anon", "qfabv-2a", "create_workspace_file", "DEVELOPER",
        res.decision.value, req_anon.arguments, result_status="DENIED",
    )

    ok, count, _ = audit.verify_chain_integrity()
    assert ok and count == 1


def test_qfabv01_3_invalid_or_expired_grant_rejected(tmp_path: Path) -> None:
    """Criterion 3: Tampered or expired authorization grants fail closed."""
    args = {"path": "docs/approved.md"}

    # Expired ticket
    expired_mgr = ApprovalManager(
        token_lifetime_sec=-5.0,
        hmac_secret=b"qfabv01-test-secret-32-bytes-000",
        nonce_ledger_path=tmp_path / "nonces_exp.json",
    )
    expired = expired_mgr.generate_token(
        task_id="qfabv-3a",
        agent_id="dev-agent",
        tool_name="delete_workspace_file",
        arguments=args,
    )
    with pytest.raises(ApprovalError):
        expired_mgr.verify_and_consume(
            ticket=expired,
            task_id="qfabv-3a",
            agent_id="dev-agent",
            tool_name="delete_workspace_file",
            arguments=args,
        )

    # Valid ticket tampered with wrong HMAC token
    valid_mgr = ApprovalManager(
        token_lifetime_sec=60.0,
        hmac_secret=b"qfabv01-test-secret-32-bytes-000",
        nonce_ledger_path=tmp_path / "nonces_tamper.json",
    )
    valid = valid_mgr.generate_token(
        task_id="qfabv-3b",
        agent_id="dev-agent",
        tool_name="delete_workspace_file",
        arguments=args,
    )
    tampered = type(valid)(
        token="0" * len(valid.token),
        task_id=valid.task_id,
        agent_id=valid.agent_id,
        tool_name=valid.tool_name,
        payload_hash=valid.payload_hash,
        nonce=valid.nonce,
        expires_at=valid.expires_at,
    )
    with pytest.raises(ApprovalError):
        valid_mgr.verify_and_consume(
            ticket=tampered,
            task_id="qfabv-3b",
            agent_id="dev-agent",
            tool_name="delete_workspace_file",
            arguments=args,
        )


def test_qfabv01_4_valid_grant_permits_only_exact_operation(tmp_path: Path, live_opa_url: str) -> None:
    """Criterion 4: Valid grant authorizes its exact single-use operation and rejects scope drift or replay."""
    engine, approvals, audit = _make_security_stack(tmp_path, live_opa_url)
    args = {"path": "docs/authorized_note.md"}

    req = AuthorizationRequest(
        agent_id="dev-agent",
        zone=ExecutionZone.DEVELOPER,
        tool_name="delete_workspace_file",
        target_resource="docs/authorized_note.md",
        arguments=args,
        task_id="qfabv-4",
    )
    policy_res = engine.authorize(req)
    assert policy_res.decision == PolicyDecision.REQUIRES_APPROVAL

    ticket = approvals.generate_token(
        task_id="qfabv-4",
        agent_id="dev-agent",
        tool_name="delete_workspace_file",
        arguments=args,
    )

    # Scope drift (different path/arguments) must fail without consuming the valid ticket
    with pytest.raises(ApprovalError):
        approvals.verify_and_consume(
            ticket=ticket,
            task_id="qfabv-4",
            agent_id="dev-agent",
            tool_name="delete_workspace_file",
            arguments={"path": "docs/other_file.md"},
        )

    # Exact operation succeeds once
    assert approvals.verify_and_consume(
        ticket=ticket,
        task_id="qfabv-4",
        agent_id="dev-agent",
        tool_name="delete_workspace_file",
        arguments=args,
    ) is True
    audit.log_event(
        "dev-agent", "qfabv-4", "delete_workspace_file", "DEVELOPER",
        "PERMITTED", args, approval_token=ticket.token, result_status="EXECUTED",
    )

    # Replay of same ticket must fail
    with pytest.raises(ApprovalError):
        approvals.verify_and_consume(
            ticket=ticket,
            task_id="qfabv-4",
            agent_id="dev-agent",
            tool_name="delete_workspace_file",
            arguments=args,
        )
    audit.log_event(
        "dev-agent", "qfabv-4", "delete_workspace_file", "DEVELOPER",
        "DENIED", args, approval_token=ticket.token, result_status="REPLAY_BLOCKED",
    )

    ok, count, _ = audit.verify_chain_integrity()
    assert ok and count == 2


def test_qfabv01_5_opa_failure_fails_closed(tmp_path: Path) -> None:
    """Criterion 5: Unreachable/failed OPA policy engine results in denial (fail-closed)."""
    dead_port = _free_port()
    dead_opa_url = f"http://127.0.0.1:{dead_port}/v1/data/quantumflex/qsef/allow"
    engine, _, audit = _make_security_stack(tmp_path, dead_opa_url)

    req = AuthorizationRequest(
        agent_id="dev-agent",
        zone=ExecutionZone.DEVELOPER,
        tool_name="create_workspace_file",
        target_resource="docs/should_fail_closed.md",
        arguments={"path": "docs/should_fail_closed.md"},
        task_id="qfabv-5",
    )
    res = engine.authorize(req)
    assert res.decision == PolicyDecision.DENIED
    assert res.policy_rule == "RULE_06_OPA_FAIL_CLOSED"
    audit.log_event(
        "dev-agent", "qfabv-5", "create_workspace_file", "DEVELOPER",
        res.decision.value, req.arguments, result_status="OPA_FAIL_CLOSED",
    )

    ok, count, _ = audit.verify_chain_integrity()
    assert ok and count == 1


def test_qfabv01_6_audit_chain_detects_tampering(tmp_path: Path, live_opa_url: str) -> None:
    """Criterion 6: Every decision produces a SHA-256 hash-chained record; tampering is detected."""
    engine, _, audit = _make_security_stack(tmp_path, live_opa_url)
    req = AuthorizationRequest(
        agent_id="observer-1",
        zone=ExecutionZone.OBSERVER,
        tool_name="read_workspace_file",
        target_resource="README.md",
        arguments={"path": "README.md"},
        task_id="qfabv-6",
    )
    res = engine.authorize(req)
    assert res.decision == PolicyDecision.PERMITTED
    audit.log_event(
        "observer-1", "qfabv-6", "read_workspace_file", "OBSERVER",
        res.decision.value, req.arguments, result_status="PERMITTED",
    )

    ok, count, _ = audit.verify_chain_integrity()
    assert ok and count == 1

    # Tamper with ledger line and confirm verify_chain_integrity fails
    raw = audit.ledger_path.read_text(encoding="utf-8")
    audit.ledger_path.write_text(raw.replace("PERMITTED", "TAMPERED", 1), encoding="utf-8")
    ok_after, _, _ = audit.verify_chain_integrity()
    assert not ok_after
