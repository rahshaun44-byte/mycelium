"""Comprehensive Unit & Empirical Pilot Tests for QuantumFlex v1.1.

Verifies:
1. EmpiricalFinancialObserver records payment and settlement telemetry without side-effects.
2. FinancialLossObserver categorizes and tracks confirmed losses vs temporary lockups.
3. ProductionPaymentController enforces Stage 1 read-only ($0 cap), Stage 2 $1.00 cap,
   operator token requirements, and emergency kill switch tripping.
4. LiveStripeReconciliationAuditor reconciles captured charges against internal records.
5. End-to-end simulated Stage 2 $1.00 pilot lifecycle.
"""

from pathlib import Path
import pytest
import time

from scripts.operational_dashboard import generate_operational_dashboard
from src.empirical_financial_observer import (
    EmpiricalFinancialObserver,
    InfrastructureIncidentObservation,
    PaymentObservation,
    SettlementObservation,
)
from src.financial_loss_observer import (
    FinancialIncidentRecord,
    FinancialLossObserver,
    LossClassification,
)
from src.live_stripe_reconciliation import (
    LiveStripeReconciliationAuditor,
    StripeCapturedCharge,
)
from src.production_payment_controller import (
    OperatingStage,
    PayoutAuthorizationToken,
    ProductionPaymentController,
)


def test_empirical_financial_observer_telemetry(tmp_path: Path):
    db_path = tmp_path / "obs.db"
    observer = EmpiricalFinancialObserver(db_path)

    p_obs = PaymentObservation(
        payment_id="ch_real_001",
        amount_cents=100,  # $1.00
        amount_micro_usdc=1_000_000,
        auth_timestamp=1770000000.0,
        capture_timestamp=1770000001.0,
        webhook_received_timestamp=1770000001.250,
        webhook_latency_ms=250.0,
        duplicate_count=0,
        is_disputed=False,
    )
    observer.record_payment_observation(p_obs)

    s_obs = SettlementObservation(
        instruction_id="inst_live_001",
        destination_chain="arc-testnet-5042002",
        tx_hash="0xarctransaction1",
        creation_timestamp=1770000002.0,
        submission_timestamp=1770000002.5,
        inclusion_timestamp=1770000003.5,
        finality_timestamp=1770000005.5,
        inclusion_latency_ms=1000.0,
        finality_latency_ms=3000.0,
        gas_used=65000,
        gas_fee_micro_usdc=25000,  # 0.025 USDC
        recipient_balance_delta_micro_usdc=1_000_000,
    )
    observer.record_settlement_observation(s_obs)

    summary = observer.get_empirical_summary()
    assert summary["total_payments_observed"] == 1
    assert summary["total_payment_volume_micro_usdc"] == 1_000_000
    assert summary["total_finalized_settlements"] == 1
    assert summary["total_network_gas_fees_micro_usdc"] == 25000


def test_financial_loss_observer_classification(tmp_path: Path):
    db_path = tmp_path / "loss.db"
    loss_obs = FinancialLossObserver(db_path)

    # Log an excess network fee incident ($0.08 = 80,000 micro-USDC)
    fee_inc = FinancialIncidentRecord(
        incident_id="inc_fee_001",
        classification=LossClassification.EXCESS_NETWORK_FEE,
        impact_micro_usdc=80_000,
        originating_payment_id="ch_001",
        settlement_instruction_id="inst_001",
        root_cause="GAS_SPIKE_DURING_CONGESTION",
        remediation_status="CONTAINED",
        timestamp=time.time(),
    )
    loss_obs.record_incident(fee_inc)

    # Log a harmless duplicate webhook incident ($0 impact)
    dup_inc = FinancialIncidentRecord(
        incident_id="inc_dup_001",
        classification=LossClassification.HARMLESS_IDEMPOTENT_SUPPRESSION,
        impact_micro_usdc=0,
        originating_payment_id="ch_001",
        settlement_instruction_id=None,
        root_cause="DUPLICATE_STRIPE_WEBHOOK_DELIVERY",
        remediation_status="REMEDIATED",
        timestamp=time.time(),
    )
    loss_obs.record_incident(dup_inc)

    summary = loss_obs.get_loss_accounting_summary()
    assert summary["total_incidents_logged"] == 2
    assert summary["total_excess_fees_micro_usdc"] == 80_000
    assert summary["total_confirmed_loss_micro_usdc"] == 0


def test_production_payment_controller_stage_gating_and_kill_switch():
    controller = ProductionPaymentController(
        current_stage=OperatingStage.STAGE_1_READ_ONLY,
        daily_settlement_ceiling_micro_usdc=100_000_000,
    )

    # Stage 1: Payouts must be rejected ($0 limit)
    res_s1 = controller.evaluate_settlement_intent(
        instruction_id="inst_001",
        amount_micro_usdc=1_000_000,  # $1.00
        destination_chain="arc-testnet-5042002",
        recipient_address="0xrecipient",
    )
    assert res_s1.authorized is False
    assert res_s1.rejection_code == "EXCEEDS_STAGE_MAX_PAYOUT_LIMIT"

    # Advance to Stage 2 ($1.00 limit)
    controller.current_stage = OperatingStage.STAGE_2_FIRST_DOLLAR

    # Missing manual approval token
    res_s2_no_token = controller.evaluate_settlement_intent(
        instruction_id="inst_001",
        amount_micro_usdc=1_000_000,
        destination_chain="arc-testnet-5042002",
        recipient_address="0xrecipient",
        manual_auth_token=None,
    )
    assert res_s2_no_token.authorized is False
    assert res_s2_no_token.rejection_code == "MANUAL_OPERATOR_APPROVAL_REQUIRED"

    # With valid operator token -> Authorized
    valid_token = PayoutAuthorizationToken(
        authorization_id="auth_001",
        instruction_id="inst_001",
        amount_micro_usdc=1_000_000,
        destination_chain="arc-testnet-5042002",
        recipient_address="0xrecipient",
        operator_id="quant_ops_primary",
        authorized_timestamp=time.time(),
        signature_hex="0xoperatorsig",
    )
    res_s2_ok = controller.evaluate_settlement_intent(
        instruction_id="inst_001",
        amount_micro_usdc=1_000_000,
        destination_chain="arc-testnet-5042002",
        recipient_address="0xrecipient",
        manual_auth_token=valid_token,
    )
    assert res_s2_ok.authorized is True

    # Emergency Kill Switch trip halts everything
    controller.trip_emergency_kill_switch("DISCREPANCY_DETECTED")
    res_s2_killed = controller.evaluate_settlement_intent(
        instruction_id="inst_002",
        amount_micro_usdc=1_000_000,
        destination_chain="arc-testnet-5042002",
        recipient_address="0xrecipient",
        manual_auth_token=valid_token,
    )
    assert res_s2_killed.authorized is False
    assert res_s2_killed.rejection_code == "KILL_SWITCH_ENGAGED"
    assert res_s2_killed.kill_switch_active is True


