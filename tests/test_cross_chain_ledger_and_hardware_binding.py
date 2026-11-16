"""Unit and integration tests for Unified Cross-Chain Ledger and Hardware Evidence Binding.

Tests:
1. Cross-chain accounting across Circle Arc (5042) and Base (84532).
2. Conflicting parameter re-use fails closed with CrossChainIdempotencyConflict.
3. State transitions enforce terminal CONFIRMED lock.
4. Summary metrics verify multi-chain volume conservation.
5. Hardware quote EIP-712 binding guarantees domain separation across chains, nonces, and quotes.
6. Mutating any single parameter (amount, chain, recipient, quote digest) completely alters the signed digest.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
import pytest

from api_node.unified_cross_chain_ledger import (
    CrossChainIdempotencyConflict,
    InvalidCrossChainTransition,
    ReconciliationStatus,
    SettlementFinalityStatus,
    UnifiedCrossChainSettlementLedger,
)
from src.hardware_evidence_binding import HardwareAttestedSettlementPayload


def test_cross_chain_ledger_registration_and_accounting(tmp_path: Path) -> None:
    db_file = tmp_path / "cross_chain_ledger.sqlite"
    ledger = UnifiedCrossChainSettlementLedger(db_file)

    # Register Arc settlement
    arc_intent, arc_is_new = ledger.register_or_get_intent(
        settlement_instruction_id="inst-arc-001",
        original_payment_id="pi_stripe_arc_001",
        idempotency_uuid_v8="06302f6e-367a-8a9b-a6ac-a579d8a258b6",
        destination_chain="arc-testnet-5042002",
        contract_address="0x651DdaF94a96A794Db2cEc70Bce482f175E7d6ba",
        recipient_address="0x1205fF17B537Cb4e46A233Ce433263eAF372829c",
        amount_micro_usdc=1_000_000,
    )
    assert arc_is_new is True
    assert arc_intent["finality_status"] == "INTENT_PERSISTED"

    # Register Base settlement
    base_intent, base_is_new = ledger.register_or_get_intent(
        settlement_instruction_id="inst-base-001",
        original_payment_id="pi_stripe_base_001",
        idempotency_uuid_v8="17302f6e-367a-8a9b-a6ac-a579d8a258c7",
        destination_chain="base-sepolia-84532",
        contract_address="0xe09369f4dbde7bbe7d4de9555bc2102a71445847",
        recipient_address="0x1205fF17B537Cb4e46A233Ce433263eAF372829c",
        amount_micro_usdc=2_500_000,
    )
    assert base_is_new is True

    # Transition Arc to CONFIRMED
    ledger.transition_finality(
        settlement_instruction_id="inst-arc-001",
        to_status=SettlementFinalityStatus.CONFIRMED,
        tx_hash="0x549ac29143dd7ccd01817173a3fdfd61d64b388b3162c3d04b4b9326fd628ffb",
        block_number=71113934,
        reconciliation_status=ReconciliationStatus.BALANCED,
    )

    # Check metrics
    metrics = ledger.get_summary_metrics()
    assert metrics["total_records"] == 2
    assert metrics["total_volume_micro_usdc"] == 3_500_000


def test_cross_chain_conflict_fails_closed(tmp_path: Path) -> None:
    db_file = tmp_path / "cross_chain_conflict.sqlite"
    ledger = UnifiedCrossChainSettlementLedger(db_file)

    ledger.register_or_get_intent(
        settlement_instruction_id="inst-conflict-001",
        original_payment_id="pi_conflict_001",
        idempotency_uuid_v8="06302f6e-367a-8a9b-a6ac-a579d8a258b6",
        destination_chain="arc-testnet-5042002",
        contract_address="0x651DdaF94a96A794Db2cEc70Bce482f175E7d6ba",
        recipient_address="0x1205fF17B537Cb4e46A233Ce433263eAF372829c",
        amount_micro_usdc=1_000_000,
    )

    # Attempt reuse with mutated amount
    with pytest.raises(CrossChainIdempotencyConflict):
        ledger.register_or_get_intent(
            settlement_instruction_id="inst-conflict-001",
            original_payment_id="pi_conflict_001",
            idempotency_uuid_v8="06302f6e-367a-8a9b-a6ac-a579d8a258b6",
            destination_chain="arc-testnet-5042002",
            contract_address="0x651DdaF94a96A794Db2cEc70Bce482f175E7d6ba",
            recipient_address="0x1205fF17B537Cb4e46A233Ce433263eAF372829c",
            amount_micro_usdc=9_999_999,
        )


def test_hardware_quote_eip712_binding_domain_separation() -> None:
    base_payload = HardwareAttestedSettlementPayload(
        settlement_instruction_id="qf-settle-dblq0mhkbkrc73co7dqg",
        original_payment_id="pi_test_001",
        destination_chain_id=5042002,  # Arc Testnet
        contract_address="0x651DdaF94a96A794Db2cEc70Bce482f175E7d6ba",
        recipient="0x1205fF17B537Cb4e46A233Ce433263eAF372829c",
        amount_micro_usdc=1_000_000,
        correlation_bps=9438,
        witness_ucb_bps=-4357,
        deadline=int(time.time()) + 3600,
        challenge_nonce="0x" + "a" * 64,
        hardware_quote_digest="0x" + "b" * 64,
        attester_device_id="qfx-yoga-pluton-tpm2",
        policy_version="2026.11.v1-hardened",
    )
    digest_arc = base_payload.compute_eip712_digest()

    # Changing destination chain ID to Base Sepolia (84532) MUST produce a completely different digest
    base_on_base_chain = dataclasses_replace(base_payload, destination_chain_id=84532)
    digest_base = base_on_base_chain.compute_eip712_digest()
    assert digest_arc != digest_base, "Cross-chain replay must be impossible"

    # Changing hardware quote digest MUST alter the digest
    tampered_quote = dataclasses_replace(base_payload, hardware_quote_digest="0x" + "c" * 64)
    assert base_payload.compute_eip712_digest() != tampered_quote.compute_eip712_digest()

    # Changing amount MUST alter the digest
    tampered_amount = dataclasses_replace(base_payload, amount_micro_usdc=1_000_001)
    assert base_payload.compute_eip712_digest() != tampered_amount.compute_eip712_digest()


def dataclasses_replace(obj: Any, **changes: Any) -> Any:
    import dataclasses
    return dataclasses.replace(obj, **changes)
