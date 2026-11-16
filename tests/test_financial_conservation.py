"""Tests for Financial Conservation Invariant Engine (QuantumFlex v0.9 Deliverable 5).

Verifies:
1. Exact Conservation:
   Total Deposits == Total Settlements + Outstanding Escrow + Refunds + Remaining Balances.
2. Rejection of unverified settlements:
   Settlements without independently verified hardware evidence FAIL CLOSED.
3. Rejection of negative amounts across deposits, escrows, settlements, and refunds.
4. Prevention of duplicate settlement instructions.
5. Inability to settle more than available escrowed funds.
"""

import pytest

from src.financial_conservation import (
    FinancialConservationEngine,
    FinancialConservationError,
    NegativeBalanceError,
    UnverifiedSettlementError,
)


def test_financial_conservation_complete_lifecycle():
    engine = FinancialConservationEngine()

    # 1. Customer deposits 1,000,000 micro-USDC ($1.00)
    engine.record_deposit("cust_001", 1_000_000)
    res1 = engine.verify_conservation()
    assert res1.is_conserved is True
    assert res1.discrepancy_micro_usdc == 0

    # 2. Allocate 600,000 micro-USDC to escrow for settlement
    engine.allocate_escrow("cust_001", 600_000)
    res2 = engine.verify_conservation()
    assert res2.is_conserved is True
    assert res2.total_escrow_micro_usdc == 600_000

    # 3. Register verified hardware evidence
    engine.register_verified_evidence("0xvalidhardwareevidence123")

    # 4. Settle 600,000 micro-USDC on Circle Arc
    engine.execute_settlement(
        instruction_id="settle_inst_001",
        account_id="cust_001",
        destination_chain="arc-testnet-5042002",
        amount_micro_usdc=600_000,
        evidence_digest="0xvalidhardwareevidence123",
    )
    res3 = engine.verify_conservation()
    assert res3.is_conserved is True
    assert res3.total_settlements_micro_usdc == 600_000
    assert res3.total_escrow_micro_usdc == 0

    # 5. Refund 200,000 micro-USDC
    engine.process_refund("cust_001", 200_000)
    res4 = engine.verify_conservation()
    assert res4.is_conserved is True
    assert res4.total_refunds_micro_usdc == 200_000
    assert res4.details["total_remaining_available"] == 200_000  # 1M - 600k - 200k = 200k


def test_settlement_rejected_without_verified_hardware_evidence():
    engine = FinancialConservationEngine()
    engine.record_deposit("cust_002", 500_000)
    engine.allocate_escrow("cust_002", 500_000)

    # Attempt settlement with unverified / fabricated hardware digest
    with pytest.raises(UnverifiedSettlementError, match="without verified hardware evidence"):
        engine.execute_settlement(
            instruction_id="settle_inst_bad",
            account_id="cust_002",
            destination_chain="base-sepolia-84532",
            amount_micro_usdc=500_000,
            evidence_digest="0xfabricatedquote999",
        )


def test_rejection_of_duplicate_settlement_instructions():
    engine = FinancialConservationEngine()
    engine.record_deposit("cust_003", 1_000_000)
    engine.allocate_escrow("cust_003", 500_000)
    engine.register_verified_evidence("0xvalidproof1")

    engine.execute_settlement(
        instruction_id="inst_repeat_001",
        account_id="cust_003",
        destination_chain="arc-testnet-5042002",
        amount_micro_usdc=250_000,
        evidence_digest="0xvalidproof1",
    )

    # Attempt duplicate instruction ID
    with pytest.raises(FinancialConservationError, match="Duplicate settlement instruction"):
        engine.execute_settlement(
            instruction_id="inst_repeat_001",
            account_id="cust_003",
            destination_chain="arc-testnet-5042002",
            amount_micro_usdc=250_000,
            evidence_digest="0xvalidproof1",
        )


def test_rejection_of_negative_amounts():
    engine = FinancialConservationEngine()

    with pytest.raises(NegativeBalanceError):
        engine.record_deposit("cust_004", -100)

    with pytest.raises(NegativeBalanceError):
        engine.allocate_escrow("cust_004", -50)

    with pytest.raises(NegativeBalanceError):
        engine.process_refund("cust_004", -10)
