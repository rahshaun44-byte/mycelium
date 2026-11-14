#!/usr/bin/env python3
"""
QF-DEV-01 — The Claw Authorization & Execution Pipeline Hardening Tests
========================================================================
Regression suite verifying:
  1. P0: REQUIRES_APPROVAL never falls through as PERMITTED in controller.py or swarm_worker.py.
  2. P0: Single-use approval token validation (binding to task_id, agent_id, tool_name, payload_hash, expiry, replay).
  3. P1: Constrained LLM tool schema in controller.py rejects hallucinated/free-text actions.
  4. P2: Human review state machine (HOLD -> APPROVE -> EXECUTE, HOLD -> REJECT -> CANCELLED).
  5. P3: Fail-closed live OPA policy evaluation in PolicyEngine.
  6. Protected paths remain strictly DENIED (never bypassed via approval).
  7. Git worktree commits require both human approval AND passing test validation.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("GHOSTNODE_DB_USER", "test")
os.environ.setdefault("GHOSTNODE_DB_PASSWORD", "test")

import mcp_layer.controller as controller
import mcp_layer.swarm_worker as swarm_worker
from mcp_layer.security.approval_manager import ApprovalError, ApprovalManager, ApprovalTicket
from mcp_layer.security.policy_engine import (
    AuthorizationRequest,
    ExecutionZone,
    PolicyDecision,
    PolicyEngine,
)


class _MockCursor:
    def __init__(self, fetch_rows=None):
        self.fetch_rows = list(fetch_rows or [])
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        if self.fetch_rows:
            return self.fetch_rows.pop(0)
        return (101,)

    def close(self):
        pass


class _MockConn:
    def __init__(self, cursor):
        self._cursor = cursor
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self, cursor_factory=None):
        return self._cursor

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


# ──────────────────────────────────────────────────────────────────────────────
# 1. P0: REQUIRES_APPROVAL Fall-Through Prevention (Controller & Worker)
# ──────────────────────────────────────────────────────────────────────────────

def test_controller_holds_requires_approval_task_instead_of_pending(monkeypatch):
    """REQUIRES_APPROVAL tasks must be held as AWAITING_APPROVAL, never queued as PENDING."""
    monkeypatch.setattr(controller, "checkpoint_task", lambda tid: None)
    cur = _MockCursor(fetch_rows=[(501,)])
    conn = _MockConn(cur)

    task_dict = {
        "target_node": "qwen_coder",
        "action": "delete_workspace_file",
        "parameters": {"path": "scratch/obsolete.txt"},
    }
    outcome = controller.authorize_and_enqueue_task(conn, "Remove scratch file", task_dict)

    assert outcome["status"] == "AWAITING_APPROVAL"
    assert outcome["decision"] == "REQUIRES_APPROVAL"
    assert outcome["task_id"] == 501
    assert "approval_ticket" in outcome
    assert outcome["approval_ticket"]["task_id"] == "501"
    assert outcome["approval_ticket"]["tool_name"] == "delete_workspace_file"
    assert conn.committed is True

    insert_sql, insert_params = cur.executed[0]
    assert "'AWAITING_APPROVAL'" in insert_sql
    assert "'PENDING'" not in insert_sql


def test_controller_rejects_denied_task_without_queuing(monkeypatch):
    """DENIED tasks (e.g., protected path mutation) must be rejected and never inserted into DB."""
    cur = _MockCursor()
    conn = _MockConn(cur)

    task_dict = {
        "target_node": "qwen_coder",
        "action": "delete_workspace_file",
        "parameters": {"path": ".env"},
    }
    outcome = controller.authorize_and_enqueue_task(conn, "Delete .env", task_dict)

    assert outcome["status"] == "REJECTED"
    assert outcome["decision"] == "DENIED"
    assert outcome["policy_rule"] == "RULE_03_PROTECTED_PATH_DEFENSE"
    assert outcome["task_id"] is None
    assert cur.executed == []


def test_worker_holds_unapproved_mandatory_approval_task(monkeypatch):
    """Worker must NOT execute delete_workspace_file if no approval_token is present."""
    delete_called = []
    monkeypatch.setattr(
        swarm_worker._worker_fs,
        "delete_workspace_file",
        lambda path: delete_called.append(path),
    )

    status, outcome_json = swarm_worker.execute_task({
        "id": 77,
        "task_payload": {
            "target_node": "amara",
            "action": "delete_workspace_file",
            "parameters": {"path": "docs/temp.md"},
        },
    })

    assert status == "AWAITING_APPROVAL"
    assert delete_called == []
    data = json.loads(outcome_json)
    assert data["status"] == "AWAITING_APPROVAL"
    assert data["approval_ticket"]["task_id"] == "77"
    assert data["approval_ticket"]["tool_name"] == "delete_workspace_file"


# ──────────────────────────────────────────────────────────────────────────────
# 2. P0/P2: Single-Use Approval Token Validation, Expiry, Binding & Replay
# ──────────────────────────────────────────────────────────────────────────────

def test_worker_executes_only_with_valid_bound_approval_token_and_blocks_replay(monkeypatch):
    """Valid single-use token executes once; replay is rejected."""
    deleted = []
    monkeypatch.setattr(
        swarm_worker._worker_fs,
        "delete_workspace_file",
        lambda path: (deleted.append(path) or {"status": "SUCCESS", "deleted_path": path}),
    )

    params = {"path": "docs/temp.md"}
    ticket = swarm_worker._worker_approval.generate_token(
        task_id="88",
        agent_id=swarm_worker.AGENT_ID,
        tool_name="delete_workspace_file",
        arguments=params,
    )

    task_row = {
        "id": 88,
        "task_payload": {
            "target_node": "qwen_coder",
            "action": "delete_workspace_file",
            "parameters": params,
            "approval_ticket": ticket.to_dict(),
            "approval_token": ticket.token,
        },
    }

    # 1. First execution with valid token succeeds
    status1, outcome1 = swarm_worker.execute_task(task_row)
    assert status1 == "COMPLETED"
    assert deleted == ["docs/temp.md"]
    assert json.loads(outcome1)["status"] == "SUCCESS"

    # 2. Replay attempt with the same token MUST FAIL without calling actuator
    status2, outcome2 = swarm_worker.execute_task(task_row)
    assert status2 == "FAILED"
    assert "Replay attack detected" in outcome2
    assert len(deleted) == 1


def test_worker_rejects_expired_tampered_and_mismatched_tokens(monkeypatch):
    """Expired tokens, payload tampering, and task_id mismatches must be rejected."""
    deleted = []
    monkeypatch.setattr(
        swarm_worker._worker_fs,
        "delete_workspace_file",
        lambda path: deleted.append(path),
    )

    params = {"path": "docs/safe_to_remove.md"}
    ticket = swarm_worker._worker_approval.generate_token(
        task_id="90",
        agent_id=swarm_worker.AGENT_ID,
        tool_name="delete_workspace_file",
        arguments=params,
    )

    # A. Task ID mismatch (ticket for 90 used on task 91)
    status_id, outcome_id = swarm_worker.execute_task({
        "id": 91,
        "task_payload": {
            "target_node": "amara",
            "action": "delete_workspace_file",
            "parameters": params,
            "approval_ticket": ticket.to_dict(),
            "approval_token": ticket.token,
        },
    })
    assert status_id == "FAILED"
    assert "Task ID mismatch" in outcome_id

    # B. Payload tampering (approved for safe_to_remove.md, tampered to critical.py)
    status_tamper, outcome_tamper = swarm_worker.execute_task({
        "id": 90,
        "task_payload": {
            "target_node": "amara",
            "action": "delete_workspace_file",
            "parameters": {"path": "src/critical.py"},
            "approval_ticket": ticket.to_dict(),
            "approval_token": ticket.token,
        },
    })
    assert status_tamper == "FAILED"
    assert "Payload tampering detected" in outcome_tamper

    # C. Expired token
    expired_dict = {**ticket.to_dict(), "expires_at": time.time() - 10.0}
    status_exp, outcome_exp = swarm_worker.execute_task({
        "id": 90,
        "task_payload": {
            "target_node": "amara",
            "action": "delete_workspace_file",
            "parameters": params,
            "approval_ticket": expired_dict,
            "approval_token": ticket.token,
        },
    })
    assert status_exp == "FAILED"
    assert "Approval token expired" in outcome_exp
    assert deleted == []


# ──────────────────────────────────────────────────────────────────────────────
# 3. P1: Constrained LLM Tool Schemas in controller.py
# ──────────────────────────────────────────────────────────────────────────────

def test_constrained_schema_accepts_valid_tools_and_rejects_hallucinations():
    valid_json = json.dumps([
        {
            "target_node": "qwen_coder",
            "action": "read_workspace_file",
            "parameters": {"path": "README.md"},
        },
        {
            "target_node": "athena",
            "action": "ask_athena",
            "parameters": {"question": "What is the invariant gate?"},
        },
    ])
    parsed = controller.parse_and_validate_tasks(valid_json)
    assert len(parsed) == 2
    assert parsed[0]["target_node"] == "qwen_coder"
    assert parsed[0]["action"] == "read_workspace_file"

    # Hallucinated free-text action must be rejected by Pydantic schema gate
    hallucinated_json = json.dumps([
        {
            "target_node": "amara",
            "action": "refactor_entire_codebase_and_push_to_main",
            "parameters": {},
        }
    ])
    assert controller.parse_and_validate_tasks(hallucinated_json) == []


# ──────────────────────────────────────────────────────────────────────────────
# 4. P2: Human Review Workflow (APPROVE -> PENDING, REJECT -> CANCELLED)
# ──────────────────────────────────────────────────────────────────────────────

def test_human_review_approve_and_reject_workflow(monkeypatch):
    monkeypatch.setattr(swarm_worker, "checkpoint_task", lambda tid: None)

    params = {"path": "scratch/old.log"}
    ticket = swarm_worker._worker_approval.generate_token(
        task_id="301",
        agent_id=swarm_worker.AGENT_ID,
        tool_name="delete_workspace_file",
        arguments=params,
    )
    held_row = {
        "id": 301,
        "status": "AWAITING_APPROVAL",
        "task_payload": {
            "target_node": "qwen_coder",
            "action": "delete_workspace_file",
            "parameters": params,
            "approval_ticket": ticket.to_dict(),
        },
    }

    # 1. Forged token on approve_held_task must raise ApprovalError
    cur_bad = _MockCursor(fetch_rows=[held_row])
    conn_bad = _MockConn(cur_bad)
    monkeypatch.setattr(swarm_worker, "get_db", lambda: conn_bad)
    with pytest.raises(ApprovalError, match="Invalid approval token signature"):
        swarm_worker.approve_held_task(301, "QFAT-00000000-forgedsignature")

    # 2. Valid token transitions task to PENDING with approval_token attached
    cur_ok = _MockCursor(fetch_rows=[held_row])
    conn_ok = _MockConn(cur_ok)
    monkeypatch.setattr(swarm_worker, "get_db", lambda: conn_ok)
    res_approve = swarm_worker.approve_held_task(301, ticket.token)
    assert res_approve["status"] == "PENDING"
    assert conn_ok.committed is True
    update_sql, update_params = cur_ok.executed[1]
    assert "SET status = 'PENDING'" in update_sql
    assert json.loads(update_params[0])["approval_token"] == ticket.token

    # 3. Reject held task transitions status to CANCELLED
    cur_rej = _MockCursor(fetch_rows=[held_row])
    conn_rej = _MockConn(cur_rej)
    monkeypatch.setattr(swarm_worker, "get_db", lambda: conn_rej)
    res_reject = swarm_worker.reject_held_task(301, reason="Operator denied file deletion")
    assert res_reject["status"] == "CANCELLED"
    assert conn_rej.committed is True
    rej_sql, rej_params = cur_rej.executed[1]
    assert "SET status = 'CANCELLED'" in rej_sql
    assert "Operator denied file deletion" in rej_params[0]


# ──────────────────────────────────────────────────────────────────────────────
# 5. P3: Live OPA Authorization Gate (Fail-Closed)
# ──────────────────────────────────────────────────────────────────────────────

def test_policy_engine_live_opa_fail_closed_and_allow():
    policy = PolicyEngine(opa_url="http://127.0.0.1:8181/v1/data/quantumflex/qsef/allow", enforce_opa=True)
    req = AuthorizationRequest(
        agent_id="swarm_worker_01",
        zone=ExecutionZone.DEVELOPER,
        tool_name="read_workspace_file",
        target_resource="README.md",
    )

    # A. OPA unreachable -> Fail closed (DENIED)
    with patch("urllib.request.urlopen", side_effect=OSError("Connection refused")):
        res_down = policy.authorize(req)
        assert res_down.decision == PolicyDecision.DENIED
        assert res_down.policy_rule == "RULE_06_OPA_FAIL_CLOSED"

    # B. OPA explicit deny -> DENIED
    mock_resp_deny = MagicMock()
    mock_resp_deny.status = 200
    mock_resp_deny.read.return_value = json.dumps({"result": {"allow": False, "reason": "Frozen window"}}).encode()
    mock_resp_deny.__enter__.return_value = mock_resp_deny
    with patch("urllib.request.urlopen", return_value=mock_resp_deny):
        res_deny = policy.authorize(req)
        assert res_deny.decision == PolicyDecision.DENIED
        assert res_deny.policy_rule == "RULE_06_OPA_POLICY_DENY"
        assert "Frozen window" in res_deny.reason

    # C. OPA allow -> Proceeds to local rule evaluation (PERMITTED)
    mock_resp_allow = MagicMock()
    mock_resp_allow.status = 200
    mock_resp_allow.read.return_value = json.dumps({"result": True}).encode()
    mock_resp_allow.__enter__.return_value = mock_resp_allow
    with patch("urllib.request.urlopen", return_value=mock_resp_allow):
        res_allow = policy.authorize(req)
        assert res_allow.decision == PolicyDecision.PERMITTED
        assert res_allow.policy_rule == "RULE_05_STANDARD_ALLOW"


# ──────────────────────────────────────────────────────────────────────────────
# 6. Git Commit Requires Both Human Approval AND Passing Tests
# ──────────────────────────────────────────────────────────────────────────────

def test_commit_isolated_worktree_requires_approval_and_passing_tests(monkeypatch):
    # 1. Without approval token, commit_isolated_worktree is held as AWAITING_APPROVAL
    status_hold, _ = swarm_worker.execute_task({
        "id": 401,
        "task_payload": {
            "target_node": "qwen_coder",
            "action": "commit_isolated_worktree",
            "parameters": {"commit_message": "feat: add validation"},
        },
    })
    assert status_hold == "AWAITING_APPROVAL"

    # 2. With valid approval token, commit_worktree aborts if pre-commit tests fail
    params = {"commit_message": "feat: add validation"}
    ticket = swarm_worker._worker_approval.generate_token(
        task_id="401",
        agent_id=swarm_worker.AGENT_ID,
        tool_name="commit_isolated_worktree",
        arguments=params,
    )

    tmp_dir = Path(tempfile.mkdtemp(prefix="qsef_wt_test_"))
    try:
        wt_dir = tmp_dir / ".worktrees" / "qf-agent-401"
        wt_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(swarm_worker._worker_tx, "worktrees_root", tmp_dir / ".worktrees")
        monkeypatch.setattr(
            swarm_worker._worker_tx,
            "run_isolated_tests",
            lambda task_id, test_command=None: {"status": "FAILED", "exit_code": 1},
        )

        status_fail, outcome_fail = swarm_worker.execute_task({
            "id": 401,
            "task_payload": {
                "target_node": "qwen_coder",
                "action": "commit_isolated_worktree",
                "parameters": params,
                "approval_ticket": ticket.to_dict(),
                "approval_token": ticket.token,
            },
        })
        assert status_fail == "FAILED"
        assert "Pre-commit test validation failed" in outcome_fail
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
