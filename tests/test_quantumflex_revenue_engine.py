"""Unit and acceptance tests for QuantumFlex $500,000 Revenue Mission (QF-REVENUE-500K-001)."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import List, Tuple

import pytest

from src.quantumflex_revenue_engine import (
    CHANNEL_TARGETS_CENTS,
    DuplicateOrFraudulentPaymentError,
    FinancialSafetyViolationError,
    QuantumFlexRevenueEngine,
    REVENUE_OBJECTIVE_CENTS,
    REVENUE_OBJECTIVE_USD,
    RevenueChannel,
    RevenueStage,
    STAGE_MILESTONES_USD,
    VerifiedPaymentReceipt,
    compute_receipt_verification_signature,
)


def test_initial_state_and_500k_objective(tmp_path: Path) -> None:
    """Acceptance Criteria 1-5:
    - Primary revenue objective is $500,000.00
    - Verified revenue starts at $0.00 unless backed by real payment receipts
    - Remaining target reads $500,000.00
    - All 5 commercial revenue channels exist and sum to $500,000.00
    - All 6 stage milestones ($1K, $10K, $50K, $100K, $250K, $500K) are defined
    """
    engine = QuantumFlexRevenueEngine(db_path=tmp_path / "rev_500k.db")
    st = engine.get_financial_hq_status()

    assert st.revenue_objective_usd == 500_000.00
    assert st.verified_revenue_usd == 0.00
    assert st.remaining_target_usd == 500_000.00
    assert st.target_completion_pct == 0.00
    assert st.customers_count == 0
    assert st.active_subscriptions_count == 0
    assert st.verified_transactions_count == 0
    assert st.monthly_recurring_revenue_usd == 0.00
    assert st.operating_expenses_usd == 0.00
    assert st.net_operating_profit_usd == 0.00
    assert st.operating_stage == "STAGE_1_READ_ONLY"
    assert st.autonomous_withdrawals == "DISABLED"
    assert st.live_settlement == "LOCKED"

    # 5 commercial channels sum to $500,000.00
    assert len(st.channels) == 5
    total_channel_targets_cents = sum(CHANNEL_TARGETS_CENTS.values())
    assert total_channel_targets_cents == REVENUE_OBJECTIVE_CENTS
    assert round(sum(ch["target_usd"] for ch in st.channels.values()), 2) == REVENUE_OBJECTIVE_USD

    # 6 stage milestones
    assert [m[1] for m in STAGE_MILESTONES_USD] == [
        1_000.00,
        10_000.00,
        50_000.00,
        100_000.00,
        250_000.00,
        500_000.00,
    ]


def test_ascii_financial_hq_box_rendering(tmp_path: Path) -> None:
    """Acceptance Criteria 7: AMARA dashboard displays the exact QUANTUMFLEX FINANCIAL HQ box."""
    engine = QuantumFlexRevenueEngine(db_path=tmp_path / "rev_ascii.db")
    box = engine.render_financial_hq_ascii()

    expected_lines = [
        "╔══════════════════════════════════════╗",
        "║       QUANTUMFLEX FINANCIAL HQ       ║",
        "╠══════════════════════════════════════╣",
        "║ REVENUE OBJECTIVE       $500,000.00  ║",
        "║ VERIFIED REVENUE              $0.00  ║",
        "║ REMAINING TARGET        $500,000.00  ║",
        "║ TARGET COMPLETION             0.00%  ║",
        "╠══════════════════════════════════════╣",
        "║ CUSTOMERS                         0  ║",
        "║ ACTIVE SUBSCRIPTIONS              0  ║",
        "║ VERIFIED TRANSACTIONS             0  ║",
        "║ MONTHLY RECURRING REVENUE     $0.00  ║",
        "║ OPERATING EXPENSES            $0.00  ║",
        "║ NET OPERATING PROFIT          $0.00  ║",
        "╠══════════════════════════════════════╣",
        "║ OPERATING STAGE: STAGE_1_READ_ONLY   ║",
        "║ AUTONOMOUS WITHDRAWALS: DISABLED     ║",
        "║ LIVE SETTLEMENT: LOCKED              ║",
        "╚══════════════════════════════════════╝",
    ]
    assert box.splitlines() == expected_lines
    for line in box.splitlines():
        assert len(line) == 40


def test_service_discovery_metering_and_dynamic_pricing(tmp_path: Path) -> None:
    """Acceptance Criteria 5: Autonomous service discovery, dynamic pricing, and API usage metering."""
    engine = QuantumFlexRevenueEngine(db_path=tmp_path / "rev_services.db")

    all_services = engine.discover_services()
    assert len(all_services) >= 5
    rag_services = engine.discover_services(RevenueChannel.ENTERPRISE_COGNITIVE_RAG_SERVICES)
    assert len(rag_services) == 1
    assert rag_services[0].service_id == "svc_enterprise_rag"

    # Base $299.00 (29900 cents) + 100 units * 100 cents ($100.00) = 39900 cents
    # With 1.5x SLA multiplier = 59850 cents, 10% annual commitment discount = 53865 cents
    price_cents = engine.calculate_dynamic_price_cents(
        "svc_enterprise_rag",
        usage_units=100,
        sla_tier_multiplier=1.5,
        annual_commitment_discount_pct=10.0,
    )
    assert price_cents == 53_865

    engine.register_customer("cus_001", "enterprise@acme.io", "Acme Security", "Acme Corp")
    engine.activate_subscription("sub_001", "cus_001", "svc_enterprise_rag")
    total_units = engine.record_api_usage("usg_001", "cus_001", "svc_enterprise_rag", 40)
    total_units = engine.record_api_usage("usg_002", "cus_001", "svc_enterprise_rag", 60)
    assert total_units == 100

    st = engine.get_financial_hq_status()
    assert st.customers_count == 1
    assert st.active_subscriptions_count == 1
    assert st.monthly_recurring_revenue_usd == 299.00
    # Unpaid subscription does NOT inflate verified_revenue_usd!
    assert st.verified_revenue_usd == 0.00


def test_verified_payment_reconciliation_and_profit_accounting(tmp_path: Path) -> None:
    """Acceptance Criteria 4, 6, 8, 9:
    - Open invoices do not count as verified revenue
    - Independently verified payment receipts reconcile open invoices and advance stage
    - Operating expenses are deducted to compute net operating profit
    - Immutable verified_transactions trigger blocks modification/deletion
    """
    notifications: List[Tuple[str, List[str], str]] = []

    def hook(title: str, lines: List[str], severity: str) -> None:
        notifications.append((title, lines, severity))

    engine = QuantumFlexRevenueEngine(
        db_path=tmp_path / "rev_reconcile.db",
        notification_hook=hook,
    )
    engine.register_customer("cus_verif_1", "ciso@vaultprotocol.org", "Vault Protocol")

    # Create a $2,500.00 formal verification invoice
    engine.create_invoice(
        invoice_id="inv_fv_001",
        customer_id="cus_verif_1",
        channel=RevenueChannel.INDEPENDENT_VERIFICATION_SERVICES,
        amount_cents=250_000,
        service_id="svc_formal_verification",
        description="Halmos + F* + Z3 Formal Verification Audit",
    )

    # Still $0.00 verified revenue while OPEN
    assert engine.get_financial_hq_status().verified_revenue_usd == 0.00

    # Cannot mark paid without a receipt
    with pytest.raises(FinancialSafetyViolationError):
        engine.verify_and_record_payment(None)

    sig = compute_receipt_verification_signature(
        receipt_id="rcpt_fv_001",
        invoice_id="inv_fv_001",
        customer_id="cus_verif_1",
        channel=RevenueChannel.INDEPENDENT_VERIFICATION_SERVICES,
        amount_cents=250_000,
        currency="usd",
        provider="stripe_live",
        external_reference="ch_live_fv_001",
    )
    receipt = VerifiedPaymentReceipt(
        receipt_id="rcpt_fv_001",
        invoice_id="inv_fv_001",
        customer_id="cus_verif_1",
        channel=RevenueChannel.INDEPENDENT_VERIFICATION_SERVICES,
        amount_cents=250_000,
        currency="usd",
        provider="stripe_live",
        external_reference="ch_live_fv_001",
        verification_signature=sig,
        verified_at=time.time(),
    )
    res = engine.verify_and_record_payment(receipt)
    assert res["verified_amount_usd"] == 2_500.00
    assert res["verified_revenue_total_usd"] == 2_500.00
    assert res["remaining_target_usd"] == 497_500.00
    assert len(notifications) == 1
    assert notifications[0][2] == "OK"

    # Record $150.00 operating expense
    engine.record_operating_expense(
        expense_id="exp_001",
        category="INFRASTRUCTURE",
        description="Dedicated electricity & bandwidth reserve",
        amount_cents=15_000,
    )

    st = engine.get_financial_hq_status()
    assert st.verified_revenue_usd == 2_500.00
    assert st.remaining_target_usd == 497_500.00
    assert st.target_completion_pct == 0.50
    assert st.current_stage == RevenueStage.STAGE_1_1K.value
    assert st.next_milestone_label == "Stage 2"
    assert st.next_milestone_usd == 10_000.00
    assert st.operating_expenses_usd == 150.00
    assert st.net_operating_profit_usd == 2_350.00
    assert st.verified_transactions_count == 1
    assert (
        st.channels[RevenueChannel.INDEPENDENT_VERIFICATION_SERVICES.value]["verified_revenue_usd"]
        == 2_500.00
    )

    # Verify historical payment record cannot be modified or deleted in SQLite
    conn = sqlite3.connect(str(tmp_path / "rev_reconcile.db"))
    with pytest.raises(sqlite3.IntegrityError, match="FINANCIAL_SAFETY_VIOLATION"):
        conn.execute("UPDATE verified_transactions SET amount_cents = 99999999 WHERE receipt_id = 'rcpt_fv_001'")
    with pytest.raises(sqlite3.IntegrityError, match="FINANCIAL_SAFETY_VIOLATION"):
        conn.execute("DELETE FROM verified_transactions WHERE receipt_id = 'rcpt_fv_001'")
    conn.close()


def test_fraud_duplicate_protection_and_fail_closed_safety(tmp_path: Path) -> None:
    """Acceptance Criteria 6, 8, 9, 10:
    - Fraudulent signatures, tampered amounts, and duplicate payment replays are blocked and logged
    - Autonomous withdrawals and live settlement signing are hard-locked
    """
    engine = QuantumFlexRevenueEngine(db_path=tmp_path / "rev_fraud.db")
    engine.register_customer("cus_sec_1", "sec@dao.xyz", "DAO Security")
    engine.create_invoice(
        invoice_id="inv_sec_001",
        customer_id="cus_sec_1",
        channel=RevenueChannel.INFRASTRUCTURE_MONITORING,
        amount_cents=14_900,
    )

    # 1. Forged signature -> blocked
    bad_receipt = VerifiedPaymentReceipt(
        receipt_id="rcpt_bad_1",
        invoice_id="inv_sec_001",
        customer_id="cus_sec_1",
        channel=RevenueChannel.INFRASTRUCTURE_MONITORING,
        amount_cents=14_900,
        currency="usd",
        provider="stripe_live",
        external_reference="ch_bad_001",
        verification_signature="0" * 64,
        verified_at=time.time(),
    )
    with pytest.raises(DuplicateOrFraudulentPaymentError):
        engine.verify_and_record_payment(bad_receipt)

    # 2. Valid signature but mismatched amount -> blocked
    tampered_sig = compute_receipt_verification_signature(
        receipt_id="rcpt_tamper_1",
        invoice_id="inv_sec_001",
        customer_id="cus_sec_1",
        channel=RevenueChannel.INFRASTRUCTURE_MONITORING,
        amount_cents=50_000_000,
        currency="usd",
        provider="stripe_live",
        external_reference="ch_tamper_001",
    )
    tampered_receipt = VerifiedPaymentReceipt(
        receipt_id="rcpt_tamper_1",
        invoice_id="inv_sec_001",
        customer_id="cus_sec_1",
        channel=RevenueChannel.INFRASTRUCTURE_MONITORING,
        amount_cents=50_000_000,
        currency="usd",
        provider="stripe_live",
        external_reference="ch_tamper_001",
        verification_signature=tampered_sig,
        verified_at=time.time(),
    )
    with pytest.raises(DuplicateOrFraudulentPaymentError):
        engine.verify_and_record_payment(tampered_receipt)

    # 3. Valid receipt succeeds once, replay fails
    good_sig = compute_receipt_verification_signature(
        receipt_id="rcpt_good_1",
        invoice_id="inv_sec_001",
        customer_id="cus_sec_1",
        channel=RevenueChannel.INFRASTRUCTURE_MONITORING,
        amount_cents=14_900,
        currency="usd",
        provider="stripe_live",
        external_reference="ch_good_001",
    )
    good_receipt = VerifiedPaymentReceipt(
        receipt_id="rcpt_good_1",
        invoice_id="inv_sec_001",
        customer_id="cus_sec_1",
        channel=RevenueChannel.INFRASTRUCTURE_MONITORING,
        amount_cents=14_900,
        currency="usd",
        provider="stripe_live",
        external_reference="ch_good_001",
        verification_signature=good_sig,
        verified_at=time.time(),
    )
    engine.verify_and_record_payment(good_receipt)

    # Replay same payment -> blocked
    with pytest.raises(DuplicateOrFraudulentPaymentError):
        engine.verify_and_record_payment(good_receipt)

    st = engine.get_financial_hq_status()
    assert st.verified_revenue_usd == 149.00
    assert st.fraud_blocks_count == 3

    # 4. Fail-closed autonomous withdrawal & live settlement gates
    with pytest.raises(FinancialSafetyViolationError, match="QF_FINANCIAL_FREEZE_HARD_STOP"):
        engine.request_autonomous_withdrawal(100, "0xdeadbeef")
    with pytest.raises(FinancialSafetyViolationError, match="QF_FINANCIAL_FREEZE_HARD_STOP"):
        engine.request_live_settlement_signature({"tx": "0x1234"})
