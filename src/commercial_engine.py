"""QuantumFlex Subscription, Customer Accounts, and Entitlement Engine.

Part of Phase 2: Commercialization & Revenue Intelligence.
Supports:
1. Customer Account identity & billing records (SQLite WAL: commercial_ledger.db).
2. Subscription lifecycle:
   - Plans: STARTER ($29/mo), PROFESSIONAL ($99/mo), ENTERPRISE ($299/mo).
   - Statuses: ACTIVE, TRIALING, PAST_DUE, CANCELLED, INCOMPLETE.
3. Feature Entitlements:
   - STARTER: Basic monitoring dashboard, daily health reports.
   - PROFESSIONAL: Multi-RPC anti-collusion, payment reconciliation, webhook ingress, telemetry alerts.
   - ENTERPRISE: Full API access, Solana & Arc dedicated verification, custom webhooks, prioritized quorum.
4. Revenue Telemetry (MRR, ARR, active subscriber counts, failed payments).
5. Stripe Checkout & Webhook synchronization.
"""

from __future__ import annotations

import dataclasses
import enum
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

REPO_ROOT = Path(__file__).resolve().parents[1]


class SubscriptionPlan(str, enum.Enum):
    PILOT = "PILOT"                  # $1.00 Trial / Pilot Access
    STARTER = "STARTER"              # $29/mo
    PROFESSIONAL = "PROFESSIONAL"    # $99/mo
    ENTERPRISE = "ENTERPRISE"        # $299/mo


PLAN_MONTHLY_PRICES_CENTS: Dict[SubscriptionPlan, int] = {
    SubscriptionPlan.PILOT: 100,           # $1.00
    SubscriptionPlan.STARTER: 2900,        # $29.00
    SubscriptionPlan.PROFESSIONAL: 9900,   # $99.00
    SubscriptionPlan.ENTERPRISE: 29900,    # $299.00
}

# Stripe live/test Price ID to Plan mapping
STRIPE_PRICE_TO_PLAN: Dict[str, SubscriptionPlan] = {
    "price_1UcStMGo9iaS5wiDqtiGFBcG": SubscriptionPlan.STARTER,
}


class SubscriptionStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    TRIALING = "TRIALING"
    PAST_DUE = "PAST_DUE"
    CANCELLED = "CANCELLED"
    INCOMPLETE = "INCOMPLETE"


class CommercialFeature(str, enum.Enum):
    BASIC_MONITORING = "BASIC_MONITORING"
    DAILY_HEALTH_REPORTS = "DAILY_HEALTH_REPORTS"
    PAYMENT_RECONCILIATION = "PAYMENT_RECONCILIATION"
    MULTI_RPC_QUORUM = "MULTI_RPC_QUORUM"
    WEBHOOK_INGRESS_ALERTS = "WEBHOOK_INGRESS_ALERTS"
    SOLANA_OBSERVER = "SOLANA_OBSERVER"
    CORE_API_ACCESS = "CORE_API_ACCESS"
    CUSTOM_WEBHOOKS = "CUSTOM_WEBHOOKS"
    PRIORITY_VERIFICATION = "PRIORITY_VERIFICATION"


PLAN_ENTITLEMENTS: Dict[SubscriptionPlan, Set[CommercialFeature]] = {
    SubscriptionPlan.PILOT: {
        CommercialFeature.BASIC_MONITORING,
        CommercialFeature.DAILY_HEALTH_REPORTS,
    },
    SubscriptionPlan.STARTER: {
        CommercialFeature.BASIC_MONITORING,
        CommercialFeature.DAILY_HEALTH_REPORTS,
    },
    SubscriptionPlan.PROFESSIONAL: {
        CommercialFeature.BASIC_MONITORING,
        CommercialFeature.DAILY_HEALTH_REPORTS,
        CommercialFeature.PAYMENT_RECONCILIATION,
        CommercialFeature.MULTI_RPC_QUORUM,
        CommercialFeature.WEBHOOK_INGRESS_ALERTS,
    },
    SubscriptionPlan.ENTERPRISE: {
        CommercialFeature.BASIC_MONITORING,
        CommercialFeature.DAILY_HEALTH_REPORTS,
        CommercialFeature.PAYMENT_RECONCILIATION,
        CommercialFeature.MULTI_RPC_QUORUM,
        CommercialFeature.WEBHOOK_INGRESS_ALERTS,
        CommercialFeature.SOLANA_OBSERVER,
        CommercialFeature.CORE_API_ACCESS,
        CommercialFeature.CUSTOM_WEBHOOKS,
        CommercialFeature.PRIORITY_VERIFICATION,
    },
}


