"""Empirical Financial Observer.

Part of QuantumFlex v1.1 (Empirical Financial Operations).

ARCHITECTURAL INVARIANT:
The Observer is strictly READ-ONLY and OBSERVATIONAL.
It records operational telemetries, latencies, state transitions, fee realities,
and RPC divergences. It has NO AUTHORITY to dispatch or alter settlement execution.

Records:
1. Payment Telemetry:
   - actual Stripe payment amount (cents & micro-units)
   - authorization timestamp, capture timestamp, webhook delivery latency
   - duplicate webhook counts
   - dispute/chargeback flags
2. Settlement Telemetry:
   - instruction creation timestamp, submission timestamp, blockchain inclusion latency
   - finality confirmation latency
   - actual recipient balance delta
   - actual gas fees consumed (Wei & equivalent micro-USDC)
3. Infrastructure Telemetry:
   - RPC disagreement events
   - RPC provider latencies & timeouts
   - Hardware quote verification latencies
   - SQLite WAL sync durations
4. Financial Balance Telemetry:
   - Cumulative ingested fiat
   - Cumulative settled on-chain USDC
   - Cumulative refunded
   - Outstanding escrow liabilities
"""

from __future__ import annotations

import dataclasses
import enum
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class EnvironmentProvenance(str, enum.Enum):
    SIMULATED = "SIMULATED"
    STRIPE_TEST = "STRIPE_TEST"
    STRIPE_LIVE = "STRIPE_LIVE"
    BLOCKCHAIN_TESTNET = "BLOCKCHAIN_TESTNET"
    BLOCKCHAIN_MAINNET = "BLOCKCHAIN_MAINNET"


@dataclasses.dataclass(frozen=True)
class PaymentObservation:
    payment_id: str
    amount_cents: int
    amount_micro_usdc: int
    auth_timestamp: float
    capture_timestamp: float
    webhook_received_timestamp: float
    webhook_latency_ms: float
    duplicate_count: int = 0
    is_disputed: bool = False
    environment: EnvironmentProvenance = EnvironmentProvenance.SIMULATED
    fee_cents: int = 0
    fee_micro_usdc: int = 0
    net_cents: int = 0
    net_micro_usdc: int = 0
    stripe_transaction_id: Optional[str] = None
    details: Dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class SettlementObservation:
    instruction_id: str
    destination_chain: str
    tx_hash: Optional[str]
    creation_timestamp: float
    submission_timestamp: Optional[float]
    inclusion_timestamp: Optional[float]
    finality_timestamp: Optional[float]
    inclusion_latency_ms: Optional[float]
    finality_latency_ms: Optional[float]
    gas_used: Optional[int]
    gas_fee_micro_usdc: Optional[int]
    recipient_balance_delta_micro_usdc: Optional[int]
    environment: EnvironmentProvenance = EnvironmentProvenance.SIMULATED
    details: Dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class InfrastructureIncidentObservation:
    incident_id: str
    incident_type: str  # "RPC_DISAGREEMENT" | "RPC_TIMEOUT" | "HARDWARE_REJECTION" | "WAL_CORRUPTION"
    timestamp: float
    severity: str        # "INFO" | "WARNING" | "CRITICAL"
    chain_id: Optional[str]
    affected_instruction_id: Optional[str]
    environment: EnvironmentProvenance = EnvironmentProvenance.SIMULATED
    diagnostics: Dict[str, Any] = dataclasses.field(default_factory=dict)


