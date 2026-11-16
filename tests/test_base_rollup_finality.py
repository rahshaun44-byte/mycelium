"""Tests for Base Mainnet Economic Finality & Fraud Proof Challenge Period (QuantumFlex v0.9 Deliverable 3).

Verifies:
1. Clear separation between:
   - L2 transaction inclusion (sequencer soft confirmation, L2_INCLUDED)
   - L1 data availability batch publication (L1_BATCH_POSTED)
   - Fraud-proof challenge window period (CHALLENGE_WINDOW_ACTIVE)
   - Irreversible economic finality (ECONOMICALLY_FINAL)
2. Rejection of premature `CONFIRMED` states while challenge window is still active.
3. Successful economic finality only after L1 batch is posted AND challenge period passes.
"""

import pytest

from src.multi_rpc_finality_verifier import (
    L2EconomicFinalityStage,
    MultiRpcFinalityVerifier,
    ReorganizationStatus,
    RpcEndpointReceipt,
)


def test_base_mainnet_rejects_premature_confirmation_when_l1_batch_unposted():
    verifier = MultiRpcFinalityVerifier(min_quorum_providers=2, min_distinct_operators=2)

    receipts = [
        RpcEndpointReceipt(
            provider_name="alchemy",  # AWS_US_EAST_1
            tx_hash="0xbase1",
            status="0x1",
            block_number=12000,
            block_hash="0xhash1",
            confirmations=200,
            is_canonical=True,
            l1_batch_posted=False,  # Unposted
            finalized_tag_verified=False,
            challenge_window_passed=False,
        ),
        RpcEndpointReceipt(
            provider_name="quicknode",  # GCP_US_CENTRAL_1
            tx_hash="0xbase1",
            status="0x1",
            block_number=12000,
            block_hash="0xhash1",
            confirmations=200,
            is_canonical=True,
            l1_batch_posted=False,  # Unposted
            finalized_tag_verified=False,
            challenge_window_passed=False,
        ),
    ]

    res = verifier.verify_transaction_quorum(
        receipts=receipts,
        chain_id="base-mainnet-8453",
    )

    assert res.is_confirmed is False
    assert res.reorg_status == ReorganizationStatus.PENDING_FINALITY
    assert res.l2_finality_stage == L2EconomicFinalityStage.L2_INCLUDED
    assert "L2 Batch not yet finalized on Ethereum L1" in res.rejection_reason


def test_base_mainnet_rejects_premature_confirmation_during_challenge_window():
    verifier = MultiRpcFinalityVerifier(min_quorum_providers=2, min_distinct_operators=2)

    receipts = [
        RpcEndpointReceipt(
            provider_name="alchemy",
            tx_hash="0xbase2",
            status="0x1",
            block_number=12000,
            block_hash="0xhash2",
            confirmations=300,
            is_canonical=True,
            l1_batch_posted=True,  # Posted to Ethereum L1
            finalized_tag_verified=True,
            challenge_window_passed=False,  # 7-day fraud-proof dispute window still active
        ),
        RpcEndpointReceipt(
            provider_name="quicknode",
            tx_hash="0xbase2",
            status="0x1",
            block_number=12000,
            block_hash="0xhash2",
            confirmations=300,
            is_canonical=True,
            l1_batch_posted=True,
            finalized_tag_verified=True,
            challenge_window_passed=False,
        ),
    ]

    res = verifier.verify_transaction_quorum(
        receipts=receipts,
        chain_id="base-mainnet-8453",
    )

    assert res.is_confirmed is False
    assert res.reorg_status == ReorganizationStatus.PENDING_FINALITY
    assert res.l2_finality_stage == L2EconomicFinalityStage.CHALLENGE_WINDOW_ACTIVE
    assert "Fraud-proof challenge period" in res.rejection_reason


def test_base_mainnet_confirms_after_challenge_window_passed():
    verifier = MultiRpcFinalityVerifier(min_quorum_providers=2, min_distinct_operators=2)

    receipts = [
        RpcEndpointReceipt(
            provider_name="alchemy",
            tx_hash="0xbase3",
            status="0x1",
            block_number=12000,
            block_hash="0xhash3",
            confirmations=500,
            is_canonical=True,
            l1_batch_posted=True,
            finalized_tag_verified=True,
            challenge_window_passed=True,  # Dispute window expired without fraud proofs
        ),
        RpcEndpointReceipt(
            provider_name="quicknode",
            tx_hash="0xbase3",
            status="0x1",
            block_number=12000,
            block_hash="0xhash3",
            confirmations=500,
            is_canonical=True,
            l1_batch_posted=True,
            finalized_tag_verified=True,
            challenge_window_passed=True,
        ),
    ]

    res = verifier.verify_transaction_quorum(
        receipts=receipts,
        chain_id="base-mainnet-8453",
    )

    assert res.is_confirmed is True
    assert res.reorg_status == ReorganizationStatus.CANONICAL_FINAL
    assert res.l2_finality_stage == L2EconomicFinalityStage.ECONOMICALLY_FINAL
    assert res.rejection_reason is None
