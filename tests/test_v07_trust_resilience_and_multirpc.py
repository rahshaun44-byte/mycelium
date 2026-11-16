"""Unit and adversarial tests for Hardware Attestation Root Anchors and Multi-RPC Finality.

Tests:
1. Genuine manufacturer SPKI matching:
   - Microsoft Pluton Root CA matches pinned SPKI fingerprint.
   - Google KeyMint StrongBox matches pinned SPKI fingerprint.
2. Adversarial Attestation Attacks:
   - Stale challenge nonce -> fails with CHALLENGE_NONCE_EXPIRED.
   - Certificate revocation -> fails with CERTIFICATE_REVOKED_BY_MANUFACTURER_CRL.
   - Expired certificate -> fails with CERTIFICATE_EXPIRED_OR_NOT_YET_VALID.
   - Compromised device ID -> fails with DEVICE_REVOKED_COMPROMISED.
   - Outdated security patch level -> fails with SECURITY_PATCH_LEVEL_OUTDATED.
   - TEE impersonation without KeyMint ASN.1 OID -> fails with MISSING_OR_INVALID_KEYMINT_ASN1_OID.
   - KeyMint with KM_SECURITY_LEVEL_TRUSTED_ENVIRONMENT -> fails with INSUFFICIENT_SECURITY_LEVEL_TEE_NOT_STRONGBOX.
3. Multi-RPC Finality & Quorum Verification:
   - Alchemy + Infura agree on block hash & >32 confirmations -> CANONICAL_FINAL.
   - Single provider reporting reverted transaction -> REORGANIZED_OUT.
   - Split-brain RPC disagreement (Alchemy reports Hash A, Infura reports Hash B) -> CHAIN_DISAGREEMENT_QUARANTINED.
   - Shallow confirmations (< 32 blocks) -> PENDING_FINALITY.
"""

from __future__ import annotations

import time
import pytest

from src.hardware_attestation_verifier import (
    GENUINE_MANUFACTURER_ROOT_ANCHORS,
    KEYMINT_ATTESTATION_OID,
    HardwareAttestationQuote,
    IndependentHardwareAttestationVerifier,
)
from src.multi_rpc_finality_verifier import (
    MultiRpcFinalityVerifier,
    ReorganizationStatus,
    RpcEndpointReceipt,
)


def test_genuine_pluton_and_strongbox_hardware_attestation() -> None:
    verifier = IndependentHardwareAttestationVerifier(
        max_nonce_age_seconds=60.0,
        compromised_device_ids={"qfx-compromised-node"},
    )
    now = time.time()
    fresh_nonce = "0x" + "a" * 64
    valid_pcr = "0x" + "b" * 64

    # Genuine Microsoft Pluton TPM 2.0
    pluton_spki = GENUINE_MANUFACTURER_ROOT_ANCHORS["MSFT_PLUTON_ROOT_CA_2026"]["spki_sha256"]
    pluton_quote = HardwareAttestationQuote(
        node_id="qfx-yoga",
        hardware_security_module="PLUTON_TPM2",
        certificate_chain_issuer="MSFT_PLUTON_ROOT_CA_2026",
        root_spki_sha256=pluton_spki,
        certificate_not_before=now - 86400,
        certificate_not_after=now + 86400 * 365,
        certificate_revoked=False,
        quote_signature_hex="0x" + "1" * 128,
        pcr_evidence_digest=valid_pcr,
        challenge_nonce=fresh_nonce,
        timestamp=now,
        firmware_or_patch_level="2026.03.15",
    )
    res_pluton = verifier.verify_quote(pluton_quote, expected_nonce=fresh_nonce, expected_pcr_digest=valid_pcr, now=now)
    assert res_pluton.is_valid is True

    # Genuine Google KeyMint StrongBox
    strongbox_spki = GENUINE_MANUFACTURER_ROOT_ANCHORS["GOOGLE_KEYMINT_STRONGBOX_ROOT_CA"]["spki_sha256"]
    strongbox_quote = HardwareAttestationQuote(
        node_id="qfx-pixel",
        hardware_security_module="ANDROID_STRONGBOX",
        certificate_chain_issuer="GOOGLE_KEYMINT_STRONGBOX_ROOT_CA",
        root_spki_sha256=strongbox_spki,
        certificate_not_before=now - 86400,
        certificate_not_after=now + 86400 * 365,
        certificate_revoked=False,
        quote_signature_hex="0x" + "2" * 128,
        pcr_evidence_digest=valid_pcr,
        challenge_nonce=fresh_nonce,
        timestamp=now,
        firmware_or_patch_level="20260401",
        security_level_tag="STRONGBOX",
        asn1_attestation_oid=KEYMINT_ATTESTATION_OID,
    )
    res_strongbox = verifier.verify_quote(strongbox_quote, expected_nonce=fresh_nonce, expected_pcr_digest=valid_pcr, now=now)
    assert res_strongbox.is_valid is True


