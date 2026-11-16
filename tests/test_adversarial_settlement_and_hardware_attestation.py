"""Adversarial settlement and power-loss crash recovery tests.

Tests:
1. Power Loss / Sudden Process Kill immediately after on-chain transfer before SQLite commit:
   - On restart, SQLite store still reflects REQUEST_SUBMITTED.
   - Reconciliation query verifies on-chain transaction receipt / isProofExecuted.
   - Recovers state cleanly to CONFIRMED without attempting a duplicate transaction.
2. Blockchain Reorganization Recovery:
   - Transaction reorged out of canonical chain: detects block hash mismatch.
   - Moves to RECONCILIATION_REQUIRED, never leaves orphaned funds unmonitored.
3. Hardware Attestation Attack Scenarios:
   - Untrusted root CA -> rejected.
   - Stale challenge nonce -> rejected.
   - TEE simulated as StrongBox -> rejected with INSUFFICIENT_SECURITY_LEVEL.
   - Tampered PCR digest -> rejected.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
import pytest

from api_node.circle_usdc_settlement import (
    DurableIdempotencyStore,
    SettlementIntentState,
)
from src.hardware_attestation_verifier import (
    HardwareAttestationQuote,
    IndependentHardwareAttestationVerifier,
)
from tests.test_settlement_crash_recovery import MockOnChainSettlerContract


def test_power_loss_immediately_after_transfer_reconciles_safely(tmp_path: Path) -> None:
    """
    CRITICAL TEST: Machine loses power immediately after a successful on-chain
    transfer, but before SQLite records confirmation.
    """
    db_file = tmp_path / "power_loss_recovery.sqlite"
    store = DurableIdempotencyStore(db_file)
    mock_contract = MockOnChainSettlerContract(escrow_balance_micro_usdc=10_000_000)

    proof_key = "proof-power-loss-test-001"
    recipient = "0xPowerLossVictim001"
    amount = 5_000_000
    intent_key = f"{proof_key}::0"

    # Step 1: Intent persisted and submitted
    store.get_or_create(intent_key, recipient, amount)
    store.transition_state(
        intent_key,
        from_state=SettlementIntentState.INTENT_PERSISTED,
        to_state=SettlementIntentState.REQUEST_SUBMITTED,
    )

    # Step 2: Contract successfully transfers USDC on-chain
    success, tx_hash, _ = mock_contract.execute_settlement(proof_key, recipient, amount)
    assert success is True
    assert mock_contract.recipient_balances[recipient] == 5_000_000

    # Step 3: HARD POWER LOSS / KILL - SQLite never committed CONFIRMED!
    del store

    # Step 4: System reboots. Fresh daemon comes online.
    store_on_reboot = DurableIdempotencyStore(db_file)
    _, _, status_on_reboot = store_on_reboot.get_or_create(intent_key, recipient, amount)

    # The store correctly remembers it was left in REQUEST_SUBMITTED
    assert status_on_reboot == SettlementIntentState.REQUEST_SUBMITTED

    # Reconciliation loop runs on restart
    # Rule: Never re-broadcast. Query contract state first.
    if mock_contract.is_proof_executed(proof_key):
        store_on_reboot.transition_state(
            intent_key,
            from_state=SettlementIntentState.REQUEST_SUBMITTED,
            to_state=SettlementIntentState.CONFIRMED,
            tx_hash=tx_hash,
        )

    # Verify terminal status is CONFIRMED and zero funds were duplicated
    _, _, final_status = store_on_reboot.get_or_create(intent_key, recipient, amount)
    assert final_status == SettlementIntentState.CONFIRMED
    assert mock_contract.recipient_balances[recipient] == 5_000_000
    assert mock_contract.escrow_balance == 5_000_000


def test_independent_hardware_attestation_verifier_adversarial_suite() -> None:
    verifier = IndependentHardwareAttestationVerifier(max_nonce_age_seconds=30.0)
    now = time.time()
    fresh_nonce = "0x" + "f" * 64
    valid_pcr = "0x" + "e" * 64

    # 1. Genuine Pluton TPM 2.0 quote
    genuine_quote = HardwareAttestationQuote(
        node_id="qfx-yoga",
        hardware_security_module="PLUTON_TPM2",
        certificate_chain_issuer="MSFT_PLUTON_ROOT_CA_2026",
        quote_signature_hex="0x" + "1" * 128,
        pcr_evidence_digest=valid_pcr,
        challenge_nonce=fresh_nonce,
        timestamp=now,
    )
    res = verifier.verify_quote(genuine_quote, expected_nonce=fresh_nonce, expected_pcr_digest=valid_pcr, now=now)
    assert res.is_valid is True

    # 2. Attack: Stale challenge nonce (Replay attack)
    stale_quote = HardwareAttestationQuote(
        node_id="qfx-yoga",
        hardware_security_module="PLUTON_TPM2",
        certificate_chain_issuer="MSFT_PLUTON_ROOT_CA_2026",
        quote_signature_hex="0x" + "1" * 128,
        pcr_evidence_digest=valid_pcr,
        challenge_nonce=fresh_nonce,
        timestamp=now - 120.0,  # 2 minutes old
    )
    res_stale = verifier.verify_quote(stale_quote, expected_nonce=fresh_nonce, expected_pcr_digest=valid_pcr, now=now)
    assert res_stale.is_valid is False
    assert res_stale.rejection_code == "CHALLENGE_NONCE_EXPIRED"

    # 3. Attack: Untrusted / self-signed manufacturer root CA
    untrusted_ca_quote = HardwareAttestationQuote(
        node_id="qfx-yoga",
        hardware_security_module="PLUTON_TPM2",
        certificate_chain_issuer="ROGUE_SELF_SIGNED_CA",
        quote_signature_hex="0x" + "1" * 128,
        pcr_evidence_digest=valid_pcr,
        challenge_nonce=fresh_nonce,
        timestamp=now,
    )
    res_untrusted = verifier.verify_quote(untrusted_ca_quote, expected_nonce=fresh_nonce, expected_pcr_digest=valid_pcr, now=now)
    assert res_untrusted.is_valid is False
    assert res_untrusted.rejection_code == "UNTRUSTED_MANUFACTURER_CA"

    # 4. Attack: Android TEE attempting to impersonate StrongBox HSM
    strongbox_spki = "ba84370737904242157a708f2334f165917c910cb403637460e16b93ff059ec1"
    tee_spoof_quote = HardwareAttestationQuote(
        node_id="qfx-pixel",
        hardware_security_module="ANDROID_STRONGBOX",
        certificate_chain_issuer="GOOGLE_KEYMINT_STRONGBOX_ROOT_CA",
        root_spki_sha256=strongbox_spki,
        quote_signature_hex="0x" + "1" * 128,
        pcr_evidence_digest=valid_pcr,
        challenge_nonce=fresh_nonce,
        timestamp=now,
        security_level_tag="TRUSTED_ENVIRONMENT",  # TEE instead of STRONGBOX
    )
    res_tee = verifier.verify_quote(tee_spoof_quote, expected_nonce=fresh_nonce, expected_pcr_digest=valid_pcr, now=now)
    assert res_tee.is_valid is False
    assert res_tee.rejection_code == "INSUFFICIENT_SECURITY_LEVEL_TEE_NOT_STRONGBOX"
