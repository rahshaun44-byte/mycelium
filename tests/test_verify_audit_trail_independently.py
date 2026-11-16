"""Unit and Integration Tests for Clean-Room Independent Audit Trail Verifier.

Tests that the verifier:
1. Validates genuine 9-step payment-to-settlement audit trails from clean-room state.
2. Fails closed when any step evidence is modified or tampered with.
3. Fails closed when any record is reordered, missing, or injected.
4. Fails closed when prev_hash linking is broken.
5. Fails closed when genesis does not root in 64 zeros.
6. Fails closed when expected terminal tip differs from calculated tip.
7. Fails closed on truncated audit logs.
8. Operates strictly read-only and never modifies the audit source file.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
import pytest

from scripts.verify_audit_trail_independently import (
    GENESIS_PREV_HASH,
    load_audit_file,
    verify_audit_chain_records,
)
from tests.test_e2e_payment_to_settlement_lifecycle import run_complete_9_step_lifecycle


@pytest.fixture
def genuine_audit_records(tmp_path: Path) -> list[dict]:
    res = run_complete_9_step_lifecycle(tmp_path)
    return res["audit_chain"]


def test_independent_verifier_accepts_genuine_chain(genuine_audit_records: list[dict], tmp_path: Path) -> None:
    expected_tip = genuine_audit_records[-1]["entry_hash"]
    report = verify_audit_chain_records(
        records=genuine_audit_records,
        expected_terminal_hash=expected_tip,
        enforce_full_lifecycle=True,
    )
    assert report.verified is True
    assert report.total_records == 9
    assert report.genesis_valid is True
    assert report.chain_continuity_valid is True
    assert report.hash_integrity_valid is True
    assert report.terminal_hash_matched is True
    assert report.terminal_hash == expected_tip
    assert len(report.failure_details) == 0


def test_independent_verifier_rejects_evidence_tampering(genuine_audit_records: list[dict]) -> None:
    tampered_records = copy.deepcopy(genuine_audit_records)
    # Tamper with step 5 escrow balance
    tampered_records[4]["evidence"]["escrow_deposit_micro_usdc"] = 999_999

    report = verify_audit_chain_records(tampered_records)
    assert report.verified is False
    assert report.hash_integrity_valid is False
    assert any("Step 5 (USDC_ESCROW_FUNDED) hash mismatch" in f for f in report.failure_details)


def test_independent_verifier_rejects_step_reordering(genuine_audit_records: list[dict]) -> None:
    tampered_records = copy.deepcopy(genuine_audit_records)
    # Swap step 2 and step 3
    tampered_records[1], tampered_records[2] = tampered_records[2], tampered_records[1]

    report = verify_audit_chain_records(tampered_records)
    assert report.verified is False
    assert report.chain_continuity_valid is False
    assert any("breaks chain" in f or "expected strictly sequential" in f for f in report.failure_details)


def test_independent_verifier_rejects_broken_genesis(genuine_audit_records: list[dict]) -> None:
    tampered_records = copy.deepcopy(genuine_audit_records)
    tampered_records[0]["prev_hash"] = "1" * 64

    report = verify_audit_chain_records(tampered_records)
    assert report.verified is False
    assert report.genesis_valid is False
    assert any("does not equal genesis zero root" in f for f in report.failure_details)


def test_independent_verifier_rejects_unexpected_terminal_hash(genuine_audit_records: list[dict]) -> None:
    report = verify_audit_chain_records(
        records=genuine_audit_records,
        expected_terminal_hash="0" * 64,
    )
    assert report.verified is False
    assert report.terminal_hash_matched is False
    assert any("Terminal hash mismatch" in f for f in report.failure_details)


def test_independent_verifier_rejects_truncated_log(genuine_audit_records: list[dict]) -> None:
    # Truncate at step 6
    truncated = copy.deepcopy(genuine_audit_records[:6])
    report = verify_audit_chain_records(truncated, enforce_full_lifecycle=True)
    assert report.verified is False
    assert report.lifecycle_completeness_valid is False
    assert "USDC_TRANSFERRED_AND_RECONCILED" in report.missing_lifecycle_steps
    assert "COMPLETE_AUDIT_TRAIL_SEALED" in report.missing_lifecycle_steps


def test_independent_verifier_file_loader_read_only(genuine_audit_records: list[dict], tmp_path: Path) -> None:
    log_file = tmp_path / "audit_chain.json"
    with open(log_file, "w", encoding="utf-8") as f:
        json.dump(genuine_audit_records, f, indent=2)

    initial_stat = log_file.stat()
    initial_content = log_file.read_text(encoding="utf-8")

    loaded = load_audit_file(log_file)
    assert len(loaded) == 9

    # Verify file was strictly unmodified
    final_content = log_file.read_text(encoding="utf-8")
    assert initial_content == final_content
    assert initial_stat.st_mtime == log_file.stat().st_mtime