@dataclasses.dataclass(frozen=True)
class CustomerRecord:
    customer_id: str             # e.g., "cus_12345" or internal UUID
    email: str
    name: Optional[str]
    created_at: float
    stripe_customer_id: Optional[str] = None


@dataclasses.dataclass(frozen=True)
class SubscriptionRecord:
    subscription_id: str         # e.g., "sub_stripe_123"
    customer_id: str
    plan: SubscriptionPlan
    status: SubscriptionStatus
    current_period_start: float
    current_period_end: float
    cancel_at_period_end: bool = False
    stripe_subscription_id: Optional[str] = None


@dataclasses.dataclass(frozen=True)
class RevenueSummary:
    mrr_usd: float                       # Monthly Recurring Revenue (recurring active plans only)
    arr_usd: float                       # Annual Recurring Revenue
    total_collected_revenue_usd: float   # Gross historical collected revenue (one-time + recurring)
    total_customers: int
    active_subscriptions: int
    cancelled_subscriptions: int
    past_due_subscriptions: int
    successful_payments_count: int
    failed_payments_count: int


class CommercialEngine:
    """Persistent SQLite WAL Commercial Engine for QuantumFlex."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = str(db_path or (REPO_ROOT / "commercial_ledger.db"))
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level="IMMEDIATE")
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS commercial_customers (
                            customer_id TEXT PRIMARY KEY,
                            email TEXT UNIQUE NOT NULL,
                            name TEXT,
                            created_at REAL NOT NULL,
                            stripe_customer_id TEXT UNIQUE
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS commercial_subscriptions (
                            subscription_id TEXT PRIMARY KEY,
                            customer_id TEXT NOT NULL,
                            plan TEXT NOT NULL,
                            status TEXT NOT NULL,
                            current_period_start REAL NOT NULL,
                            current_period_end REAL NOT NULL,
                            cancel_at_period_end INTEGER NOT NULL DEFAULT 0,
                            stripe_subscription_id TEXT UNIQUE,
                            FOREIGN KEY (customer_id) REFERENCES commercial_customers(customer_id)
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS commercial_payment_records (
                            invoice_id TEXT PRIMARY KEY,
                            customer_id TEXT NOT NULL,
                            subscription_id TEXT,
                            amount_cents INTEGER NOT NULL,
                            currency TEXT NOT NULL,
                            status TEXT NOT NULL,
                            payment_timestamp REAL NOT NULL,
                            stripe_charge_id TEXT
                        )
                        """
                    )
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_sub_status ON commercial_subscriptions(status)"
                    )
            finally:
                conn.close()

    def register_customer(self, customer: CustomerRecord) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO commercial_customers (
                            customer_id, email, name, created_at, stripe_customer_id
                        ) VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(customer_id) DO UPDATE SET
                            email = excluded.email,
                            name = coalesce(excluded.name, name),
                            stripe_customer_id = coalesce(excluded.stripe_customer_id, stripe_customer_id)
                        """,
                        (customer.customer_id, customer.email, customer.name, customer.created_at, customer.stripe_customer_id),
                    )
            finally:
                conn.close()

    def update_subscription(self, sub: SubscriptionRecord) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO commercial_subscriptions (
                            subscription_id, customer_id, plan, status,
                            current_period_start, current_period_end, cancel_at_period_end, stripe_subscription_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(subscription_id) DO UPDATE SET
                            plan = excluded.plan,
                            status = excluded.status,
                            current_period_start = excluded.current_period_start,
                            current_period_end = excluded.current_period_end,
                            cancel_at_period_end = excluded.cancel_at_period_end,
                            stripe_subscription_id = coalesce(excluded.stripe_subscription_id, stripe_subscription_id)
                        """,
                        (
                            sub.subscription_id,
                            sub.customer_id,
                            sub.plan.value,
                            sub.status.value,
                            sub.current_period_start,
                            sub.current_period_end,
                            1 if sub.cancel_at_period_end else 0,
                            sub.stripe_subscription_id,
                        ),
                    )
            finally:
                conn.close()

    def record_invoice_payment(
        self,
        invoice_id: str,
        customer_id: str,
        amount_cents: int,
        status: str,
        subscription_id: Optional[str] = None,
        stripe_charge_id: Optional[str] = None,
        currency: str = "usd",
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO commercial_payment_records (
                            invoice_id, customer_id, subscription_id, amount_cents,
                            currency, status, payment_timestamp, stripe_charge_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(invoice_id) DO UPDATE SET
                            status = excluded.status,
                            stripe_charge_id = coalesce(excluded.stripe_charge_id, stripe_charge_id)
                        """,
                        (
                            invoice_id,
                            customer_id,
                            subscription_id,
                            amount_cents,
                            currency,
                            status,
                            time.time(),
                            stripe_charge_id,
                        ),
                    )
            finally:
                conn.close()

    def check_entitlement(self, customer_id: str, feature: CommercialFeature) -> bool:
        """Evaluates whether customer currently holds an active subscription entitlement."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT plan FROM commercial_subscriptions
                    WHERE customer_id = ? AND status IN ('ACTIVE', 'TRIALING')
                    LIMIT 1
                    """,
                    (customer_id,),
                )
                row = cur.fetchone()
                if not row:
                    return False
                try:
                    plan = SubscriptionPlan(row[0])
                    return feature in PLAN_ENTITLEMENTS.get(plan, set())
                except ValueError:
                    return False
            finally:
                conn.close()

    def get_revenue_summary(self) -> RevenueSummary:
        """Calculates live Monthly Recurring Revenue (MRR) & customer statistics."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM commercial_customers")
                total_cust = cur.fetchone()[0]

                cur.execute(
                    "SELECT plan, COUNT(*) FROM commercial_subscriptions WHERE status IN ('ACTIVE', 'TRIALING') GROUP BY plan"
                )
                active_plans = cur.fetchall()
                active_count = sum(r[1] for r in active_plans)

                # Compute MRR strictly from recurring active subscription tiers (STARTER, PROFESSIONAL, ENTERPRISE)
                # One-time pilot charges are recorded in total collected revenue, not MRR.
                mrr_cents = 0
                recurring_active_count = 0
                for plan_str, count in active_plans:
                    try:
                        plan_enum = SubscriptionPlan(plan_str)
                        if plan_enum in (SubscriptionPlan.STARTER, SubscriptionPlan.PROFESSIONAL, SubscriptionPlan.ENTERPRISE):
                            mrr_cents += PLAN_MONTHLY_PRICES_CENTS.get(plan_enum, 0) * count
                            recurring_active_count += count
                    except ValueError:
                        pass

                cur.execute("SELECT COUNT(*) FROM commercial_subscriptions WHERE status = 'CANCELLED'")
                cancelled_count = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM commercial_subscriptions WHERE status = 'PAST_DUE'")
                past_due_count = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*), COALESCE(SUM(amount_cents), 0) FROM commercial_payment_records WHERE status = 'paid'")
                paid_count, total_collected_cents = cur.fetchone()

                cur.execute("SELECT COUNT(*) FROM commercial_payment_records WHERE status IN ('failed', 'payment_failed')")
                failed_count = cur.fetchone()[0]

                mrr_usd = mrr_cents / 100.0
                arr_usd = mrr_usd * 12.0
                total_collected_usd = total_collected_cents / 100.0

                return RevenueSummary(
                    mrr_usd=mrr_usd,
                    arr_usd=arr_usd,
                    total_collected_revenue_usd=total_collected_usd,
                    total_customers=total_cust,
                    active_subscriptions=recurring_active_count,
                    cancelled_subscriptions=cancelled_count,
                    past_due_subscriptions=past_due_count,
                    successful_payments_count=paid_count,
                    failed_payments_count=failed_count,
                )
            finally:
                conn.close()