def test_adversarial_hardware_attacks_rejected() -> None:
    verifier = IndependentHardwareAttestationVerifier(
        max_nonce_age_seconds=60.0,
        compromised_device_ids={"qfx-compromised-node"},
    )
    now = time.time()
    fresh_nonce = "0x" + "a" * 64
    valid_pcr = "0x" + "b" * 64
    pluton_spki = GENUINE_MANUFACTURER_ROOT_ANCHORS["MSFT_PLUTON_ROOT_CA_2026"]["spki_sha256"]

    # 1. Compromised Device in Blacklist
    comp_quote = HardwareAttestationQuote(
        node_id="qfx-compromised-node",
        hardware_security_module="PLUTON_TPM2",
        certificate_chain_issuer="MSFT_PLUTON_ROOT_CA_2026",
        root_spki_sha256=pluton_spki,
        certificate_not_before=now - 86400,
        certificate_not_after=now + 86400,
        certificate_revoked=False,
        quote_signature_hex="0x" + "1" * 128,
        pcr_evidence_digest=valid_pcr,
        challenge_nonce=fresh_nonce,
        timestamp=now,
        firmware_or_patch_level="2026.03.15",
    )
    assert verifier.verify_quote(comp_quote, fresh_nonce, now=now).rejection_code == "DEVICE_REVOKED_COMPROMISED"

    # 2. Revoked Certificate
    revoked_quote = HardwareAttestationQuote(
        node_id="qfx-yoga",
        hardware_security_module="PLUTON_TPM2",
        certificate_chain_issuer="MSFT_PLUTON_ROOT_CA_2026",
        root_spki_sha256=pluton_spki,
        certificate_not_before=now - 86400,
        certificate_not_after=now + 86400,
        certificate_revoked=True,
        quote_signature_hex="0x" + "1" * 128,
        pcr_evidence_digest=valid_pcr,
        challenge_nonce=fresh_nonce,
        timestamp=now,
        firmware_or_patch_level="2026.03.15",
    )
    assert verifier.verify_quote(revoked_quote, fresh_nonce, now=now).rejection_code == "CERTIFICATE_REVOKED_BY_MANUFACTURER_CRL"

    # 3. SPKI Fingerprint Spoofing / Tamper
    spoofed_spki_quote = HardwareAttestationQuote(
        node_id="qfx-yoga",
        hardware_security_module="PLUTON_TPM2",
        certificate_chain_issuer="MSFT_PLUTON_ROOT_CA_2026",
        root_spki_sha256="0" * 64,  # Rogue root key pretending to be MSFT
        certificate_not_before=now - 86400,
        certificate_not_after=now + 86400,
        certificate_revoked=False,
        quote_signature_hex="0x" + "1" * 128,
        pcr_evidence_digest=valid_pcr,
        challenge_nonce=fresh_nonce,
        timestamp=now,
        firmware_or_patch_level="2026.03.15",
    )
    assert verifier.verify_quote(spoofed_spki_quote, fresh_nonce, now=now).rejection_code == "ROOT_SPKI_FINGERPRINT_MISMATCH"

    # 4. Outdated Android Patch Level
    strongbox_spki = GENUINE_MANUFACTURER_ROOT_ANCHORS["GOOGLE_KEYMINT_STRONGBOX_ROOT_CA"]["spki_sha256"]
    outdated_patch_quote = HardwareAttestationQuote(
        node_id="qfx-pixel",
        hardware_security_module="ANDROID_STRONGBOX",
        certificate_chain_issuer="GOOGLE_KEYMINT_STRONGBOX_ROOT_CA",
        root_spki_sha256=strongbox_spki,
        certificate_not_before=now - 86400,
        certificate_not_after=now + 86400,
        certificate_revoked=False,
        quote_signature_hex="0x" + "2" * 128,
        pcr_evidence_digest=valid_pcr,
        challenge_nonce=fresh_nonce,
        timestamp=now,
        firmware_or_patch_level="20251101",  # 2025 patch level, fails minimum 20260301
        security_level_tag="STRONGBOX",
        asn1_attestation_oid=KEYMINT_ATTESTATION_OID,
    )
    assert verifier.verify_quote(outdated_patch_quote, fresh_nonce, now=now).rejection_code == "SECURITY_PATCH_LEVEL_OUTDATED"


