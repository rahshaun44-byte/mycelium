"""QuantumFlex $500,000 Revenue Mission & Financial HQ Engine (QF-REVENUE-500K-001).

Primary Financial Objective:
    $500,000.00 USD in independently verified, collected, and reconciled
    commercial business revenue.

Six Stage Milestones:
    - Stage 1:         $1,000.00
    - Stage 2:        $10,000.00
    - Stage 3:        $50,000.00
    - Stage 4:       $100,000.00
    - Stage 5:       $250,000.00
    - Final Target:  $500,000.00

Five Commercial Revenue Channels ($500,000.00 Total Target Contribution):
    1. ATHENA_AI_SUBSCRIPTIONS_AND_API                 ($150,000.00)
    2. ENTERPRISE_COGNITIVE_RAG_SERVICES               ($100,000.00)
    3. INFRASTRUCTURE_MONITORING                        ($75,000.00)
    4. INDEPENDENT_VERIFICATION_SERVICES                ($75,000.00)
    5. COMPUTATIONAL_SERVICES_AND_ENTERPRISE_CONTRACTS ($100,000.00)

Constitutional Financial Safety Constraints (Fail-Closed):
    - OPERATING STAGE: STAGE_1_READ_ONLY
    - AUTONOMOUS WITHDRAWALS: DISABLED
    - LIVE SETTLEMENT: LOCKED ($0.00 live autonomous dispatch)
    - Never fabricates revenue or marks an invoice paid without an independently
      verified payment receipt (cryptographic signature or verified provider receipt).
    - Append-only verified payment ledger: historical verified payment records
      cannot be modified or deleted.
    - Fraud & duplicate-payment protection: rejects duplicate transaction/charge IDs,
      idempotency collisions, currency mismatches, amount tampering, and unverified receipts.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import hmac
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]

REVENUE_OBJECTIVE_CENTS: int = 50_000_000  # $500,000.00 USD
REVENUE_OBJECTIVE_USD: float = 500_000.00

OPERATING_STAGE_DEFAULT = "STAGE_1_READ_ONLY"
AUTONOMOUS_WITHDRAWALS_DEFAULT = "DISABLED"
LIVE_SETTLEMENT_DEFAULT = "LOCKED"


class FinancialSafetyViolationError(RuntimeError):
    """Raised when an operation violates QuantumFlex fail-closed financial rules."""


class DuplicateOrFraudulentPaymentError(ValueError):
    """Raised when a payment fails duplicate, idempotency, or fraud verification."""


class RevenueStage(str, enum.Enum):
    STAGE_0_PRE_REVENUE = "STAGE_0_PRE_REVENUE"
    STAGE_1_1K = "STAGE_1_1K"
    STAGE_2_10K = "STAGE_2_10K"
    STAGE_3_50K = "STAGE_3_50K"
    STAGE_4_100K = "STAGE_4_100K"
    STAGE_5_250K = "STAGE_5_250K"
    FINAL_OBJECTIVE_500K = "FINAL_OBJECTIVE_500K"


STAGE_MILESTONES_USD: List[Tuple[str, float]] = [
    ("Stage 1", 1_000.00),
    ("Stage 2", 10_000.00),
    ("Stage 3", 50_000.00),
    ("Stage 4", 100_000.00),
    ("Stage 5", 250_000.00),
    ("Final objective", 500_000.00),
]


class RevenueChannel(str, enum.Enum):
    ATHENA_AI_SUBSCRIPTIONS_AND_API = "ATHENA_AI_SUBSCRIPTIONS_AND_API"
    ENTERPRISE_COGNITIVE_RAG_SERVICES = "ENTERPRISE_COGNITIVE_RAG_SERVICES"
    INFRASTRUCTURE_MONITORING = "INFRASTRUCTURE_MONITORING"
    INDEPENDENT_VERIFICATION_SERVICES = "INDEPENDENT_VERIFICATION_SERVICES"
    COMPUTATIONAL_SERVICES_AND_ENTERPRISE_CONTRACTS = (
        "COMPUTATIONAL_SERVICES_AND_ENTERPRISE_CONTRACTS"
    )


CHANNEL_TARGETS_CENTS: Dict[RevenueChannel, int] = {
    RevenueChannel.ATHENA_AI_SUBSCRIPTIONS_AND_API: 15_000_000,                  # $150,000.00
    RevenueChannel.ENTERPRISE_COGNITIVE_RAG_SERVICES: 10_000_000,                # $100,000.00
    RevenueChannel.INFRASTRUCTURE_MONITORING: 7_500_000,                         # $75,000.00
    RevenueChannel.INDEPENDENT_VERIFICATION_SERVICES: 7_500_000,                 # $75,000.00
    RevenueChannel.COMPUTATIONAL_SERVICES_AND_ENTERPRISE_CONTRACTS: 10_000_000,  # $100,000.00
}

CHANNEL_LABELS: Dict[RevenueChannel, str] = {
    RevenueChannel.ATHENA_AI_SUBSCRIPTIONS_AND_API: "ATHENA AI subscriptions and API",
    RevenueChannel.ENTERPRISE_COGNITIVE_RAG_SERVICES: "Enterprise cognitive RAG services",
    RevenueChannel.INFRASTRUCTURE_MONITORING: "Infrastructure monitoring",
    RevenueChannel.INDEPENDENT_VERIFICATION_SERVICES: "Independent verification services",
    RevenueChannel.COMPUTATIONAL_SERVICES_AND_ENTERPRISE_CONTRACTS: (
        "Computational services and enterprise contracts"
    ),
}


@dataclasses.dataclass(frozen=True)
class ServiceOffering:
    service_id: str
    channel: RevenueChannel
    name: str
    base_price_cents: int
    billing_model: str  # "monthly", "per_1k_calls", "per_engagement", "contract"
    unit_price_cents: int = 0
    active: bool = True


DEFAULT_SERVICE_CATALOG: List[ServiceOffering] = [
    ServiceOffering(
        service_id="svc_athena_starter",
        channel=RevenueChannel.ATHENA_AI_SUBSCRIPTIONS_AND_API,
        name="ATHENA AI Starter Subscription",
        base_price_cents=2_900,
        billing_model="monthly",
        unit_price_cents=50,
    ),
    ServiceOffering(
        service_id="svc_athena_pro",
        channel=RevenueChannel.ATHENA_AI_SUBSCRIPTIONS_AND_API,
        name="ATHENA AI Professional Subscription & API",
        base_price_cents=9_900,
        billing_model="monthly",
        unit_price_cents=40,
    ),
    ServiceOffering(
        service_id="svc_enterprise_rag",
        channel=RevenueChannel.ENTERPRISE_COGNITIVE_RAG_SERVICES,
        name="Enterprise 26-Domain Cognitive RAG Vault",
        base_price_cents=29_900,
        billing_model="monthly",
        unit_price_cents=100,
    ),
    ServiceOffering(
        service_id="svc_infra_monitoring",
        channel=RevenueChannel.INFRASTRUCTURE_MONITORING,
        name="Multi-Node Sentinel & Dirty Housemaid Telemetry Monitoring",
        base_price_cents=14_900,
        billing_model="monthly",
        unit_price_cents=0,
    ),
    ServiceOffering(
        service_id="svc_formal_verification",
        channel=RevenueChannel.INDEPENDENT_VERIFICATION_SERVICES,
        name="Halmos + F* + Z3 Formal Verification & Smart Contract Audit",
        base_price_cents=250_000,
        billing_model="per_engagement",
        unit_price_cents=0,
    ),
    ServiceOffering(
        service_id="svc_enterprise_compute",
        channel=RevenueChannel.COMPUTATIONAL_SERVICES_AND_ENTERPRISE_CONTRACTS,
        name="Sovereign Cryptographic Compute & Enterprise Security Contract",
        base_price_cents=500_000,
        billing_model="contract",
        unit_price_cents=0,
    ),
]


@dataclasses.dataclass(frozen=True)
class VerifiedPaymentReceipt:
    """Independently verifiable payment receipt required before recording revenue."""

    receipt_id: str
    invoice_id: str
    customer_id: str
    channel: RevenueChannel
    amount_cents: int
    currency: str
    provider: str               # e.g. "stripe_live", "wire_ach_verified", "usdc_escrow_verified"
    external_reference: str     # e.g. Stripe charge_id / bank wire trace / tx hash
    verification_signature: str # HMAC-SHA256 or provider receipt digest
    verified_at: float


@dataclasses.dataclass(frozen=True)
class FinancialHQStatus:
    revenue_objective_usd: float
    verified_revenue_usd: float
    remaining_target_usd: float
    target_completion_pct: float
    current_stage: str
    next_milestone_label: str
    next_milestone_usd: float
    customers_count: int
    active_subscriptions_count: int
    verified_transactions_count: int
    monthly_recurring_revenue_usd: float
    operating_expenses_usd: float
    net_operating_profit_usd: float
    fraud_blocks_count: int
    operating_stage: str
    autonomous_withdrawals: str
    live_settlement: str
    channels: Dict[str, Dict[str, Any]]
    milestones: List[Dict[str, Any]]


def compute_receipt_verification_signature(
    *,
    receipt_id: str,
    invoice_id: str,
    customer_id: str,
    channel: RevenueChannel,
    amount_cents: int,
    currency: str,
    provider: str,
    external_reference: str,
    secret_key: str = "QF_REVENUE_VERIFICATION_DOMAIN_V1",
) -> str:
    """Computes a deterministic HMAC-SHA256 verification signature for a payment receipt."""
    canonical = (
        f"{receipt_id}|{invoice_id}|{customer_id}|{channel.value}|"
        f"{amount_cents}|{currency.lower()}|{provider}|{external_reference}"
    )
    return hmac.new(
        secret_key.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


class QuantumFlexRevenueEngine:
    """Persistent SQLite WAL Financial Engine for the QuantumFlex $500,000 Revenue Mission."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        verification_secret: str = "QF_REVENUE_VERIFICATION_DOMAIN_V1",
        notification_hook: Optional[Callable[[str, List[str], str], None]] = None,
    ) -> None:
        default_db = REPO_ROOT / "revenue_mission_500k.db"
        self.db_path = str(db_path or default_db)
        self._verification_secret = verification_secret
        self._notification_hook = notification_hook
        self._lock = threading.Lock()
        self._init_schema()
        self._seed_channels_and_catalog()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level="IMMEDIATE")
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS revenue_channels (
                            channel_id TEXT PRIMARY KEY,
                            label TEXT NOT NULL,
                            target_cents INTEGER NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS service_catalog (
                            service_id TEXT PRIMARY KEY,
                            channel_id TEXT NOT NULL,
                            name TEXT NOT NULL,
                            base_price_cents INTEGER NOT NULL,
                            billing_model TEXT NOT NULL,
                            unit_price_cents INTEGER NOT NULL DEFAULT 0,
                            active INTEGER NOT NULL DEFAULT 1,
                            FOREIGN KEY (channel_id) REFERENCES revenue_channels(channel_id)
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS revenue_customers (
                            customer_id TEXT PRIMARY KEY,
                            email TEXT UNIQUE NOT NULL,
                            name TEXT,
                            organization TEXT,
                            created_at REAL NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS revenue_subscriptions (
                            subscription_id TEXT PRIMARY KEY,
                            customer_id TEXT NOT NULL,
                            service_id TEXT NOT NULL,
                            channel_id TEXT NOT NULL,
                            monthly_price_cents INTEGER NOT NULL,
                            status TEXT NOT NULL,
                            created_at REAL NOT NULL,
                            FOREIGN KEY (customer_id) REFERENCES revenue_customers(customer_id),
                            FOREIGN KEY (service_id) REFERENCES service_catalog(service_id),
                            FOREIGN KEY (channel_id) REFERENCES revenue_channels(channel_id)
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS api_usage_meters (
                            usage_id TEXT PRIMARY KEY,
                            customer_id TEXT NOT NULL,
                            service_id TEXT NOT NULL,
                            units_consumed INTEGER NOT NULL CHECK(units_consumed > 0),
                            recorded_at REAL NOT NULL,
                            FOREIGN KEY (customer_id) REFERENCES revenue_customers(customer_id),
                            FOREIGN KEY (service_id) REFERENCES service_catalog(service_id)
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS revenue_invoices (
                            invoice_id TEXT PRIMARY KEY,
                            customer_id TEXT NOT NULL,
                            channel_id TEXT NOT NULL,
                            service_id TEXT,
                            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
                            currency TEXT NOT NULL,
                            status TEXT NOT NULL,
                            description TEXT,
                            created_at REAL NOT NULL,
                            paid_at REAL,
                            receipt_id TEXT UNIQUE,
                            FOREIGN KEY (customer_id) REFERENCES revenue_customers(customer_id),
                            FOREIGN KEY (channel_id) REFERENCES revenue_channels(channel_id)
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS verified_transactions (
                            receipt_id TEXT PRIMARY KEY,
                            invoice_id TEXT UNIQUE NOT NULL,
                            customer_id TEXT NOT NULL,
                            channel_id TEXT NOT NULL,
                            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
                            currency TEXT NOT NULL,
                            provider TEXT NOT NULL,
                            external_reference TEXT UNIQUE NOT NULL,
                            idempotency_hash TEXT UNIQUE NOT NULL,
                            verification_signature TEXT NOT NULL,
                            verified_at REAL NOT NULL,
                            FOREIGN KEY (invoice_id) REFERENCES revenue_invoices(invoice_id),
                            FOREIGN KEY (customer_id) REFERENCES revenue_customers(customer_id),
                            FOREIGN KEY (channel_id) REFERENCES revenue_channels(channel_id)
                        )
                        """
                    )
                    # Immutable database triggers preventing modification or deletion of verified_transactions
                    conn.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_verified_tx_no_update
                        BEFORE UPDATE ON verified_transactions
                        BEGIN
                            SELECT RAISE(ABORT, 'FINANCIAL_SAFETY_VIOLATION: verified_transactions are immutable');
                        END;
                        """
                    )
                    conn.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_verified_tx_no_delete
                        BEFORE DELETE ON verified_transactions
                        BEGIN
                            SELECT RAISE(ABORT, 'FINANCIAL_SAFETY_VIOLATION: verified_transactions cannot be deleted');
                        END;
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS operating_expenses (
                            expense_id TEXT PRIMARY KEY,
                            category TEXT NOT NULL,
                            description TEXT NOT NULL,
                            amount_cents INTEGER NOT NULL CHECK(amount_cents >= 0),
                            currency TEXT NOT NULL,
                            recorded_at REAL NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS fraud_and_duplicate_blocks (
                            block_id TEXT PRIMARY KEY,
                            invoice_id TEXT,
                            external_reference TEXT,
                            reason TEXT NOT NULL,
                            blocked_at REAL NOT NULL
                        )
                        """
                    )
            finally:
                conn.close()

    def _seed_channels_and_catalog(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    for ch, target_cents in CHANNEL_TARGETS_CENTS.items():
                        conn.execute(
                            """
                            INSERT INTO revenue_channels (channel_id, label, target_cents)
                            VALUES (?, ?, ?)
                            ON CONFLICT(channel_id) DO UPDATE SET
                                label = excluded.label,
                                target_cents = excluded.target_cents
                            """,
                            (ch.value, CHANNEL_LABELS[ch], target_cents),
                        )
                    for svc in DEFAULT_SERVICE_CATALOG:
                        conn.execute(
                            """
                            INSERT INTO service_catalog (
                                service_id, channel_id, name, base_price_cents,
                                billing_model, unit_price_cents, active
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(service_id) DO UPDATE SET
                                channel_id = excluded.channel_id,
                                name = excluded.name,
                                base_price_cents = excluded.base_price_cents,
                                billing_model = excluded.billing_model,
                                unit_price_cents = excluded.unit_price_cents,
                                active = excluded.active
                            """,
                            (
                                svc.service_id,
                                svc.channel.value,
                                svc.name,
                                svc.base_price_cents,
                                svc.billing_model,
                                svc.unit_price_cents,
                                1 if svc.active else 0,
                            ),
                        )
            finally:
                conn.close()

    # ── Financial Safety Gates (Fail-Closed) ──────────────────────────────────

    def request_autonomous_withdrawal(self, amount_cents: int, destination: str) -> None:
        """Fail-closed hard stop: autonomous withdrawals are strictly disabled."""
        raise FinancialSafetyViolationError(
            "QF_FINANCIAL_FREEZE_HARD_STOP: Autonomous withdrawals and fund transfers are DISABLED "
            f"(requested {amount_cents} cents -> {destination})."
        )

    def request_live_settlement_signature(self, payload: Dict[str, Any]) -> None:
        """Fail-closed hard stop: live settlement signing is locked in STAGE_1_READ_ONLY."""
        raise FinancialSafetyViolationError(
            "QF_FINANCIAL_FREEZE_HARD_STOP: Live settlement signing is LOCKED in STAGE_1_READ_ONLY."
        )

    # ── Autonomous Service Discovery & Dynamic Pricing ────────────────────────

    def discover_services(self, channel: Optional[RevenueChannel] = None) -> List[ServiceOffering]:
        """Returns active commercial offerings from the service catalog."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                if channel is not None:
                    cur.execute(
                        """
                        SELECT service_id, channel_id, name, base_price_cents,
                               billing_model, unit_price_cents, active
                        FROM service_catalog
                        WHERE active = 1 AND channel_id = ?
                        ORDER BY base_price_cents ASC
                        """,
                        (channel.value,),
                    )
                else:
                    cur.execute(
                        """
                        SELECT service_id, channel_id, name, base_price_cents,
                               billing_model, unit_price_cents, active
                        FROM service_catalog
                        WHERE active = 1
                        ORDER BY base_price_cents ASC
                        """
                    )
                rows = cur.fetchall()
                return [
                    ServiceOffering(
                        service_id=r[0],
                        channel=RevenueChannel(r[1]),
                        name=r[2],
                        base_price_cents=int(r[3]),
                        billing_model=r[4],
                        unit_price_cents=int(r[5]),
                        active=bool(r[6]),
                    )
                    for r in rows
                ]
            finally:
                conn.close()

    def calculate_dynamic_price_cents(
        self,
        service_id: str,
        *,
        usage_units: int = 0,
        sla_tier_multiplier: float = 1.0,
        annual_commitment_discount_pct: float = 0.0,
    ) -> int:
        """Calculates deterministic dynamic service pricing in cents."""
        if usage_units < 0:
            raise ValueError("usage_units cannot be negative")
        if sla_tier_multiplier < 1.0 or sla_tier_multiplier > 5.0:
            raise ValueError("sla_tier_multiplier must be between 1.0 and 5.0")
        if annual_commitment_discount_pct < 0.0 or annual_commitment_discount_pct > 30.0:
            raise ValueError("annual_commitment_discount_pct must be between 0.0 and 30.0")

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT base_price_cents, unit_price_cents FROM service_catalog WHERE service_id = ? AND active = 1",
                    (service_id,),
                ).fetchone()
                if not row:
                    raise KeyError(f"Unknown or inactive service_id: {service_id}")
                base_cents, unit_cents = int(row[0]), int(row[1])
            finally:
                conn.close()

        subtotal = (base_cents + (usage_units * unit_cents)) * sla_tier_multiplier
        discounted = subtotal * (1.0 - (annual_commitment_discount_pct / 100.0))
        return max(1, int(round(discounted)))

    # ── Customers, Subscriptions & API Metering ───────────────────────────────

    def register_customer(
        self,
        customer_id: str,
        email: str,
        name: Optional[str] = None,
        organization: Optional[str] = None,
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO revenue_customers (customer_id, email, name, organization, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(customer_id) DO UPDATE SET
                            email = excluded.email,
                            name = coalesce(excluded.name, name),
                            organization = coalesce(excluded.organization, organization)
                        """,
                        (customer_id, email, name, organization, time.time()),
                    )
            finally:
                conn.close()

    def activate_subscription(
        self,
        subscription_id: str,
        customer_id: str,
        service_id: str,
        monthly_price_cents: Optional[int] = None,
        status: str = "ACTIVE",
    ) -> None:
        if status not in ("ACTIVE", "PAST_DUE", "CANCELLED", "TRIALING"):
            raise ValueError(f"Invalid subscription status: {status}")
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT channel_id, base_price_cents FROM service_catalog WHERE service_id = ?",
                    (service_id,),
                ).fetchone()
                if not row:
                    raise KeyError(f"Unknown service_id: {service_id}")
                channel_id, default_price = row[0], int(row[1])
                price_cents = int(monthly_price_cents if monthly_price_cents is not None else default_price)
                with conn:
                    conn.execute(
                        """
                        INSERT INTO revenue_subscriptions (
                            subscription_id, customer_id, service_id, channel_id,
                            monthly_price_cents, status, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(subscription_id) DO UPDATE SET
                            monthly_price_cents = excluded.monthly_price_cents,
                            status = excluded.status
                        """,
                        (subscription_id, customer_id, service_id, channel_id, price_cents, status, time.time()),
                    )
            finally:
                conn.close()

    def record_api_usage(
        self,
        usage_id: str,
        customer_id: str,
        service_id: str,
        units_consumed: int,
    ) -> int:
        """Records metered API usage for a customer and returns total units consumed."""
        if units_consumed <= 0:
            raise ValueError("units_consumed must be positive")
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO api_usage_meters (usage_id, customer_id, service_id, units_consumed, recorded_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (usage_id, customer_id, service_id, units_consumed, time.time()),
                    )
                row = conn.execute(
                    "SELECT COALESCE(SUM(units_consumed), 0) FROM api_usage_meters WHERE customer_id = ? AND service_id = ?",
                    (customer_id, service_id),
                ).fetchone()
                return int(row[0]) if row else units_consumed
            finally:
                conn.close()

    # ── Invoicing & Independently Verified Payment Reconciliation ─────────────

    def create_invoice(
        self,
        invoice_id: str,
        customer_id: str,
        channel: RevenueChannel,
        amount_cents: int,
        *,
        service_id: Optional[str] = None,
        currency: str = "usd",
        description: str = "",
    ) -> Dict[str, Any]:
        """Creates an OPEN invoice. Never counts toward verified revenue until reconciled."""
        if amount_cents <= 0:
            raise ValueError("Invoice amount_cents must be strictly positive")
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO revenue_invoices (
                            invoice_id, customer_id, channel_id, service_id,
                            amount_cents, currency, status, description, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)
                        """,
                        (
                            invoice_id,
                            customer_id,
                            channel.value,
                            service_id,
                            int(amount_cents),
                            currency.lower(),
                            description,
                            now,
                        ),
                    )
            finally:
                conn.close()
        return {
            "invoice_id": invoice_id,
            "customer_id": customer_id,
            "channel": channel.value,
            "amount_cents": int(amount_cents),
            "currency": currency.lower(),
            "status": "OPEN",
        }

    def _record_fraud_or_duplicate_block(
        self,
        conn: sqlite3.Connection,
        invoice_id: Optional[str],
        external_reference: Optional[str],
        reason: str,
    ) -> None:
        block_id = f"blk_{int(time.time() * 1000)}_{hashlib.sha256(f'{invoice_id}:{external_reference}:{reason}:{time.time_ns()}'.encode()).hexdigest()[:10]}"
        with conn:
            conn.execute(
                """
                INSERT INTO fraud_and_duplicate_blocks (
                    block_id, invoice_id, external_reference, reason, blocked_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (block_id, invoice_id, external_reference, reason, time.time()),
            )
        if self._notification_hook:
            try:
                self._notification_hook(
                    "Payment Verification Blocked (Fraud/Duplicate Guard)",
                    [
                        f"• *Invoice:* `{invoice_id or 'N/A'}`",
                        f"• *External Ref:* `{external_reference or 'N/A'}`",
                        f"• *Reason:* `{reason}`",
                    ],
                    "WARN",
                )
            except Exception:
                pass

    def verify_and_record_payment(
        self,
        receipt: Optional[VerifiedPaymentReceipt],
    ) -> Dict[str, Any]:
        """Reconciles an OPEN invoice against an independently verified payment receipt.

        Enforces:
          1. Receipt must be present and bear a valid HMAC-SHA256 verification signature.
          2. Invoice must exist and be in 'OPEN' state (cannot pay an already-paid invoice).
          3. Receipt customer, channel, currency, and exact amount_cents must match invoice.
          4. External payment reference and idempotency hash must be globally unique.
        """
        if receipt is None:
            raise FinancialSafetyViolationError(
                "Cannot mark invoice paid or record verified revenue without a VerifiedPaymentReceipt."
            )

        expected_sig = compute_receipt_verification_signature(
            receipt_id=receipt.receipt_id,
            invoice_id=receipt.invoice_id,
            customer_id=receipt.customer_id,
            channel=receipt.channel,
            amount_cents=receipt.amount_cents,
            currency=receipt.currency,
            provider=receipt.provider,
            external_reference=receipt.external_reference,
            secret_key=self._verification_secret,
        )

        with self._lock:
            conn = self._connect()
            try:
                if not receipt.verification_signature or not hmac.compare_digest(
                    receipt.verification_signature, expected_sig
                ):
                    self._record_fraud_or_duplicate_block(
                        conn,
                        receipt.invoice_id,
                        receipt.external_reference,
                        "INVALID_RECEIPT_SIGNATURE",
                    )
                    raise DuplicateOrFraudulentPaymentError(
                        "Payment receipt failed cryptographic signature verification."
                    )

                # Check duplicate external_reference or receipt_id first
                dup = conn.execute(
                    """
                    SELECT receipt_id FROM verified_transactions
                    WHERE receipt_id = ? OR external_reference = ? OR invoice_id = ?
                    """,
                    (receipt.receipt_id, receipt.external_reference, receipt.invoice_id),
                ).fetchone()
                if dup:
                    self._record_fraud_or_duplicate_block(
                        conn,
                        receipt.invoice_id,
                        receipt.external_reference,
                        f"DUPLICATE_PAYMENT_REPLAY (existing receipt {dup[0]})",
                    )
                    raise DuplicateOrFraudulentPaymentError(
                        f"Duplicate payment or replay detected for invoice {receipt.invoice_id} / ref {receipt.external_reference}"
                    )

                inv = conn.execute(
                    """
                    SELECT customer_id, channel_id, amount_cents, currency, status
                    FROM revenue_invoices
                    WHERE invoice_id = ?
                    """,
                    (receipt.invoice_id,),
                ).fetchone()
                if not inv:
                    self._record_fraud_or_duplicate_block(
                        conn,
                        receipt.invoice_id,
                        receipt.external_reference,
                        "UNKNOWN_INVOICE_ID",
                    )
                    raise DuplicateOrFraudulentPaymentError(
                        f"Unknown invoice_id: {receipt.invoice_id}"
                    )

                inv_customer, inv_channel, inv_amount, inv_currency, inv_status = (
                    inv[0],
                    inv[1],
                    int(inv[2]),
                    inv[3],
                    inv[4],
                )

                if inv_status != "OPEN":
                    self._record_fraud_or_duplicate_block(
                        conn,
                        receipt.invoice_id,
                        receipt.external_reference,
                        f"INVOICE_NOT_OPEN (status={inv_status})",
                    )
                    raise DuplicateOrFraudulentPaymentError(
                        f"Invoice {receipt.invoice_id} is not OPEN (status={inv_status})"
                    )

                if (
                    inv_customer != receipt.customer_id
                    or inv_channel != receipt.channel.value
                    or inv_amount != receipt.amount_cents
                    or inv_currency.lower() != receipt.currency.lower()
                ):
                    self._record_fraud_or_duplicate_block(
                        conn,
                        receipt.invoice_id,
                        receipt.external_reference,
                        "INVOICE_ATTR_MISMATCH",
                    )
                    raise DuplicateOrFraudulentPaymentError(
                        f"Receipt attributes do not match invoice {receipt.invoice_id}"
                    )

                idempotency_hash = hashlib.sha256(
                    f"{receipt.invoice_id}|{receipt.external_reference}|{receipt.amount_cents}|{receipt.currency.lower()}".encode(
                        "utf-8"
                    )
                ).hexdigest()

                with conn:
                    conn.execute(
                        """
                        INSERT INTO verified_transactions (
                            receipt_id, invoice_id, customer_id, channel_id,
                            amount_cents, currency, provider, external_reference,
                            idempotency_hash, verification_signature, verified_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            receipt.receipt_id,
                            receipt.invoice_id,
                            receipt.customer_id,
                            receipt.channel.value,
                            int(receipt.amount_cents),
                            receipt.currency.lower(),
                            receipt.provider,
                            receipt.external_reference,
                            idempotency_hash,
                            receipt.verification_signature,
                            receipt.verified_at,
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE revenue_invoices
                        SET status = 'PAID', paid_at = ?, receipt_id = ?
                        WHERE invoice_id = ?
                        """,
                        (receipt.verified_at, receipt.receipt_id, receipt.invoice_id),
                    )
            finally:
                conn.close()

        status_after = self.get_financial_hq_status()
        if self._notification_hook:
            try:
                self._notification_hook(
                    "Verified Commercial Revenue Reconciled",
                    [
                        f"• *Receipt:* `{receipt.receipt_id}` (`{receipt.provider}`)",
                        f"• *Invoice:* `{receipt.invoice_id}`",
                        f"• *Channel:* `{CHANNEL_LABELS[receipt.channel]}`",
                        f"• *Amount:* `${receipt.amount_cents / 100.0:,.2f} USD`",
                        f"• *Total Verified Revenue:* `${status_after.verified_revenue_usd:,.2f} / ${status_after.revenue_objective_usd:,.2f}` (`{status_after.target_completion_pct:.2f}%`)",
                    ],
                    "OK",
                )
            except Exception:
                pass

        return {
            "receipt_id": receipt.receipt_id,
            "invoice_id": receipt.invoice_id,
            "verified_amount_usd": receipt.amount_cents / 100.0,
            "verified_revenue_total_usd": status_after.verified_revenue_usd,
            "remaining_target_usd": status_after.remaining_target_usd,
        }

    # ── Operating Expense & Net Operating Profit Accounting ───────────────────

    def record_operating_expense(
        self,
        expense_id: str,
        category: str,
        description: str,
        amount_cents: int,
        currency: str = "usd",
    ) -> None:
        if amount_cents < 0:
            raise ValueError("Expense amount_cents cannot be negative")
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO operating_expenses (
                            expense_id, category, description, amount_cents, currency, recorded_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(expense_id) DO UPDATE SET
                            category = excluded.category,
                            description = excluded.description,
                            amount_cents = excluded.amount_cents
                        """,
                        (expense_id, category, description, int(amount_cents), currency.lower(), time.time()),
                    )
            finally:
                conn.close()

    # ── Financial HQ Telemetry & ASCII Box Renderer ───────────────────────────

    @staticmethod
    def _determine_stage(verified_usd: float) -> Tuple[str, str, float]:
        if verified_usd >= 500_000.00:
            return (
                RevenueStage.FINAL_OBJECTIVE_500K.value,
                "Final objective ($500,000.00 ACHIEVED)",
                500_000.00,
            )
        prev_stage = RevenueStage.STAGE_0_PRE_REVENUE.value
        stage_codes = [
            (1_000.00, RevenueStage.STAGE_1_1K.value, "Stage 1"),
            (10_000.00, RevenueStage.STAGE_2_10K.value, "Stage 2"),
            (50_000.00, RevenueStage.STAGE_3_50K.value, "Stage 3"),
            (100_000.00, RevenueStage.STAGE_4_100K.value, "Stage 4"),
            (250_000.00, RevenueStage.STAGE_5_250K.value, "Stage 5"),
            (500_000.00, RevenueStage.FINAL_OBJECTIVE_500K.value, "Final objective"),
        ]
        for threshold, code, label in stage_codes:
            if verified_usd < threshold:
                return prev_stage, label, threshold
            prev_stage = code
        return prev_stage, "Final objective", 500_000.00

    def get_financial_hq_status(self) -> FinancialHQStatus:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                verified_cents = int(
                    cur.execute("SELECT COALESCE(SUM(amount_cents), 0) FROM verified_transactions").fetchone()[0]
                )
                tx_count = int(
                    cur.execute("SELECT COUNT(*) FROM verified_transactions").fetchone()[0]
                )
                cust_count = int(
                    cur.execute("SELECT COUNT(*) FROM revenue_customers").fetchone()[0]
                )
                active_subs = int(
                    cur.execute(
                        "SELECT COUNT(*) FROM revenue_subscriptions WHERE status = 'ACTIVE'"
                    ).fetchone()[0]
                )
                mrr_cents = int(
                    cur.execute(
                        "SELECT COALESCE(SUM(monthly_price_cents), 0) FROM revenue_subscriptions WHERE status = 'ACTIVE'"
                    ).fetchone()[0]
                )
                expenses_cents = int(
                    cur.execute("SELECT COALESCE(SUM(amount_cents), 0) FROM operating_expenses").fetchone()[0]
                )
                fraud_blocks = int(
                    cur.execute("SELECT COUNT(*) FROM fraud_and_duplicate_blocks").fetchone()[0]
                )

                channel_rows = cur.execute(
                    """
                    SELECT rc.channel_id, rc.label, rc.target_cents,
                           COALESCE(SUM(vt.amount_cents), 0) AS collected_cents,
                           COUNT(vt.receipt_id) AS tx_count
                    FROM revenue_channels rc
                    LEFT JOIN verified_transactions vt ON rc.channel_id = vt.channel_id
                    GROUP BY rc.channel_id, rc.label, rc.target_cents
                    """
                ).fetchall()
            finally:
                conn.close()

        verified_usd = round(verified_cents / 100.0, 2)
        remaining_cents = max(0, REVENUE_OBJECTIVE_CENTS - verified_cents)
        remaining_usd = round(remaining_cents / 100.0, 2)
        completion_pct = round(
            min(100.0, (verified_cents / float(REVENUE_OBJECTIVE_CENTS)) * 100.0), 4
        )
        mrr_usd = round(mrr_cents / 100.0, 2)
        expenses_usd = round(expenses_cents / 100.0, 2)
        net_profit_usd = round((verified_cents - expenses_cents) / 100.0, 2)

        curr_stage, next_label, next_usd = self._determine_stage(verified_usd)

        channels_dict: Dict[str, Dict[str, Any]] = {}
        for ch_id, label, target_c, collected_c, ch_tx_count in channel_rows:
            t_usd = round(int(target_c) / 100.0, 2)
            c_usd = round(int(collected_c) / 100.0, 2)
            rem_usd = round(max(0.0, t_usd - c_usd), 2)
            pct = round(min(100.0, (int(collected_c) / float(int(target_c))) * 100.0), 2) if int(target_c) > 0 else 0.0
            channels_dict[ch_id] = {
                "label": label,
                "target_usd": t_usd,
                "verified_revenue_usd": c_usd,
                "remaining_usd": rem_usd,
                "completion_pct": pct,
                "verified_transactions": int(ch_tx_count),
            }

        milestones = [
            {
                "stage": label,
                "target_usd": target,
                "achieved": verified_usd >= target,
                "progress_pct": round(min(100.0, (verified_usd / target) * 100.0), 2),
            }
            for label, target in STAGE_MILESTONES_USD
        ]

        return FinancialHQStatus(
            revenue_objective_usd=REVENUE_OBJECTIVE_USD,
            verified_revenue_usd=verified_usd,
            remaining_target_usd=remaining_usd,
            target_completion_pct=completion_pct,
            current_stage=curr_stage,
            next_milestone_label=next_label,
            next_milestone_usd=next_usd,
            customers_count=cust_count,
            active_subscriptions_count=active_subs,
            verified_transactions_count=tx_count,
            monthly_recurring_revenue_usd=mrr_usd,
            operating_expenses_usd=expenses_usd,
            net_operating_profit_usd=net_profit_usd,
            fraud_blocks_count=fraud_blocks,
            operating_stage=OPERATING_STAGE_DEFAULT,
            autonomous_withdrawals=AUTONOMOUS_WITHDRAWALS_DEFAULT,
            live_settlement=LIVE_SETTLEMENT_DEFAULT,
            channels=channels_dict,
            milestones=milestones,
        )

    @staticmethod
    def _fmt_usd(amount: float) -> str:
        if amount < 0:
            return f"-${abs(amount):,.2f}"
        return f"${amount:,.2f}"

    def render_financial_hq_ascii(self) -> str:
        """Renders the canonical 40-column QUANTUMFLEX FINANCIAL HQ box."""
        st = self.get_financial_hq_status()

        def kv_line(label: str, val: str) -> str:
            # 38 inner chars: " " + label + padded val + "  "
            inner_width = 35
            pad = max(1, inner_width - len(label) - len(val))
            return f"║ {label}{' ' * pad}{val}  ║"

        def status_line(text: str) -> str:
            return f"║ {text:<36} ║"

        lines = [
            "╔══════════════════════════════════════╗",
            "║       QUANTUMFLEX FINANCIAL HQ       ║",
            "╠══════════════════════════════════════╣",
            kv_line("REVENUE OBJECTIVE", self._fmt_usd(st.revenue_objective_usd)),
            kv_line("VERIFIED REVENUE", self._fmt_usd(st.verified_revenue_usd)),
            kv_line("REMAINING TARGET", self._fmt_usd(st.remaining_target_usd)),
            kv_line("TARGET COMPLETION", f"{st.target_completion_pct:.2f}%"),
            "╠══════════════════════════════════════╣",
            kv_line("CUSTOMERS", str(st.customers_count)),
            kv_line("ACTIVE SUBSCRIPTIONS", str(st.active_subscriptions_count)),
            kv_line("VERIFIED TRANSACTIONS", str(st.verified_transactions_count)),
            kv_line("MONTHLY RECURRING REVENUE", self._fmt_usd(st.monthly_recurring_revenue_usd)),
            kv_line("OPERATING EXPENSES", self._fmt_usd(st.operating_expenses_usd)),
            kv_line("NET OPERATING PROFIT", self._fmt_usd(st.net_operating_profit_usd)),
            "╠══════════════════════════════════════╣",
            status_line(f"OPERATING STAGE: {st.operating_stage}"),
            status_line(f"AUTONOMOUS WITHDRAWALS: {st.autonomous_withdrawals}"),
            status_line(f"LIVE SETTLEMENT: {st.live_settlement}"),
            "╚══════════════════════════════════════╝",
        ]
        return "\n".join(lines)
