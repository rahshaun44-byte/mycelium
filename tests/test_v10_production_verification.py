"""Unit and Integration Tests for QuantumFlex v1.0 Deliverables.

Tests:
1. Live financial reconciliation between SQLite ledger and on-chain contract state.
2. Authoritative hardware root CA verification against OEM profiles.
3. Disaster recovery, WAL corruption handling, and zero duplicate payout invariant.
"""

from pathlib import Path
import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519

from api_node.unified_cross_chain_ledger import (
    SettlementFinalityStatus,
    UnifiedCrossChainSettlementLedger,
)
from src.disaster_recovery_harness import DisasterRecoveryHarness
from src.hardware_root_authenticity import (
    AuthoritativeRootAuthenticityAuditor,
    HardwareSecurityClassification,
)
from src.live_financial_reconciliation import (
    LiveFinancialReconciliationAuditor,
    OnChainContractState,
    ReconciliationStatus,
)


def test_live_financial_reconciliation_solvent(tmp_path: Path):
    db_path = tmp_path / "recon_ledger.db"
    ledger = UnifiedCrossChainSettlementLedger(db_path=db_path)

    # 1. Register 2 settlements: one confirmed, one pending escrow
    ledger.register_or_get_intent(
        settlement_instruction_id="inst_001",
        original_payment_id="pay_001",
        idempotency_uuid_v8="018f0a00-0000-8000-8000-000000000001",
        destination_chain="arc-testnet-5042002",
        contract_address="0x1111111111111111111111111111111111111111",
        recipient_address="0x2222222222222222222222222222222222222222",
        amount_micro_usdc=500_000,
    )
    ledger.transition_finality("inst_001", SettlementFinalityStatus.REQUEST_SUBMITTED)
    ledger.transition_finality("inst_001", SettlementFinalityStatus.CONFIRMED, tx_hash="0xtx1", block_number=100)

    ledger.register_or_get_intent(
        settlement_instruction_id="inst_002",
        original_payment_id="pay_002",
        idempotency_uuid_v8="018f0a00-0000-8000-8000-000000000002",
        destination_chain="base-sepolia-84532",
        contract_address="0x3333333333333333333333333333333333333333",
        recipient_address="0x4444444444444444444444444444444444444444",
        amount_micro_usdc=300_000,
    )
    # inst_002 remains pending escrow (300k micro-USDC)

    # Deposits: 1,000,000 ($1.00)
    # Settled: 500,000 ($0.50)
    # Pending Escrow: 300,000 ($0.30)
    # Refunds: 100,000 ($0.10)
    # Remaining Customer Balance: 100,000 ($0.10)
    # Total Accounted = 500k + 300k + 100k + 100k = 1,000,000 (Exact match)

    auditor = LiveFinancialReconciliationAuditor(db_path)
    base_contract = OnChainContractState(
        chain_id="base-sepolia-84532",
        contract_address="0x3333333333333333333333333333333333333333",
        usdc_token_address="0xusdc",
        total_usdc_balance_micro=300_000,  # Holds enough to cover pending escrow
        total_recorded_deposits_micro=300_000,
        total_settled_payouts_micro=0,
        is_paused=False,
    )

    report = auditor.audit_global_solvency(
        total_ingested_deposits_micro=1_000_000,
        total_refunds_micro=100_000,
        customer_remaining_balances_micro=100_000,
        base_state=base_contract,
    )

    assert report.is_solvent is True
    assert report.status == ReconciliationStatus.SOLVENT_CONSERVED
    assert report.discrepancy_micro_usdc == 0
    assert report.total_settlements_micro_usdc == 500_000
    assert report.total_escrow_micro_usdc == 300_000


def test_live_financial_reconciliation_detects_discrepancy(tmp_path: Path):
    db_path = tmp_path / "recon_ledger_err.db"
    ledger = UnifiedCrossChainSettlementLedger(db_path=db_path)

    ledger.register_or_get_intent(
        settlement_instruction_id="inst_err",
        original_payment_id="pay_err",
        idempotency_uuid_v8="018f0a00-0000-8000-8000-000000000003",
        destination_chain="arc-testnet-5042002",
        contract_address="0x1111111111111111111111111111111111111111",
        recipient_address="0x2222222222222222222222222222222222222222",
        amount_micro_usdc=500_000,
    )
    ledger.transition_finality("inst_err", SettlementFinalityStatus.REQUEST_SUBMITTED)
    ledger.transition_finality("inst_err", SettlementFinalityStatus.CONFIRMED, tx_hash="0xtx1", block_number=100)

    # Claiming deposits are 400,000, but settlements alone are 500,000! Discrepancy!
    auditor = LiveFinancialReconciliationAuditor(db_path)
    report = auditor.audit_global_solvency(
        total_ingested_deposits_micro=400_000,
        total_refunds_micro=0,
        customer_remaining_balances_micro=0,
    )

    assert report.is_solvent is False
    assert report.status == ReconciliationStatus.RECONCILIATION_REQUIRED
    assert report.discrepancy_micro_usdc == 100_000  # 500k accounted - 400k deposited = +100k discrepancy


def test_authoritative_root_authenticity_auditor():
    auditor = AuthoritativeRootAuthenticityAuditor()

    # Valid Microsoft Pluton Profile
    valid, err, level = auditor.audit_root_anchor(
        key_id="MSFT_PLUTON_ROOT_CA_2026",
        spki_sha256="4a719d3b0e118c7e2b694a9a0f4886f4a56c3218de8f9361adbc49e917d05e21",
        claimed_hsm_family="TPM2_PLUTON",
    )
    assert valid is True
    assert err is None
    assert level == HardwareSecurityClassification.HARDWARE_PLUTON_TPM2

    # Valid Android StrongBox Profile
    valid_sb, _, level_sb = auditor.audit_root_anchor(
        key_id="GOOGLE_KEYMINT_STRONGBOX_ROOT_CA",
        spki_sha256="ba84370737904242157a708f2334f165917c910cb403637460e16b93ff059ec1",
        claimed_hsm_family="ANDROID_STRONGBOX",
    )
    assert valid_sb is True
    assert level_sb == HardwareSecurityClassification.STRONGBOX_DEDICATED_HARDWARE_HSM

    # Fraudulent SPKI Fingerprint
    invalid_spki, err_spki, _ = auditor.audit_root_anchor(
        key_id="MSFT_PLUTON_ROOT_CA_2026",
        spki_sha256="0xfakefingerprint" + "0" * 46,
        claimed_hsm_family="TPM2_PLUTON",
    )
    assert invalid_spki is False
    assert "SPKI fingerprint mismatch" in err_spki


def test_disaster_recovery_assert_zero_duplicate_payout(tmp_path: Path):
    db_path = tmp_path / "dr_ledger.db"
    ledger = UnifiedCrossChainSettlementLedger(db_path=db_path)

    DisasterRecoveryHarness.assert_zero_duplicate_payout_on_power_loss(
        ledger=ledger,
        instruction_id="inst_dr_001",
        original_payment_id="pay_dr_001",
        amount_micro_usdc=250_000,
    )
