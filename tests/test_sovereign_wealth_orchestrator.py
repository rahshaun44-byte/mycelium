#!/usr/bin/env python3
"""
tests/test_sovereign_wealth_orchestrator.py
===========================================
Unit and constitutional-invariant tests for src/sovereign_wealth_orchestrator.py.
"""

from __future__ import annotations

import sqlite3
import pytest

from src.sovereign_wealth_orchestrator import (
    WealthOpportunity,
    compute_capital_waterfall,
    default_sovereign_opportunities,
    evaluate_spend_request,
    inspect_local_wealth_snapshot,
    rank_opportunities,
)


def test_waterfall_routes_100pct_net_to_iron_reserve_when_below_6m_floor():
    draft = compute_capital_waterfall(
        gross_inflow_usd=2500.00,
        current_reserves_usd=4000.00,
        monthly_obligations_usd=2000.00,  # 6O = $12,000
        tax_rate=0.28,
        use_live_opa=False,
    )
    assert draft.tax_reserve_cents == 70_000          # $700.00
    assert draft.bucket1_iron_reserve_cents == 180_000  # $1,800.00
    assert draft.bucket2_cash_flow_cents == 0
    assert draft.bucket3_asymmetric_cents == 0
    assert draft.reserves_after_cents == 580_000      # $5,800.00
    assert draft.owner_signoff_required is True
    assert draft.autonomous_dispatch_allowed is False
    assert draft.capital_gate.decision == "PROTECT_AND_REBUILD_RESERVES"


def test_waterfall_splits_surplus_only_above_6m_floor_with_exact_cent_conservation():
    # 6O = $12,000; current reserves = $11,000 -> shortfall = $1,000
    # Gross = $2,500.01 -> tax(28%) = $700.00 -> net = $1,800.01 -> b1 = $1,000.00 -> surplus = $800.01
    draft = compute_capital_waterfall(
        gross_inflow_usd=2500.01,
        current_reserves_usd=11000.00,
        monthly_obligations_usd=2000.00,
        tax_rate=0.28,
        bucket2_share=0.60,
        bucket3_share=0.40,
        use_live_opa=False,
    )
    total = (
        draft.tax_reserve_cents
        + draft.bucket1_iron_reserve_cents
        + draft.bucket2_cash_flow_cents
        + draft.bucket3_asymmetric_cents
    )
    assert total == draft.gross_inflow_cents
    assert draft.bucket1_iron_reserve_cents == 100_000  # exact $1,000.00 shortfall
    assert draft.bucket2_cash_flow_cents + draft.bucket3_asymmetric_cents == 80_001
    assert draft.reserves_after_cents == 1_200_000      # exact 6-month floor


def test_spend_gate_enforces_all_qf_capital_01_controls():
    # 1. Iron Reserve sacred lock
    v_iron = evaluate_spend_request(
        reserves_usd=20000, monthly_obligations_usd=2000, allocation_amount_usd=100,
        funding_bucket="IRON_RESERVE", use_live_opa=False,
    )
    assert v_iron.allow is False and v_iron.decision == "IRON_RESERVE_SACRED_LOCK"

    # 2. Financial shock freeze
    v_shock = evaluate_spend_request(
        reserves_usd=20000, monthly_obligations_usd=2000, allocation_amount_usd=100,
        funding_bucket="CASH_FLOW_ENGINE", financial_shock=True, use_live_opa=False,
    )
    assert v_shock.allow is False and v_shock.decision == "FREEZE_DISCRETIONARY_SPENDING"

    # 3. Post-allocation reserve breach (R=13,000, 6O=12,000, spend=1,500 -> post=11,500 < 12,000)
    v_breach = evaluate_spend_request(
        reserves_usd=13000, monthly_obligations_usd=2000, allocation_amount_usd=1500,
        funding_bucket="CASH_FLOW_ENGINE", use_live_opa=False,
    )
    assert v_breach.allow is False and v_breach.decision == "POST_ALLOCATION_RESERVE_BREACH"

    # 4. Cleared opportunity (R=15,000, 6O=12,000, spend=2,000 -> post=13,000 >= 12,000)
    v_ok = evaluate_spend_request(
        reserves_usd=15000, monthly_obligations_usd=2000, allocation_amount_usd=2000,
        funding_bucket="CASH_FLOW_ENGINE", use_live_opa=False,
    )
    assert v_ok.allow is True and v_ok.decision == "EVALUATE_FUNDED_OPPORTUNITY"
    assert v_ok.owner_signoff_required is True
    assert v_ok.autonomous_dispatch_allowed is False


