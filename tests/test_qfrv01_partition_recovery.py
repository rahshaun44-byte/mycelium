"""
QFRV-01: Distributed Partition and Recovery Verification
========================================================
Validates QuantumFlex resilience across simulated partitions between
`qfx-yoga` (master), `g6pro` (inference/Kafka worker), and `pixel-11-pro-1` (authority):
  Test A — Node partition: local ops continue, privileged mutations fail closed.
  Test B — Durable local telemetry spooling, crash-safe replay, & deduplication.
  Test C — Circuit-breaker transitions: CLOSED -> OPEN -> HALF_OPEN -> OPEN / CLOSED.
  Test D — State integrity & reconciliation: no replay of single-use grants, intact audit chain, tamper detection.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from mcp_layer.circuit_breaker import (
    AgentCircuitBreaker,
    BreakerConfig,
    BreakerState,
    CircuitBreakerOpenError,
)
from mcp_layer.dispatcher import MCPToolDispatcher
from mcp_layer.security.approval_manager import ApprovalError, ApprovalManager
from mcp_layer.security.audit_logger import AuditLogger
from scripts import qf_kafka_telemetry_forwarder as fwd


class _FakeFuture:
    def __init__(self, should_fail: bool = False) -> None:
        self._should_fail = should_fail

    def get(self, timeout: float = 3.0) -> None:
        if self._should_fail:
            raise TimeoutError("simulated g6pro partition mid-replay")


class _FakeKafkaProducer:
    def __init__(self, fail_after: int | None = None) -> None:
        self.sent: list[dict] = []
        self.fail_after = fail_after

    def send(self, topic: str, payload: dict) -> _FakeFuture:
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            return _FakeFuture(should_fail=True)
        self.sent.append(payload)
        return _FakeFuture(should_fail=False)


def test_qfrv01_a_partitioned_node_never_overrides_authority(tmp_path: Path) -> None:
    """Test A: When pixel-11-pro-1 & g6pro are partitioned, qfx-yoga continues local reads/spooling but fails closed on mutations."""
    approvals = ApprovalManager(
        token_lifetime_sec=60.0,
        hmac_secret=b"qfrv01-secret-32-bytes-000000000",
        nonce_ledger_path=tmp_path / "nonces.json",
    )
    audit = AuditLogger(ledger_path=tmp_path / "qfrv01_a.ledger")

    # Local read succeeds on qfx-yoga while partitioned
    audit.log_event("qfx-yoga", "part-1", "read_workspace_file", "OBSERVER", "PERMITTED", {"path": "README.md"}, result_status="LOCAL_OK")

    # Attempted privileged mutation while pixel-11-pro-1 authority is unreachable (no valid ticket) must fail closed
    with pytest.raises(ApprovalError):
        # Empty/invalid ticket cannot authorize
        bad_ticket = approvals.generate_token("other-task", "qfx-yoga", "delete_workspace_file", {"path": "a.txt"})
        approvals.verify_and_consume(
            ticket=bad_ticket,
            task_id="part-mutation",
            agent_id="qfx-yoga",
            tool_name="delete_workspace_file",
            arguments={"path": "docs/prod.md"},
        )
    audit.log_event("qfx-yoga", "part-mutation", "delete_workspace_file", "DEVELOPER", "DENIED", {"path": "docs/prod.md"}, result_status="PARTITION_FAIL_CLOSED")

    ok, count, _ = audit.verify_chain_integrity()
    assert ok and count == 2


def test_qfrv01_b_durable_spooling_partial_failure_and_deduplication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test B: Telemetry spools durably to disk, preserves sequence on partial replay failure, and deduplicates."""
    spool_dir = tmp_path / "spool"
    spool_file = spool_dir / "telemetry_spool.jsonl"
    monkeypatch.setattr(fwd, "SPOOL_DIR", spool_dir)
    monkeypatch.setattr(fwd, "SPOOL_FILE", spool_file)

    # Generate 5 ordered events while g6pro/Kafka is partitioned
    for seq in range(1, 6):
        fwd._spool_locally({"event_id": f"evt-{seq}", "sequence_id": seq, "source": "qfx-yoga"})
    # Inject 1 duplicate event_id to verify idempotent deduplication
    fwd._spool_locally({"event_id": "evt-3", "sequence_id": 3, "source": "qfx-yoga"})

    assert len(spool_file.read_text(encoding="utf-8").splitlines()) == 6

    # Simulate partial replay failure after 2 events (mid-recovery flap)
    seen: set[str] = set()
    flapping_producer = _FakeKafkaProducer(fail_after=2)
    replayed_1, dupes_1 = fwd.replay_spool(flapping_producer, "qf-telemetry", spool_file, seen)
    assert replayed_1 == 2
    assert dupes_1 == 0
    assert [e["sequence_id"] for e in flapping_producer.sent] == [1, 2]
    # Remaining 4 lines (evt-3, evt-4, evt-5, dup evt-3) must still be on disk
    assert len(spool_file.read_text(encoding="utf-8").splitlines()) == 4

    # Full recovery: replay remaining events and deduplicate evt-3
    healthy_producer = _FakeKafkaProducer()
    replayed_2, dupes_2 = fwd.replay_spool(healthy_producer, "qf-telemetry", spool_file, seen)
    assert replayed_2 == 3
    assert dupes_2 == 1
    assert [e["sequence_id"] for e in healthy_producer.sent] == [3, 4, 5]
    # Spool file is now empty
    assert spool_file.read_text(encoding="utf-8") == ""


