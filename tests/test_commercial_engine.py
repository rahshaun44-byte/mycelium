"""Unit and Integration Tests for QuantumFlex Commercial Engine.

Part of Phase 2: Commercialization & Revenue Intelligence.
Tests:
1. Customer Registration & Identity.
2. Subscription Lifecycle (STARTER, PROFESSIONAL, ENTERPRISE).
3. Subscription Status Transitions (ACTIVE, PAST_DUE, CANCELLED).
4. Feature Entitlements check per plan tier.
5. Invoice Payment Records (succeeded and failed).
6. Revenue Telemetry (MRR, ARR, active counts, failed payments).
7. Webhook integration for subscription events and invoice payments.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api_node.stripe_live_webhook import (
    StripeLiveWebhookIngress,
    StripeWebhookVerifier,
    create_stripe_webhook_router,
)
from src.commercial_engine import (
    CommercialEngine,
    CommercialFeature,
    CustomerRecord,
    PLAN_MONTHLY_PRICES_CENTS,
    SubscriptionPlan,
    SubscriptionRecord,
    SubscriptionStatus,
)
from src.empirical_financial_observer import EmpiricalFinancialObserver
from src.financial_loss_observer import FinancialLossObserver
from src.production_payment_controller import OperatingStage, ProductionPaymentController


@pytest.fixture
def temp_commercial_engine(tmp_path: Path) -> CommercialEngine:
    db_file = tmp_path / "test_commercial_ledger.db"
    return CommercialEngine(db_file)


def test_customer_registration_and_update(temp_commercial_engine: CommercialEngine):
    engine = temp_commercial_engine
    now = time.time()
    cust = CustomerRecord(
        customer_id="cus_test_101",
        email="operator@quantumflex.io",
        name="Lead Operator",
        created_at=now,
        stripe_customer_id="cus_stripe_101",
    )
    engine.register_customer(cust)

    # Re-registering with updated name should upsert
    cust_updated = CustomerRecord(
        customer_id="cus_test_101",
        email="operator@quantumflex.io",
        name="Chief Operator",
        created_at=now,
        stripe_customer_id="cus_stripe_101",
    )
    engine.register_customer(cust_updated)

    summary = engine.get_revenue_summary()
    assert summary.total_customers == 1


def test_subscription_lifecycle_and_entitlements(temp_commercial_engine: CommercialEngine):
    engine = temp_commercial_engine
    now = time.time()

    cust = CustomerRecord(
        customer_id="cus_starter_1",
        email="starter@quantumflex.io",
        name="Starter Client",
        created_at=now,
    )
    engine.register_customer(cust)

    # 1. STARTER Plan
    sub_starter = SubscriptionRecord(
        subscription_id="sub_starter_1",
        customer_id="cus_starter_1",
        plan=SubscriptionPlan.STARTER,
        status=SubscriptionStatus.ACTIVE,
        current_period_start=now,
        current_period_end=now + 86400 * 30,
    )
    engine.update_subscription(sub_starter)

    assert engine.check_entitlement("cus_starter_1", CommercialFeature.BASIC_MONITORING) is True
    assert engine.check_entitlement("cus_starter_1", CommercialFeature.DAILY_HEALTH_REPORTS) is True
    assert engine.check_entitlement("cus_starter_1", CommercialFeature.MULTI_RPC_QUORUM) is False
    assert engine.check_entitlement("cus_starter_1", CommercialFeature.SOLANA_OBSERVER) is False

    # 2. Upgrade to PROFESSIONAL Plan
    sub_pro = SubscriptionRecord(
        subscription_id="sub_starter_1",
        customer_id="cus_starter_1",
        plan=SubscriptionPlan.PROFESSIONAL,
        status=SubscriptionStatus.ACTIVE,
        current_period_start=now,
        current_period_end=now + 86400 * 30,
    )
    engine.update_subscription(sub_pro)

    assert engine.check_entitlement("cus_starter_1", CommercialFeature.MULTI_RPC_QUORUM) is True
    assert engine.check_entitlement("cus_starter_1", CommercialFeature.PAYMENT_RECONCILIATION) is True
    assert engine.check_entitlement("cus_starter_1", CommercialFeature.SOLANA_OBSERVER) is False

    # 3. Upgrade to ENTERPRISE Plan
    sub_ent = SubscriptionRecord(
        subscription_id="sub_starter_1",
        customer_id="cus_starter_1",
        plan=SubscriptionPlan.ENTERPRISE,
        status=SubscriptionStatus.ACTIVE,
        current_period_start=now,
        current_period_end=now + 86400 * 30,
    )
    engine.update_subscription(sub_ent)

    assert engine.check_entitlement("cus_starter_1", CommercialFeature.SOLANA_OBSERVER) is True
    assert engine.check_entitlement("cus_starter_1", CommercialFeature.CORE_API_ACCESS) is True
    assert engine.check_entitlement("cus_starter_1", CommercialFeature.PRIORITY_VERIFICATION) is True

    # 4. Status CANCELLED removes entitlements
    sub_cancelled = SubscriptionRecord(
        subscription_id="sub_starter_1",
        customer_id="cus_starter_1",
        plan=SubscriptionPlan.ENTERPRISE,
        status=SubscriptionStatus.CANCELLED,
        current_period_start=now,
        current_period_end=now + 86400 * 30,
    )
    engine.update_subscription(sub_cancelled)
    assert engine.check_entitlement("cus_starter_1", CommercialFeature.BASIC_MONITORING) is False


def test_revenue_summary_calculation(temp_commercial_engine: CommercialEngine):
    engine = temp_commercial_engine
    now = time.time()

    # Create 3 customers with different plans
    plans = [
        ("cus_1", SubscriptionPlan.STARTER, SubscriptionStatus.ACTIVE),        # $29
        ("cus_2", SubscriptionPlan.PROFESSIONAL, SubscriptionStatus.ACTIVE),   # $99
        ("cus_3", SubscriptionPlan.ENTERPRISE, SubscriptionStatus.ACTIVE),     # $299
        ("cus_4", SubscriptionPlan.PROFESSIONAL, SubscriptionStatus.CANCELLED),# $0 towards MRR
        ("cus_5", SubscriptionPlan.STARTER, SubscriptionStatus.PAST_DUE),      # $0 towards MRR
    ]

    for cid, plan, status in plans:
        engine.register_customer(CustomerRecord(cid, f"{cid}@test.io", cid, now))
        engine.update_subscription(
            SubscriptionRecord(f"sub_{cid}", cid, plan, status, now, now + 86400 * 30)
        )

    # Invoices
    engine.record_invoice_payment("inv_1", "cus_1", 2900, "paid", "sub_cus_1")
    engine.record_invoice_payment("inv_2", "cus_2", 9900, "paid", "sub_cus_2")
    engine.record_invoice_payment("inv_3", "cus_5", 2900, "failed", "sub_cus_5")

    summary = engine.get_revenue_summary()

    # MRR = 29 + 99 + 299 = $427.00
    expected_mrr = 29.0 + 99.0 + 299.0
    assert summary.mrr_usd == pytest.approx(expected_mrr, 0.01)
    assert summary.arr_usd == pytest.approx(expected_mrr * 12.0, 0.01)
    assert summary.total_customers == 5
    assert summary.active_subscriptions == 3
    assert summary.cancelled_subscriptions == 1
    assert summary.past_due_subscriptions == 1
    assert summary.successful_payments_count == 2
    assert summary.failed_payments_count == 1


def compute_stripe_signature(payload_bytes: bytes, secret: str, timestamp: int) -> str:
    import hashlib
    import hmac
    signed_payload = f"{timestamp}.".encode("utf-8") + payload_bytes
    sig = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={sig}"


def test_webhook_ingress_commercial_event_processing(tmp_path: Path):
    secret = "whsec_test_fixture_1_not_a_real_secret"
    now = int(time.time())

    comm_engine = CommercialEngine(tmp_path / "commercial.db")
    observer = EmpiricalFinancialObserver(tmp_path / "observer.db")
    loss_obs = FinancialLossObserver(tmp_path / "loss.db")
    controller = ProductionPaymentController(OperatingStage.STAGE_1_READ_ONLY)

    ingress = StripeLiveWebhookIngress(
        db_path=tmp_path / "stripe_ingress.db",
        observer=observer,
        loss_observer=loss_obs,
        controller=controller,
        commercial_engine=comm_engine,
        webhook_secret=secret,
        enforce_https=False,
    )

    # Customer registration
    comm_engine.register_customer(
        CustomerRecord("cus_webhook_test", "web@test.io", "Web User", float(now))
    )

    # 1. Simulate customer.subscription.created webhook
    sub_event_payload = {
        "id": "evt_sub_created_001",
        "type": "customer.subscription.created",
        "livemode": True,
        "data": {
            "object": {
                "id": "sub_web_123",
                "customer": "cus_webhook_test",
                "status": "active",
                "current_period_start": now,
                "current_period_end": now + 86400 * 30,
                "items": {
                    "data": [
                        {
                            "price": {
                                "unit_amount": 9900,  # $99.00 -> PROFESSIONAL
                            }
                        }
                    ]
                },
            }
        },
    }
    raw_sub = json.dumps(sub_event_payload).encode("utf-8")
    sig_sub = compute_stripe_signature(raw_sub, secret, now)

    res1 = ingress.handle_webhook_event(raw_sub, sig_sub, request_is_https=False)
    assert res1.event_type == "customer.subscription.created"
    assert res1.amount_cents == 9900

    # Verify entitlement is granted
    assert comm_engine.check_entitlement("cus_webhook_test", CommercialFeature.MULTI_RPC_QUORUM) is True
    assert comm_engine.check_entitlement("cus_webhook_test", CommercialFeature.SOLANA_OBSERVER) is False

    # 2. Simulate invoice.payment_succeeded webhook
    inv_event_payload = {
        "id": "evt_inv_paid_001",
        "type": "invoice.payment_succeeded",
        "livemode": True,
        "data": {
            "object": {
                "id": "in_test_paid_123",
                "customer": "cus_webhook_test",
                "subscription": "sub_web_123",
                "amount_paid": 9900,
                "currency": "usd",
                "charge": "ch_test_charge_123",
            }
        },
    }
    raw_inv = json.dumps(inv_event_payload).encode("utf-8")
    sig_inv = compute_stripe_signature(raw_inv, secret, now)

    res2 = ingress.handle_webhook_event(raw_inv, sig_inv, request_is_https=False)
    assert res2.event_type == "invoice.payment_succeeded"

    summary = comm_engine.get_revenue_summary()
    assert summary.active_subscriptions == 1
    assert summary.mrr_usd == 99.0
    assert summary.successful_payments_count == 1