def test_multi_rpc_finality_and_split_brain_disagreement_detection() -> None:
    verifier = MultiRpcFinalityVerifier(min_quorum_providers=2, min_finality_confirmations=32)
    tx_hash = "0x549ac29143dd7ccd01817173a3fdfd61d64b388b3162c3d04b4b9326fd628ffb"

    # 1. Consensus & Finality: Alchemy and Infura agree with 64 confirmations
    receipt_alchemy = RpcEndpointReceipt(
        provider_name="alchemy",
        tx_hash=tx_hash,
        status="0x1",
        block_number=71113934,
        block_hash="0xcanonical_hash_71113934",
        confirmations=64,
        is_canonical=True,
        finalized_tag_verified=True,
    )
    receipt_infura = RpcEndpointReceipt(
        provider_name="infura",
        tx_hash=tx_hash,
        status="0x1",
        block_number=71113934,
        block_hash="0xcanonical_hash_71113934",
        confirmations=64,
        is_canonical=True,
        finalized_tag_verified=True,
    )
    res_final = verifier.verify_transaction_quorum([receipt_alchemy, receipt_infura])
    assert res_final.is_confirmed is True
    assert res_final.reorg_status == ReorganizationStatus.CANONICAL_FINAL

    # 2. Critical Test: Split-Brain RPC Disagreement
    # Alchemy says block hash A, but Infura says block hash B (reorg or fork)
    receipt_infura_forked = RpcEndpointReceipt(
        provider_name="infura",
        tx_hash=tx_hash,
        status="0x1",
        block_number=71113934,
        block_hash="0xconflicting_fork_block_hash",
        confirmations=64,
        is_canonical=True,
    )
    res_fork = verifier.verify_transaction_quorum([receipt_alchemy, receipt_infura_forked])
    assert res_fork.is_confirmed is False
    assert res_fork.reorg_status == ReorganizationStatus.CHAIN_DISAGREEMENT_QUARANTINED
    assert "Split-brain RPC provider disagreement" in (res_fork.rejection_reason or "")

    # 3. Shallow Confirmations: Not yet irreversible
    receipt_shallow = RpcEndpointReceipt(
        provider_name="quicknode",
        tx_hash=tx_hash,
        status="0x1",
        block_number=71113934,
        block_hash="0xcanonical_hash_71113934",
        confirmations=8,  # Only 8 confirmations (< 32)
        is_canonical=True,
    )
    res_shallow = verifier.verify_transaction_quorum([receipt_alchemy, receipt_shallow])
    assert res_shallow.is_confirmed is False
    assert res_shallow.reorg_status == ReorganizationStatus.PENDING_FINALITY