def test_qfrv01_c_circuit_breaker_partition_and_recovery_lifecycle(tmp_path: Path) -> None:
    """Test C: Breaker trips CLOSED->OPEN on g6pro failures, blocks traffic, rejects failed HALF_OPEN probe, then recovers."""
    breaker = AgentCircuitBreaker(
        BreakerConfig(
            failure_threshold=2,
            cooldown_seconds=0.1,
            half_open_max_calls=1,
        )
    )
    dispatcher = MCPToolDispatcher(breaker=breaker)
    g6pro_up = False
    probe_should_succeed = False

    def call_g6pro(seq: int) -> dict:
        if not g6pro_up:
            raise ConnectionError("g6pro partitioned")
        if not probe_should_succeed:
            raise ConnectionError("g6pro still unhealthy")
        return {"seq": seq, "node": "g6pro"}

    dispatcher.register_tool("g6pro_infer", call_g6pro)

    # 2 failures -> OPEN
    for i in range(2):
        with pytest.raises(ConnectionError):
            dispatcher.dispatch_sync("qfx-yoga", "g6pro_infer", {"seq": i})

    with pytest.raises(CircuitBreakerOpenError):
        dispatcher.dispatch_sync("qfx-yoga", "g6pro_infer", {"seq": 99})

    # Wait cooldown -> HALF_OPEN probe fails -> immediately reopens OPEN
    time.sleep(0.15)
    g6pro_up = True
    with pytest.raises(ConnectionError):
        dispatcher.dispatch_sync("qfx-yoga", "g6pro_infer", {"seq": 100})

    # Failed HALF_OPEN probe must immediately reopen OPEN (next call blocked)
    with pytest.raises(CircuitBreakerOpenError):
        dispatcher.dispatch_sync("qfx-yoga", "g6pro_infer", {"seq": 1001})

    # Wait cooldown -> HALF_OPEN probe succeeds -> CLOSED (subsequent call also succeeds)
    time.sleep(0.15)
    probe_should_succeed = True
    ok = dispatcher.dispatch_sync("qfx-yoga", "g6pro_infer", {"seq": 101})
    assert ok["status"] == "OK"
    ok2 = dispatcher.dispatch_sync("qfx-yoga", "g6pro_infer", {"seq": 102})
    assert ok2["status"] == "OK"


def test_qfrv01_d_reconciliation_prevents_grant_replay_and_detects_conflict(tmp_path: Path) -> None:
    """Test D: Single-use grants cannot replay after reconnection; audit chain remains intact and detects tampering."""
    approvals = ApprovalManager(
        token_lifetime_sec=120.0,
        hmac_secret=b"qfrv01-secret-32-bytes-000000000",
        nonce_ledger_path=tmp_path / "nonces.json",
    )
    audit = AuditLogger(ledger_path=tmp_path / "qfrv01_d.ledger")
    args = {"path": "docs/reconciled.md"}

    ticket = approvals.generate_token("rec-1", "qfx-yoga", "delete_workspace_file", args)
    assert approvals.verify_and_consume(ticket, "rec-1", "qfx-yoga", "delete_workspace_file", args) is True
    audit.log_event("qfx-yoga", "rec-1", "delete_workspace_file", "DEVELOPER", "PERMITTED", args, approval_token=ticket.token, result_status="EXECUTED")

    # After partition heals, re-submitting the same grant must fail
    with pytest.raises(ApprovalError):
        approvals.verify_and_consume(ticket, "rec-1", "qfx-yoga", "delete_workspace_file", args)
    audit.log_event("qfx-yoga", "rec-1", "delete_workspace_file", "DEVELOPER", "DENIED", args, approval_token=ticket.token, result_status="REPLAY_BLOCKED")

    ok, count, _ = audit.verify_chain_integrity()
    assert ok and count == 2

    # Conflicting / tampered audit state is detected rather than silently accepted
    raw = audit.ledger_path.read_text(encoding="utf-8")
    audit.ledger_path.write_text(raw.replace("EXECUTED", "CONFLICT_OVERWRITE", 1), encoding="utf-8")
    ok_tamper, _, _ = audit.verify_chain_integrity()
    assert not ok_tamper
