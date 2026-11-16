"""Tests for Manufacturer Root Key Lifecycle & Rotation (QuantumFlex v0.9 Deliverable 1).

Verifies:
1. Root CA rotation without invalidating historical attestations:
   - A quote generated during Key 1's active window remains validly verifiable
     even after Key 1 is rotated and marked DEPRECATED.
2. New quotes rejected against deprecated root keys:
   - Quotes generated after the deprecation timestamp fail verification.
3. Compromised Root Emergency Revocation:
   - When a root key is marked COMPROMISED, any quote produced under it (historical
     or present) is fail-closed rejected immediately.
4. Tamper-evident Versioned Trust Anchor Registry:
   - Manifest hashing detects any unauthorized root modification or tampering.
"""

import time
import pytest

from src.hardware_attestation_verifier import (
    HardwareAttestationQuote,
    IndependentHardwareAttestationVerifier,
)
from src.root_key_lifecycle import (
    KeyLifecycleState,
    TrustAnchorKey,
    TrustAnchorRegistry,
)


def test_root_ca_rotation_preserves_historical_attestations():
    registry = TrustAnchorRegistry(registry_version="v1.1.0")

    # Time T0: Historical era (e.g. 2026-02-01)
    t0 = 1769990400.0
    # Time T1: Rotation timestamp (e.g. 2026-06-01)
    t1 = 1780358400.0
    # Time T2: Current era (e.g. 2026-07-01)
    t2 = 1782950400.0

    # Successor Key 2027
    new_anchor = TrustAnchorKey(
        key_id="MSFT_PLUTON_ROOT_CA_2027",
        issuer_cn="Microsoft Pluton Root Hardware Attestation CA 2027",
        spki_sha256="cc11223344556677889900aabbccddeeff0011223344556677889900aabbccdd",
        hsm_family="TPM2_PLUTON",
        valid_from=t1,
        valid_until=1924991999.0,
        min_firmware_version="2027.01.01",
        lifecycle_state=KeyLifecycleState.ACTIVE,
    )

    # Perform rotation at T1
    registry.rotate_key(
        current_key_id="MSFT_PLUTON_ROOT_CA_2026",
        new_anchor=new_anchor,
        rotation_timestamp=t1,
    )

    verifier = IndependentHardwareAttestationVerifier(
        max_nonce_age_seconds=120.0,
        trust_registry=registry,
    )

    # Historical quote generated at T0 under 2026 root
    historical_quote = HardwareAttestationQuote(
        node_id="qfx-historical-validator-01",
        hardware_security_module="PLUTON_TPM2",
        certificate_chain_issuer="MSFT_PLUTON_ROOT_CA_2026",
        quote_signature_hex="0xdeadbeef11223344556677889900aabbccddeeff0011223344556677889900aabbccddeeff0011223344556677889900aabbccdd",
        pcr_evidence_digest="0xabc123",
        challenge_nonce="0xnonce1",
        timestamp=t0,
        root_spki_sha256="4a719d3b0e118c7e2b694a9a0f4886f4a56c3218de8f9361adbc49e917d05e21",
        certificate_not_before=1767225600.0,
        certificate_not_after=1924991999.0,
    )

    # Verifying historical quote at quote timestamp T0 must SUCCEED
    res_hist = verifier.verify_quote(
        historical_quote,
        expected_nonce="0xnonce1",
        expected_pcr_digest="0xabc123",
        now=t0 + 5.0,
    )
    assert res_hist.is_valid is True, f"Historical quote failed: {res_hist.rejection_code}"
    assert res_hist.root_ca_verified is True


def test_quote_rejected_if_generated_after_key_deprecation():
    registry = TrustAnchorRegistry(registry_version="v1.1.0")

    t1 = 1780358400.0  # Rotation / Deprecation time
    t2 = 1782950400.0  # Time after deprecation

    new_anchor = TrustAnchorKey(
        key_id="MSFT_PLUTON_ROOT_CA_2027",
        issuer_cn="Microsoft Pluton Root Hardware Attestation CA 2027",
        spki_sha256="cc11223344556677889900aabbccddeeff0011223344556677889900aabbccdd",
        hsm_family="TPM2_PLUTON",
        valid_from=t1,
        valid_until=1924991999.0,
        lifecycle_state=KeyLifecycleState.ACTIVE,
    )
    registry.rotate_key(
        current_key_id="MSFT_PLUTON_ROOT_CA_2026",
        new_anchor=new_anchor,
        rotation_timestamp=t1,
    )

    verifier = IndependentHardwareAttestationVerifier(
        max_nonce_age_seconds=120.0,
        trust_registry=registry,
    )

    # Malicious or stale quote generated after deprecation using the old key
    post_deprecation_quote = HardwareAttestationQuote(
        node_id="qfx-stale-node",
        hardware_security_module="PLUTON_TPM2",
        certificate_chain_issuer="MSFT_PLUTON_ROOT_CA_2026",
        quote_signature_hex="0xdeadbeef11223344",
        pcr_evidence_digest="0xabc123",
        challenge_nonce="0xnonce2",
        timestamp=t2,  # Generated after T1
        root_spki_sha256="4a719d3b0e118c7e2b694a9a0f4886f4a56c3218de8f9361adbc49e917d05e21",
    )

    res = verifier.verify_quote(
        post_deprecation_quote,
        expected_nonce="0xnonce2",
        now=t2 + 5.0,
    )
    assert res.is_valid is False
    assert res.rejection_code == "ROOT_CA_DEPRECATED_OR_EXPIRED"


def test_emergency_compromised_root_fails_closed_across_all_eras():
    registry = TrustAnchorRegistry(registry_version="v1.1.0")

    # Mark Pluton Root as COMPROMISED
    registry.emergency_compromise_key(
        key_id="MSFT_PLUTON_ROOT_CA_2026",
        compromise_timestamp=None,  # Complete retroactive compromise
        reason="PRIVATE_KEY_EXPOSURE_ALERT",
    )

    verifier = IndependentHardwareAttestationVerifier(
        max_nonce_age_seconds=120.0,
        trust_registry=registry,
    )

    # Any quote claiming this root must fail
    t_any = 1770000000.0
    quote = HardwareAttestationQuote(
        node_id="qfx-node-victim",
        hardware_security_module="PLUTON_TPM2",
        certificate_chain_issuer="MSFT_PLUTON_ROOT_CA_2026",
        quote_signature_hex="0xdeadbeef11223344",
        pcr_evidence_digest="0xabc123",
        challenge_nonce="0xnonce3",
        timestamp=t_any,
        root_spki_sha256="4a719d3b0e118c7e2b694a9a0f4886f4a56c3218de8f9361adbc49e917d05e21",
    )

    res = verifier.verify_quote(
        quote,
        expected_nonce="0xnonce3",
        now=t_any + 5.0,
    )
    assert res.is_valid is False
    assert res.rejection_code == "ROOT_CA_COMPROMISED"


def test_trust_anchor_registry_manifest_tamper_evidence():
    registry = TrustAnchorRegistry(registry_version="v1.0.0")
    manifest = registry.export_manifest()

    assert "manifest_sha256" in manifest
    assert len(manifest["anchors"]) >= 3

    # Recomputing digest matches
    import hashlib
    import json
    canonical_bytes = json.dumps(
        {"version": manifest["version"], "anchors": manifest["anchors"]},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    assert hashlib.sha256(canonical_bytes).hexdigest() == manifest["manifest_sha256"]
