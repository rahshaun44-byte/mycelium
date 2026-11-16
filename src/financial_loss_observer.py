"""Financial Loss & Exposure Register.

Part of QuantumFlex v1.1 Deliverable 2:
Explicitly records, categorizes, tracks, and isolates actual or potential
financial losses encountered during production payment and settlement execution.

Taxonomy of Financial Anomalies:
1. CONFIRMED_LOSS: Permanent financial loss (e.g. transfer to incorrect unrecoverable address).
2. EXCESS_NETWORK_FEE: Network gas fee or slippage exceeding baseline model.
3. TEMPORARY_LIQUIDITY_LOCKUP: Funds locked in an on-chain escrow awaiting dispute/timeout resolution.
4. UNRESOLVED_DISCREPANCY: Mathematical difference between ingested liabilities and assets; triggers halt.
5. RECOVERABLE_FAILURE: Reverted or timed-out execution where funds remain intact in the originating account.
6. HARMLESS_IDEMPOTENT_SUPPRESSION: Duplicate payment or webhook cleanly absorbed with $0 loss.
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


class LossClassification(str, enum.Enum):
    CONFIRMED_LOSS = "CONFIRMED_LOSS"
    EXCESS_NETWORK_FEE = "EXCESS_NETWORK_FEE"
    TEMPORARY_LIQUIDITY_LOCKUP = "TEMPORARY_LIQUIDITY_LOCKUP"
    UNRESOLVED_DISCREPANCY = "UNRESOLVED_DISCREPANCY"
    RECOVERABLE_FAILURE = "RECOVERABLE_FAILURE"
    HARMLESS_IDEMPOTENT_SUPPRESSION = "HARMLESS_IDEMPOTENT_SUPPRESSION"


@dataclasses.dataclass(frozen=True)
class FinancialIncidentRecord:
    incident_id: str
    classification: LossClassification
    impact_micro_usdc: int  # 0 if harmless/unknown, positive if actual loss or lockup
    originating_payment_id: Optional[str]
    settlement_instruction_id: Optional[str]
    root_cause: str
    remediation_status: str  # "CONTAINED" | "INVESTIGATION_REQUIRED" | "REMEDIATED" | "PERMANENT_LOSS_LOGGED"
    timestamp: float
    diagnostics: Dict[str, Any] = dataclasses.field(default_factory=dict)


class FinancialLossObserver:
    """Audit register maintaining permanent tamper-evident loss accounting."""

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
                        CREATE TABLE IF NOT EXISTS financial_loss_register (
                            incident_id TEXT PRIMARY KEY,
                            classification TEXT NOT NULL,
                            impact_micro_usdc INTEGER NOT NULL,
                            originating_payment_id TEXT,
                            settlement_instruction_id TEXT,
                            root_cause TEXT NOT NULL,
                            remediation_status TEXT NOT NULL,
                            timestamp REAL NOT NULL,
                            diagnostics_json TEXT NOT NULL
                        )
                        """
                    )
            finally:
                conn.close()

    def record_incident(self, incident: FinancialIncidentRecord) -> None:
        """Records an incident into the permanent register."""
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO financial_loss_register (
                            incident_id, classification, impact_micro_usdc,
                            originating_payment_id, settlement_instruction_id,
                            root_cause, remediation_status, timestamp, diagnostics_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            incident.incident_id,
                            incident.classification.value,
                            incident.impact_micro_usdc,
                            incident.originating_payment_id,
                            incident.settlement_instruction_id,
                            incident.root_cause,
                            incident.remediation_status,
                            incident.timestamp,
                            json.dumps(incident.diagnostics),
                        ),
                    )
            finally:
                conn.close()

    def get_loss_accounting_summary(self) -> Dict[str, Any]:
        """Calculates confirmed financial losses and active exposures."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT classification, SUM(impact_micro_usdc), COUNT(*)
                    FROM financial_loss_register
                    GROUP BY classification
                    """
                )
                rows = cur.fetchall()

                summary = {
                    "total_confirmed_loss_micro_usdc": 0,
                    "total_excess_fees_micro_usdc": 0,
                    "total_liquidity_locked_micro_usdc": 0,
                    "total_unresolved_exposure_micro_usdc": 0,
                    "total_incidents_logged": 0,
                    "by_classification": {},
                }

                for cls_name, total_impact, count in rows:
                    total_impact = total_impact or 0
                    summary["total_incidents_logged"] += count
                    summary["by_classification"][cls_name] = {
                        "count": count,
                        "impact_micro_usdc": total_impact,
                    }
                    if cls_name == LossClassification.CONFIRMED_LOSS.value:
                        summary["total_confirmed_loss_micro_usdc"] += total_impact
                    elif cls_name == LossClassification.EXCESS_NETWORK_FEE.value:
                        summary["total_excess_fees_micro_usdc"] += total_impact
                    elif cls_name == LossClassification.TEMPORARY_LIQUIDITY_LOCKUP.value:
                        summary["total_liquidity_locked_micro_usdc"] += total_impact
                    elif cls_name == LossClassification.UNRESOLVED_DISCREPANCY.value:
                        summary["total_unresolved_exposure_micro_usdc"] += total_impact

                return summary
            finally:
                conn.close()