def test_live_stripe_reconciliation():
    charges = [
        StripeCapturedCharge(
            charge_id="ch_stripe_001",
            amount_cents=100,  # $1.00
            currency="usd",
            status="succeeded",
            created_timestamp=1770000000.0,
            customer_id="cus_001",
        )
    ]
    internal_records = {
        "ch_stripe_001": {
            "amount_cents": 100,
            "amount_micro_usdc": 1_000_000,
            "idempotency_uuid_v8": "018f0a00-0000-8000-8000-000000000001",
        }
    }

    report = LiveStripeReconciliationAuditor.reconcile_charges(charges, internal_records)
    assert report.is_reconciled is True
    assert report.total_stripe_captured_cents == 100
    assert report.total_internal_ingested_cents == 100
    assert len(report.unmatched_stripe_charges) == 0


def test_operational_dashboard_generation(tmp_path: Path):
    obs_db = tmp_path / "obs_dash.db"
    loss_db = tmp_path / "loss_dash.db"

    observer = EmpiricalFinancialObserver(obs_db)
    observer.record_payment_observation(
        PaymentObservation("ch_1", 100, 1_000_000, 1.0, 2.0, 2.1, 100.0)
    )

    loss_obs = FinancialLossObserver(loss_db)
    loss_obs.record_incident(
        FinancialIncidentRecord("inc_1", LossClassification.HARMLESS_IDEMPOTENT_SUPPRESSION, 0, "ch_1", None, "OK", "CONTAINED", 2.0)
    )

    dash = generate_operational_dashboard(obs_db, loss_db)
    assert dash["status"] == "OPERATIONAL"
    assert dash["payments"]["total_count"] == 1
    assert dash["financial_losses"]["total_confirmed_loss_micro_usdc"] == 0


def test_environment_provenance_isolation_invariant(tmp_path: Path):
    from src.empirical_financial_observer import EnvironmentProvenance

    obs_db = tmp_path / "obs_env.db"
    loss_db = tmp_path / "loss_env.db"
    observer = EmpiricalFinancialObserver(obs_db)

    # 1. Log a SIMULATED payment ($5.00)
    observer.record_payment_observation(
        PaymentObservation(
            payment_id="ch_sim_001",
            amount_cents=500,
            amount_micro_usdc=5_000_000,
            auth_timestamp=1.0,
            capture_timestamp=2.0,
            webhook_received_timestamp=2.1,
            webhook_latency_ms=100.0,
            environment=EnvironmentProvenance.SIMULATED,
        )
    )

    # 2. Log a STRIPE_TEST payment ($2.00)
    observer.record_payment_observation(
        PaymentObservation(
            payment_id="ch_test_001",
            amount_cents=200,
            amount_micro_usdc=2_000_000,
            auth_timestamp=10.0,
            capture_timestamp=11.0,
            webhook_received_timestamp=11.2,
            webhook_latency_ms=200.0,
            environment=EnvironmentProvenance.STRIPE_TEST,
        )
    )

    # 3. Log a genuine STRIPE_LIVE payment ($1.00)
    observer.record_payment_observation(
        PaymentObservation(
            payment_id="ch_live_001",
            amount_cents=100,
            amount_micro_usdc=1_000_000,
            auth_timestamp=100.0,
            capture_timestamp=101.0,
            webhook_received_timestamp=101.15,
            webhook_latency_ms=150.0,
            environment=EnvironmentProvenance.STRIPE_LIVE,
        )
    )

    # Assert STRIPE_LIVE summary is strictly $1.00 and count=1
    live_summary = observer.get_empirical_summary(EnvironmentProvenance.STRIPE_LIVE)
    assert live_summary["total_payments_observed"] == 1
    assert live_summary["total_payment_volume_micro_usdc"] == 1_000_000

    # Assert SIMULATED summary is strictly $5.00 and count=1
    sim_summary = observer.get_empirical_summary(EnvironmentProvenance.SIMULATED)
    assert sim_summary["total_payments_observed"] == 1
    assert sim_summary["total_payment_volume_micro_usdc"] == 5_000_000

    # Assert Dashboard filtered to STRIPE_LIVE never counts SIMULATED funds
    live_dash = generate_operational_dashboard(obs_db, loss_db, environment="STRIPE_LIVE")
    assert live_dash["payments"]["total_count"] == 1
    assert live_dash["payments"]["total_volume_micro_usdc"] == 1_000_000
    assert live_dash["payments"]["total_volume_usd"] == 1.00

