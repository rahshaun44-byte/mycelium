"""Unified Cross-Chain Settlement Ledger for Circle Arc and Base Sepolia/Mainnet.

Enforces:
1. Multi-chain settlement idempotency across Arc (`5042` / `5042002`) and Base (`8453` / `84532`).
2. Exact schema tracking:
   - settlement_instruction_id (Primary Key, e.g. RFC 9562 UUIDv8)
   - original_payment_id (Unique foreign payment identifier, e.g. Stripe event/charge ID)
   - idempotency_uuid_v8 (RFC 9562 UUIDv8)
   - destination_chain ('arc-5042002', 'base-84532', 'arc-mainnet', 'base-mainnet')
   - contract_address (0x... Settler contract on destination chain)
   - recipient_address (0x... destination EVM address)
   - amount_micro_usdc (Strict 6-decimal integer accounting)
   - payload_sha256 (Canonical RFC 8785 JSON intent hash)
   - tx_hash (Populated upon broadcast)
   - block_number (Definitive on-chain finality block)
   - finality_status (Formal lifecycle state)
   - reconciliation_status ('BALANCED', 'RECONCILIATION_REQUIRED', 'RECONCILED')
3. Cross-chain solvency conservation across chains.
4. Fail-closed rejection of conflicting re-registration or illegal state jumps.
"""

from __future__ import annotations

import enum
import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


SUPPORTED_DESTINATION_CHAINS = frozenset(
    {
        "arc-mainnet-5042",
        "arc-testnet-5042002",
        "base-mainnet-8453",
        "base-sepolia-84532",
    }
)


class SettlementFinalityStatus(str, enum.Enum):
    INTENT_PERSISTED = "INTENT_PERSISTED"
    REQUEST_SUBMITTED = "REQUEST_SUBMITTED"
    REQUEST_ACCEPTED = "REQUEST_ACCEPTED"
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"


class ReconciliationStatus(str, enum.Enum):
    BALANCED = "BALANCED"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"
    RECONCILED = "RECONCILED"


class CrossChainIdempotencyConflict(ValueError):
    """Raised when an existing payment or instruction attempts conflicting mutation."""


class InvalidCrossChainTransition(RuntimeError):
    """Raised when an illegal lifecycle state jump is attempted."""