def test_opportunity_ranker_blocks_msb_entry_fee_cloud_and_credentials():
    opps = [
        *default_sovereign_opportunities(),
        WealthOpportunity("BAD-MSB", "USDC Bridge", "bridge", 1500, 0.5, 5, custodial=True),
        WealthOpportunity("BAD-FEE", "Paid Contest", "security_bounty", 5000, 0.2, 20, entry_fee_usd=30.0),
        WealthOpportunity("BAD-CLOUD", "Cloud SaaS", "saas", 3000, 0.4, 10, requires_cloud_spend=True),
        WealthOpportunity("BAD-CERT", "Cert Audit", "contract", 4000, 0.5, 10, requires_unverified_credentials=True),
    ]
    eligible, rejected = rank_opportunities(opps, max_entry_fee_usd=0.0)
    rej_ids = {r["opportunity_id"] for r in rejected}
    assert rej_ids == {"BAD-MSB", "BAD-FEE", "BAD-CLOUD", "BAD-CERT"}
    assert len(eligible) == len(default_sovereign_opportunities())
    # Sorted descending by EV/hour
    ev_hrs = [e["ev_per_hour_usd"] for e in eligible]
    assert ev_hrs == sorted(ev_hrs, reverse=True)


def test_local_snapshot_separates_stripe_live_from_test_events(tmp_path):
    stripe_db = tmp_path / "stripe.db"
    con = sqlite3.connect(stripe_db)
    con.execute(
        """CREATE TABLE stripe_webhook_events (
            event_id TEXT PRIMARY KEY, event_type TEXT, livemode INTEGER,
            environment TEXT, amount_cents INTEGER, amount_micro_usdc INTEGER,
            currency TEXT, payment_status TEXT, payload_sha256 TEXT,
            received_timestamp REAL, duplicate_count INTEGER, raw_payload_json TEXT
        )"""
    )
    con.execute(
        "INSERT INTO stripe_webhook_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ("evt_test_1", "payment_intent.succeeded", 0, "STRIPE_TEST", 250000, 2500000000, "usd", "succeeded", "aa", 1.0, 0, "{}"),
    )
    con.execute(
        "INSERT INTO stripe_webhook_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ("evt_live_1", "payment_intent.succeeded", 1, "STRIPE_LIVE", 50000, 500000000, "usd", "succeeded", "bb", 2.0, 0, "{}"),
    )
    con.commit()
    con.close()

    snap = inspect_local_wealth_snapshot(stripe_db=stripe_db, revenue_db=tmp_path / "missing.db")
    assert snap["stripe_ingress"]["test_events_count"] == 1
    assert snap["stripe_ingress"]["test_events_usd"] == 2500.0
    assert snap["stripe_ingress"]["live_succeeded_count"] == 1
    assert snap["realized_live_revenue_usd"] == 500.0


@pytest.mark.parametrize(
    "kwargs,expected_allow,expected_decision",
    [
        (dict(reserves_usd=20000, monthly_obligations_usd=2000, allocation_amount_usd=100, funding_bucket="IRON_RESERVE"), False, "IRON_RESERVE_SACRED_LOCK"),
        (dict(reserves_usd=20000, monthly_obligations_usd=2000, allocation_amount_usd=100, financial_shock=True), False, "FREEZE_DISCRETIONARY_SPENDING"),
        (dict(reserves_usd=8000, monthly_obligations_usd=2000, allocation_amount_usd=0), False, "PROTECT_AND_REBUILD_RESERVES"),
        (dict(reserves_usd=13000, monthly_obligations_usd=2000, allocation_amount_usd=1500), False, "POST_ALLOCATION_RESERVE_BREACH"),
        (dict(reserves_usd=15000, monthly_obligations_usd=2000, allocation_amount_usd=2000), True, "EVALUATE_FUNDED_OPPORTUNITY"),
    ],
)
def test_spend_gate_evaluates_against_sealed_operating_constitution_wasm(kwargs, expected_allow, expected_decision):
    verdict = evaluate_spend_request(**kwargs, use_live_opa=True)
    assert verdict.policy_source == "operating_constitution.wasm"
    assert verdict.allow is expected_allow
    assert verdict.decision == expected_decision
    assert verdict.owner_signoff_required is True
    assert verdict.autonomous_dispatch_allowed is False