class EmpiricalFinancialObserver:
    """Read-only telemetric observer recording real-world operational facts."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = str(db_path)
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
                        CREATE TABLE IF NOT EXISTS empirical_payment_observations (
                            payment_id TEXT PRIMARY KEY,
                            amount_cents INTEGER NOT NULL,
                            amount_micro_usdc INTEGER NOT NULL,
                            fee_cents INTEGER NOT NULL DEFAULT 0,
                            fee_micro_usdc INTEGER NOT NULL DEFAULT 0,
                            net_cents INTEGER NOT NULL DEFAULT 0,
                            net_micro_usdc INTEGER NOT NULL DEFAULT 0,
                            stripe_transaction_id TEXT,
                            auth_timestamp REAL NOT NULL,
                            capture_timestamp REAL NOT NULL,
                            webhook_received_timestamp REAL NOT NULL,
                            webhook_latency_ms REAL NOT NULL,
                            duplicate_count INTEGER NOT NULL,
                            is_disputed INTEGER NOT NULL,
                            environment TEXT NOT NULL DEFAULT 'SIMULATED',
                            details_json TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_payment_env ON empirical_payment_observations(environment)"
                    )

                    # Dynamic column migration for fee tracking
                    cur = conn.cursor()
                    cur.execute("PRAGMA table_info(empirical_payment_observations)")
                    existing_cols = {row[1] for row in cur.fetchall()}
                    for col_name, col_def in [
                        ("fee_cents", "INTEGER NOT NULL DEFAULT 0"),
                        ("fee_micro_usdc", "INTEGER NOT NULL DEFAULT 0"),
                        ("net_cents", "INTEGER NOT NULL DEFAULT 0"),
                        ("net_micro_usdc", "INTEGER NOT NULL DEFAULT 0"),
                        ("stripe_transaction_id", "TEXT"),
                    ]:
                        if col_name not in existing_cols:
                            conn.execute(f"ALTER TABLE empirical_payment_observations ADD COLUMN {col_name} {col_def}")
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS empirical_settlement_observations (
                            instruction_id TEXT PRIMARY KEY,
                            destination_chain TEXT NOT NULL,
                            tx_hash TEXT,
                            creation_timestamp REAL NOT NULL,
                            submission_timestamp REAL,
                            inclusion_timestamp REAL,
                            finality_timestamp REAL,
                            inclusion_latency_ms REAL,
                            finality_latency_ms REAL,
                            gas_used INTEGER,
                            gas_fee_micro_usdc INTEGER,
                            recipient_balance_delta_micro_usdc INTEGER,
                            environment TEXT NOT NULL DEFAULT 'SIMULATED',
                            details_json TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_settlement_env ON empirical_settlement_observations(environment)"
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS empirical_infrastructure_incidents (
                            incident_id TEXT PRIMARY KEY,
                            incident_type TEXT NOT NULL,
                            timestamp REAL NOT NULL,
                            severity TEXT NOT NULL,
                            chain_id TEXT,
                            affected_instruction_id TEXT,
                            environment TEXT NOT NULL DEFAULT 'SIMULATED',
                            diagnostics_json TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_incident_env ON empirical_infrastructure_incidents(environment)"
                    )
            finally:
                conn.close()

    def record_payment_observation(self, obs: PaymentObservation) -> None:
        """Logs real payment event telemetry."""
        with self._lock:
            conn = self._connect()
            try:
                env_str = obs.environment.value if isinstance(obs.environment, EnvironmentProvenance) else str(obs.environment)
                with conn:
                    conn.execute(
                        """
                        INSERT INTO empirical_payment_observations (
                            payment_id, amount_cents, amount_micro_usdc,
                            fee_cents, fee_micro_usdc, net_cents, net_micro_usdc, stripe_transaction_id,
                            auth_timestamp, capture_timestamp, webhook_received_timestamp,
                            webhook_latency_ms, duplicate_count, is_disputed, environment, details_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(payment_id) DO UPDATE SET
                            duplicate_count = duplicate_count + 1,
                            fee_cents = coalesce(excluded.fee_cents, fee_cents),
                            fee_micro_usdc = coalesce(excluded.fee_micro_usdc, fee_micro_usdc),
                            net_cents = coalesce(excluded.net_cents, net_cents),
                            net_micro_usdc = coalesce(excluded.net_micro_usdc, net_micro_usdc),
                            stripe_transaction_id = coalesce(excluded.stripe_transaction_id, stripe_transaction_id),
                            is_disputed = excluded.is_disputed,
                            environment = excluded.environment,
                            details_json = excluded.details_json
                        """,
                        (
                            obs.payment_id,
                            obs.amount_cents,
                            obs.amount_micro_usdc,
                            obs.fee_cents,
                            obs.fee_micro_usdc,
                            obs.net_cents,
                            obs.net_micro_usdc,
                            obs.stripe_transaction_id,
                            obs.auth_timestamp,
                            obs.capture_timestamp,
                            obs.webhook_received_timestamp,
                            obs.webhook_latency_ms,
                            obs.duplicate_count,
                            1 if obs.is_disputed else 0,
                            env_str,
                            json.dumps(obs.details),
                        ),
                    )
            finally:
                conn.close()

    def record_settlement_observation(self, obs: SettlementObservation) -> None:
        """Logs real blockchain settlement telemetry."""
        with self._lock:
            conn = self._connect()
            try:
                env_str = obs.environment.value if isinstance(obs.environment, EnvironmentProvenance) else str(obs.environment)
                with conn:
                    conn.execute(
                        """
                        INSERT INTO empirical_settlement_observations (
                            instruction_id, destination_chain, tx_hash,
                            creation_timestamp, submission_timestamp, inclusion_timestamp,
                            finality_timestamp, inclusion_latency_ms, finality_latency_ms,
                            gas_used, gas_fee_micro_usdc, recipient_balance_delta_micro_usdc,
                            environment, details_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(instruction_id) DO UPDATE SET
                            tx_hash = coalesce(excluded.tx_hash, tx_hash),
                            submission_timestamp = coalesce(excluded.submission_timestamp, submission_timestamp),
                            inclusion_timestamp = coalesce(excluded.inclusion_timestamp, inclusion_timestamp),
                            finality_timestamp = coalesce(excluded.finality_timestamp, finality_timestamp),
                            inclusion_latency_ms = coalesce(excluded.inclusion_latency_ms, inclusion_latency_ms),
                            finality_latency_ms = coalesce(excluded.finality_latency_ms, finality_latency_ms),
                            gas_used = coalesce(excluded.gas_used, gas_used),
                            gas_fee_micro_usdc = coalesce(excluded.gas_fee_micro_usdc, gas_fee_micro_usdc),
                            recipient_balance_delta_micro_usdc = coalesce(excluded.recipient_balance_delta_micro_usdc, recipient_balance_delta_micro_usdc),
                            environment = excluded.environment,
                            details_json = excluded.details_json
                        """,
                        (
                            obs.instruction_id,
                            obs.destination_chain,
                            obs.tx_hash,
                            obs.creation_timestamp,
                            obs.submission_timestamp,
                            obs.inclusion_timestamp,
                            obs.finality_timestamp,
                            obs.inclusion_latency_ms,
                            obs.finality_latency_ms,
                            obs.gas_used,
                            obs.gas_fee_micro_usdc,
                            obs.recipient_balance_delta_micro_usdc,
                            env_str,
                            json.dumps(obs.details),
                        ),
                    )
            finally:
                conn.close()

    def record_infrastructure_incident(self, inc: InfrastructureIncidentObservation) -> None:
        """Logs an unexpected infrastructure anomaly or disagreement."""
        with self._lock:
            conn = self._connect()
            try:
                env_str = inc.environment.value if isinstance(inc.environment, EnvironmentProvenance) else str(inc.environment)
                with conn:
                    conn.execute(
                        """
                        INSERT INTO empirical_infrastructure_incidents (
                            incident_id, incident_type, timestamp, severity,
                            chain_id, affected_instruction_id, environment, diagnostics_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            inc.incident_id,
                            inc.incident_type,
                            inc.timestamp,
                            inc.severity,
                            inc.chain_id,
                            inc.affected_instruction_id,
                            env_str,
                            json.dumps(inc.diagnostics),
                        ),
                    )
            finally:
                conn.close()

    def get_empirical_summary(self, environment: Optional[EnvironmentProvenance | str] = None) -> Dict[str, Any]:
        """Returns consolidated observational metrics, optionally filtered by environment."""
        env_val = environment.value if isinstance(environment, EnvironmentProvenance) else environment
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                if env_val:
                    cur.execute(
                        "SELECT COUNT(*), COALESCE(SUM(amount_micro_usdc), 0), COALESCE(SUM(duplicate_count), 0), "
                        "COALESCE(SUM(fee_micro_usdc), 0), COALESCE(SUM(net_micro_usdc), 0) "
                        "FROM empirical_payment_observations WHERE environment = ?",
                        (env_val,),
                    )
                else:
                    cur.execute(
                        "SELECT COUNT(*), COALESCE(SUM(amount_micro_usdc), 0), COALESCE(SUM(duplicate_count), 0), "
                        "COALESCE(SUM(fee_micro_usdc), 0), COALESCE(SUM(net_micro_usdc), 0) "
                        "FROM empirical_payment_observations"
                    )
                p_count, p_vol, p_dups, p_fees, p_net = cur.fetchone()

                if env_val:
                    cur.execute(
                        "SELECT COUNT(*), COALESCE(SUM(gas_fee_micro_usdc), 0), COALESCE(AVG(finality_latency_ms), 0) "
                        "FROM empirical_settlement_observations WHERE finality_timestamp IS NOT NULL AND environment = ?",
                        (env_val,),
                    )
                else:
                    cur.execute(
                        "SELECT COUNT(*), COALESCE(SUM(gas_fee_micro_usdc), 0), COALESCE(AVG(finality_latency_ms), 0) "
                        "FROM empirical_settlement_observations WHERE finality_timestamp IS NOT NULL"
                    )
                s_count, s_fees, avg_finality = cur.fetchone()

                if env_val:
                    cur.execute(
                        "SELECT COUNT(*), severity FROM empirical_infrastructure_incidents WHERE environment = ? GROUP BY severity",
                        (env_val,),
                    )
                else:
                    cur.execute(
                        "SELECT COUNT(*), severity FROM empirical_infrastructure_incidents GROUP BY severity"
                    )
                incidents_by_sev = dict(cur.fetchall())

                cur.execute(
                    "SELECT environment, COUNT(*), COALESCE(SUM(amount_micro_usdc), 0), COALESCE(SUM(fee_micro_usdc), 0), COALESCE(SUM(net_micro_usdc), 0) "
                    "FROM empirical_payment_observations GROUP BY environment"
                )
                p_by_env = {
                    r[0]: {"count": r[1], "volume_micro_usdc": r[2], "fee_micro_usdc": r[3], "net_micro_usdc": r[4]}
                    for r in cur.fetchall()
                }

                cur.execute(
                    "SELECT environment, COUNT(*), COALESCE(SUM(gas_fee_micro_usdc), 0) FROM empirical_settlement_observations GROUP BY environment"
                )
                s_by_env = {r[0]: {"count": r[1], "fees_micro_usdc": r[2]} for r in cur.fetchall()}

                return {
                    "filter_environment": env_val,
                    "total_payments_observed": p_count,
                    "total_payment_volume_micro_usdc": p_vol,
                    "total_stripe_fees_micro_usdc": p_fees,
                    "total_net_proceeds_micro_usdc": p_net,
                    "total_duplicate_webhooks": p_dups,
                    "total_finalized_settlements": s_count,
                    "total_network_gas_fees_micro_usdc": s_fees,
                    "avg_finality_latency_ms": avg_finality,
                    "incidents_by_severity": incidents_by_sev,
                    "payments_by_environment": p_by_env,
                    "settlements_by_environment": s_by_env,
                }
            finally:
                conn.close()