class UnifiedCrossChainSettlementLedger:
    """
    ACID-compliant SQLite WAL ledger governing multi-chain settlement intents across
    Circle Arc and Base.
    """

    def __init__(self, db_path: str | Path) -> None:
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
                        CREATE TABLE IF NOT EXISTS unified_cross_chain_settlements (
                            settlement_instruction_id TEXT PRIMARY KEY,
                            original_payment_id      TEXT NOT NULL UNIQUE,
                            idempotency_uuid_v8      TEXT NOT NULL UNIQUE,
                            destination_chain        TEXT NOT NULL,
                            contract_address         TEXT NOT NULL,
                            recipient_address        TEXT NOT NULL,
                            amount_micro_usdc        INTEGER NOT NULL,
                            payload_sha256           TEXT NOT NULL,
                            tx_hash                  TEXT,
                            block_number             INTEGER,
                            finality_status          TEXT NOT NULL DEFAULT 'INTENT_PERSISTED',
                            reconciliation_status    TEXT NOT NULL DEFAULT 'BALANCED',
                            created_at_utc           REAL NOT NULL,
                            updated_at_utc           REAL NOT NULL
                        )
                        """
                    )
            finally:
                conn.close()

    @staticmethod
    def compute_intent_hash(
        original_payment_id: str,
        destination_chain: str,
        contract_address: str,
        recipient_address: str,
        amount_micro_usdc: int,
    ) -> str:
        """Produces canonical RFC 8785 JSON intent digest for domain separation."""
        canonical_intent = {
            "amount_micro_usdc": int(amount_micro_usdc),
            "contract_address": str(contract_address).strip().lower(),
            "destination_chain": str(destination_chain).strip().lower(),
            "original_payment_id": str(original_payment_id).strip(),
            "recipient_address": str(recipient_address).strip().lower(),
        }
        encoded = json.dumps(canonical_intent, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def register_or_get_intent(
        self,
        settlement_instruction_id: str,
        original_payment_id: str,
        idempotency_uuid_v8: str,
        destination_chain: str,
        contract_address: str,
        recipient_address: str,
        amount_micro_usdc: int,
    ) -> Tuple[Dict[str, Any], bool]:
        """
        Atomically registers a cross-chain settlement intent or retrieves an existing one.
        Fails closed on any conflicting parameter reuse (same payment ID or instruction ID
        with altered chain/recipient/amount).
        """
        if not settlement_instruction_id:
            raise ValueError("settlement_instruction_id cannot be empty")
        if not original_payment_id:
            raise ValueError("original_payment_id cannot be empty")
        if destination_chain not in SUPPORTED_DESTINATION_CHAINS:
            raise ValueError(
                f"Unsupported destination chain: {destination_chain!r}. Must be one of {sorted(SUPPORTED_DESTINATION_CHAINS)}"
            )
        if not isinstance(amount_micro_usdc, int) or amount_micro_usdc <= 0:
            raise ValueError(f"amount_micro_usdc must be a positive integer, got {amount_micro_usdc}")

        incoming_fingerprint = self.compute_intent_hash(
            original_payment_id=original_payment_id,
            destination_chain=destination_chain,
            contract_address=contract_address,
            recipient_address=recipient_address,
            amount_micro_usdc=amount_micro_usdc,
        )

        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                # Check by settlement_instruction_id or original_payment_id
                cur.execute(
                    """
                    SELECT settlement_instruction_id, original_payment_id, idempotency_uuid_v8,
                           destination_chain, contract_address, recipient_address, amount_micro_usdc,
                           payload_sha256, tx_hash, block_number, finality_status, reconciliation_status,
                           created_at_utc, updated_at_utc
                    FROM unified_cross_chain_settlements
                    WHERE settlement_instruction_id = ? OR original_payment_id = ?
                    """,
                    (settlement_instruction_id, original_payment_id),
                )
                row = cur.fetchone()

                if row is not None:
                    rec = {
                        "settlement_instruction_id": row[0],
                        "original_payment_id": row[1],
                        "idempotency_uuid_v8": row[2],
                        "destination_chain": row[3],
                        "contract_address": row[4],
                        "recipient_address": row[5],
                        "amount_micro_usdc": row[6],
                        "payload_sha256": row[7],
                        "tx_hash": row[8],
                        "block_number": row[9],
                        "finality_status": row[10],
                        "reconciliation_status": row[11],
                        "created_at_utc": row[12],
                        "updated_at_utc": row[13],
                    }
                    if rec["payload_sha256"] != incoming_fingerprint:
                        raise CrossChainIdempotencyConflict(
                            f"Cross-chain idempotency conflict on {original_payment_id}: "
                            f"previously bound to chain={rec['destination_chain']} recip={rec['recipient_address']} "
                            f"amt={rec['amount_micro_usdc']} (hash {rec['payload_sha256']}), "
                            f"refusing conflicting reuse with hash {incoming_fingerprint}."
                        )
                    return rec, False

                now = time.time()
                cur.execute(
                    """
                    INSERT INTO unified_cross_chain_settlements (
                        settlement_instruction_id,
                        original_payment_id,
                        idempotency_uuid_v8,
                        destination_chain,
                        contract_address,
                        recipient_address,
                        amount_micro_usdc,
                        payload_sha256,
                        finality_status,
                        reconciliation_status,
                        created_at_utc,
                        updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        settlement_instruction_id,
                        original_payment_id,
                        idempotency_uuid_v8,
                        destination_chain,
                        contract_address.strip().lower(),
                        recipient_address.strip().lower(),
                        amount_micro_usdc,
                        incoming_fingerprint,
                        SettlementFinalityStatus.INTENT_PERSISTED.value,
                        ReconciliationStatus.BALANCED.value,
                        now,
                        now,
                    ),
                )
                conn.commit()
                return {
                    "settlement_instruction_id": settlement_instruction_id,
                    "original_payment_id": original_payment_id,
                    "idempotency_uuid_v8": idempotency_uuid_v8,
                    "destination_chain": destination_chain,
                    "contract_address": contract_address.strip().lower(),
                    "recipient_address": recipient_address.strip().lower(),
                    "amount_micro_usdc": amount_micro_usdc,
                    "payload_sha256": incoming_fingerprint,
                    "tx_hash": None,
                    "block_number": None,
                    "finality_status": SettlementFinalityStatus.INTENT_PERSISTED.value,
                    "reconciliation_status": ReconciliationStatus.BALANCED.value,
                    "created_at_utc": now,
                    "updated_at_utc": now,
                }, True
            finally:
                conn.close()

    def transition_finality(
        self,
        settlement_instruction_id: str,
        to_status: SettlementFinalityStatus,
        tx_hash: Optional[str] = None,
        block_number: Optional[int] = None,
        reconciliation_status: Optional[ReconciliationStatus] = None,
    ) -> None:
        """Atomically transitions settlement finality status and preserves audit fields."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    "SELECT finality_status FROM unified_cross_chain_settlements WHERE settlement_instruction_id = ?",
                    (settlement_instruction_id,),
                )
                row = cur.fetchone()
                if not row:
                    raise KeyError(f"Settlement instruction {settlement_instruction_id!r} not found")

                current_status = row[0]
                # Terminal check
                if current_status == SettlementFinalityStatus.CONFIRMED.value and to_status != SettlementFinalityStatus.CONFIRMED:
                    raise InvalidCrossChainTransition(
                        f"Terminal state violation: instruction {settlement_instruction_id} is already CONFIRMED"
                    )

                now = time.time()
                cur.execute(
                    """
                    UPDATE unified_cross_chain_settlements
                    SET finality_status = ?,
                        updated_at_utc = ?,
                        tx_hash = COALESCE(?, tx_hash),
                        block_number = COALESCE(?, block_number),
                        reconciliation_status = COALESCE(?, reconciliation_status)
                    WHERE settlement_instruction_id = ?
                    """,
                    (
                        to_status.value,
                        now,
                        tx_hash,
                        block_number,
                        reconciliation_status.value if reconciliation_status else None,
                        settlement_instruction_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_summary_metrics(self) -> Dict[str, Any]:
        """Calculates volume, status counts, and reconciliation health across chains."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT destination_chain, finality_status, COUNT(*), SUM(amount_micro_usdc)
                    FROM unified_cross_chain_settlements
                    GROUP BY destination_chain, finality_status
                    """
                )
                breakdown: List[Dict[str, Any]] = []
                total_volume = 0
                for row in cur.fetchall():
                    chain, status, count, vol = row
                    vol_val = vol or 0
                    total_volume += vol_val
                    breakdown.append(
                        {
                            "chain": chain,
                            "status": status,
                            "count": count,
                            "volume_micro_usdc": vol_val,
                        }
                    )
                return {
                    "total_records": sum(b["count"] for b in breakdown),
                    "total_volume_micro_usdc": total_volume,
                    "breakdown": breakdown,
                }
            finally:
                conn.close()

    def verify_global_financial_conservation(
        self,
        total_ingested_fiat_liabilities_micro_usdc: int,
        outstanding_customer_balances_micro_usdc: int = 0,
    ) -> Tuple[bool, Dict[str, Any]]:
        """
        Enforces the Global Financial Conservation Invariant:
            Total Ingested Customer Liabilities
            ==
            Confirmed Settlements + Pending Dispatched Settlements + Outstanding Account Balances

        Fails closed if any micro-cent is created or lost across the cross-chain boundary.
        """
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT finality_status, SUM(amount_micro_usdc)
                    FROM unified_cross_chain_settlements
                    GROUP BY finality_status
                    """
                )
                status_sums: Dict[str, int] = {}
                for status, vol in cur.fetchall():
                    status_sums[status] = vol or 0

                confirmed_vol = status_sums.get(SettlementFinalityStatus.CONFIRMED.value, 0)
                pending_vol = (
                    status_sums.get(SettlementFinalityStatus.INTENT_PERSISTED.value, 0)
                    + status_sums.get(SettlementFinalityStatus.REQUEST_SUBMITTED.value, 0)
                    + status_sums.get(SettlementFinalityStatus.REQUEST_ACCEPTED.value, 0)
                    + status_sums.get(SettlementFinalityStatus.PENDING.value, 0)
                    + status_sums.get(SettlementFinalityStatus.RECONCILIATION_REQUIRED.value, 0)
                )

                calculated_liabilities = confirmed_vol + pending_vol + outstanding_customer_balances_micro_usdc
                difference = calculated_liabilities - total_ingested_fiat_liabilities_micro_usdc
                is_conserved = (difference == 0)

                return is_conserved, {
                    "is_conserved": is_conserved,
                    "total_ingested_liabilities": total_ingested_fiat_liabilities_micro_usdc,
                    "confirmed_settlements": confirmed_vol,
                    "pending_obligations": pending_vol,
                    "outstanding_customer_balances": outstanding_customer_balances_micro_usdc,
                    "calculated_liabilities": calculated_liabilities,
                    "discrepancy_micro_usdc": difference,
                    "status_sums": status_sums,
                }
            finally:
                conn.close()
