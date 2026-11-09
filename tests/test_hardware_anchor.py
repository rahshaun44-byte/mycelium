#!/usr/bin/env python3
"""
QuantumFlex Milestone 7: Priority 2.2 — Hardware-Backed Checkpoint Anchoring Test Suite
Governing Invariant: Hardware Trust != Epistemic Authority

Verifies:
  1. Software-only checkpoint pathway produces UNANCHORED cleanly.
  2. Hardware-backed checkpoint produces ANCHORED with exact NVRAM 0x1c00010 & PCR 12 extension.
  3. Positive capability enforcement: Unauthorized callers fail closed with PermissionError.
  4. TPM unavailability fails closed when anchoring is requested (no silent downgrade).
  5. NVRAM content divergence triggers HardwareTrustState.MISMATCH.
  6. PCR 12 measurement divergence triggers HardwareTrustState.MISMATCH.
  7. Mandatory hardware anchoring enforcement (require_hardware_anchor=True).
  8. Interrupted anchoring detection (PCR extended but NV write aborted).
  9. Domain-separated PCR event digest determinism.
  10. Sequential monotonic checkpoint progression.
"""

import base64
import hashlib
import os
from pathlib import Path
import tempfile
import time
import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519

from sentinel.learning.truth_equation import (
    EpistemicCapability,
    CapabilityToken,
    AI_EXPLORATION_TOKEN,
    SENTINEL_CORE_TOKEN,
    ObservationVector,
    NoiseCalibrationThreshold,
)
from sentinel.learning.epistemic_ledger import EpistemicLedger
from sentinel.learning.ledger_checkpoint import (
    LedgerCheckpointManager,
    LedgerCheckpoint,
)
from sentinel.hardware.tpm_anchor import (
    HardwareTrustState,
    HardwareAnchorError,
    VirtualTPMState,
    TPMCheckpointAnchor,
    compute_pcr_checkpoint_event_digest,
    compute_expected_pcr_extension,
    ZERO_DIGEST_HEX,
)


@pytest.fixture
def test_ledger():
    with tempfile.TemporaryDirectory() as td:
        db_path = str(Path(td) / "hw_test_ledger.sqlite")
        ledger = EpistemicLedger(db_path=db_path)
        yield ledger


@pytest.fixture
def virtual_tpm():
    state = VirtualTPMState()
    anchor = TPMCheckpointAnchor(use_virtual=True, virtual_state=state)
    return anchor, state


def test_01_software_only_checkpoint_pathway_unanchored(test_ledger, tmp_path):
    """
    1. Software-only checkpoint pathway:
    Preserves software-only checkpoint creation without requiring TPM.
    Produces HardwareTrustState.UNANCHORED.
    """
    mgr = LedgerCheckpointManager(test_ledger, export_dir=tmp_path / "checkpoints")
    chk = mgr.create_checkpoint(anchor_hardware=False)

    assert chk.hardware_anchor.get("anchored") is False
    assert chk.hardware_anchor.get("trust_state") == HardwareTrustState.UNANCHORED.value

    valid, msg = mgr.verify_checkpoint(chk)
    assert valid is True
    assert msg == "CHECKPOINT_VERIFIED"


def test_02_hardware_anchored_checkpoint_success(test_ledger, tmp_path, virtual_tpm):
    """
    2. Successful hardware-backed checkpoint:
    Valid authorization token anchors state root to NVRAM and extends PCR 12.
    Produces HardwareTrustState.ANCHORED.
    """
    anchor, vstate = virtual_tpm
    mgr = LedgerCheckpointManager(
        test_ledger,
        export_dir=tmp_path / "checkpoints",
        hardware_anchor_adapter=anchor
    )

    # Insert sample observation
    t0 = time.time()
    thresh = NoiseCalibrationThreshold("th-hw-1", "crypto", {"acc": 0.9}, {"acc": 0.05}, {"acc": 0.5}, t0 - 1.0)
    obs = ObservationVector("obs-hw-1", "crypto", {"acc": 0.95}, "payload-h1", t0)
    test_ledger.evaluate_and_record("claim-hw-1", obs, thresh)

    chk = mgr.create_checkpoint(anchor_hardware=True, caller_auth=SENTINEL_CORE_TOKEN)

    assert chk.hardware_anchor.get("anchored") is True
    assert chk.hardware_anchor.get("trust_state") == HardwareTrustState.ANCHORED.value
    assert chk.hardware_anchor.get("tpm_nvram_index") == "0x1c00010"
    assert chk.hardware_anchor.get("nvram_digest") == chk.state_root_hash.lower()

    # Verify virtual TPM holds written state
    assert vstate.nv_indices["0x1c00010"] == bytes.fromhex(chk.state_root_hash.lower())
    assert vstate.pcr_banks[12] != f"0x{ZERO_DIGEST_HEX}"

    # Verify checkpoint
    valid, msg = mgr.verify_checkpoint(chk)
    assert valid is True
    assert msg == "CHECKPOINT_VERIFIED"


def test_03_hardware_anchoring_authorization_failure(test_ledger, tmp_path, virtual_tpm):
    """
    3. Positive capability enforcement:
    Proposer / untrusted agent lacking ANCHOR_HARDWARE capability fails closed with PermissionError.
    """
    anchor, _ = virtual_tpm
    mgr = LedgerCheckpointManager(
        test_ledger,
        export_dir=tmp_path / "checkpoints",
        hardware_anchor_adapter=anchor
    )

    unauthorized_token = CapabilityToken(
        principal_id="unauthorized_ai_agent",
        capabilities={EpistemicCapability.PROPOSE_HYPOTHESIS}
    )

    with pytest.raises(PermissionError, match="lacks positive ANCHOR_HARDWARE capability"):
        mgr.create_checkpoint(anchor_hardware=True, caller_auth=unauthorized_token)


def test_04_tpm_unavailability_fails_closed(test_ledger, tmp_path):
    """
    4. TPM unavailability:
    Hardware failure must NEVER silently downgrade an operation that explicitly requires hardware anchoring.
    """
    vstate = VirtualTPMState(is_available=False)
    anchor = TPMCheckpointAnchor(use_virtual=True, virtual_state=vstate)
    mgr = LedgerCheckpointManager(
        test_ledger,
        export_dir=tmp_path / "checkpoints",
        hardware_anchor_adapter=anchor
    )

    with pytest.raises(HardwareAnchorError, match="Pre-flight NVRAM read failed"):
        mgr.create_checkpoint(anchor_hardware=True, caller_auth=SENTINEL_CORE_TOKEN)


def test_05_nvram_read_mismatch_triggers_mismatch_state(test_ledger, tmp_path, virtual_tpm):
    """
    5. NVRAM divergence detection:
    If physical NVRAM content does not match state_root_hash, verification fails with HARDWARE_ANCHOR_MISMATCH.
    """
    anchor, vstate = virtual_tpm
    mgr = LedgerCheckpointManager(
        test_ledger,
        export_dir=tmp_path / "checkpoints",
        hardware_anchor_adapter=anchor
    )

    chk = mgr.create_checkpoint(anchor_hardware=True, caller_auth=SENTINEL_CORE_TOKEN)

    # Tamper with simulated NVRAM
    vstate.nv_indices["0x1c00010"] = bytes.fromhex("11" * 32)

    valid, msg = mgr.verify_checkpoint(chk)
    assert valid is False
    assert "HARDWARE_ANCHOR_MISMATCH" in msg
    assert "Physical NVRAM mismatch" in msg


def test_06_pcr_measurement_mismatch_triggers_mismatch_state(test_ledger, tmp_path, virtual_tpm):
    """
    6. PCR 12 divergence detection:
    If PCR 12 measurement diverges from expected extended value, verification fails with HARDWARE_ANCHOR_MISMATCH.
    """
    anchor, vstate = virtual_tpm
    mgr = LedgerCheckpointManager(
        test_ledger,
        export_dir=tmp_path / "checkpoints",
        hardware_anchor_adapter=anchor
    )

    chk = mgr.create_checkpoint(anchor_hardware=True, caller_auth=SENTINEL_CORE_TOKEN)

    # Tamper with PCR bank
    vstate.pcr_banks[12] = "0x" + "aa" * 32

    valid, msg = mgr.verify_checkpoint(chk)
    assert valid is False
    assert "HARDWARE_ANCHOR_MISMATCH" in msg
    assert "measurement mismatch" in msg


def test_07_mandatory_hardware_anchor_enforcement(test_ledger, tmp_path):
    """
    7. Mandatory hardware anchoring enforcement:
    If require_hardware_anchor=True, software-only (UNANCHORED) checkpoints are rejected.
    """
    mgr = LedgerCheckpointManager(test_ledger, export_dir=tmp_path / "checkpoints")
    unanchored_chk = mgr.create_checkpoint(anchor_hardware=False)

    valid, msg = mgr.verify_checkpoint(unanchored_chk, require_hardware_anchor=True)
    assert valid is False
    assert "HARDWARE_ANCHOR_MANDATORY_VIOLATION" in msg


def test_08_interrupted_anchoring_detection(test_ledger, tmp_path):
    """
    8. Interrupted anchoring:
    If PCR is extended but NV write fails, creation aborts with HardwareAnchorError.
    """
    vstate = VirtualTPMState(injected_write_error="BUS_TIMEOUT_WRITE_FAILED")
    anchor = TPMCheckpointAnchor(use_virtual=True, virtual_state=vstate)
    mgr = LedgerCheckpointManager(
        test_ledger,
        export_dir=tmp_path / "checkpoints",
        hardware_anchor_adapter=anchor
    )

    with pytest.raises(HardwareAnchorError, match="Hardware anchoring failed at NVRAM write"):
        mgr.create_checkpoint(anchor_hardware=True, caller_auth=SENTINEL_CORE_TOKEN)


def test_09_domain_separated_pcr_event_determinism():
    """
    9. Domain-separated PCR event digest determinism:
    Event digests are deterministic, domain-separated, and sensitive to sequence and state root.
    """
    root_a = "00" * 32
    root_b = "ff" * 32

    ev1 = compute_pcr_checkpoint_event_digest(root_a, 1)
    ev2 = compute_pcr_checkpoint_event_digest(root_a, 1)
    ev3 = compute_pcr_checkpoint_event_digest(root_a, 2)
    ev4 = compute_pcr_checkpoint_event_digest(root_b, 1)

    assert ev1 == ev2
    assert ev1 != ev3
    assert ev1 != ev4


def test_10_repeated_checkpoint_monotony(test_ledger, tmp_path, virtual_tpm):
    """
    10. Sequential checkpoint progression:
    Multiple sequential hardware checkpoints extend PCR 12 monotonically and update NVRAM.
    """
    anchor, vstate = virtual_tpm
    mgr = LedgerCheckpointManager(
        test_ledger,
        export_dir=tmp_path / "checkpoints",
        hardware_anchor_adapter=anchor
    )

    chk1 = mgr.create_checkpoint(anchor_hardware=True, caller_auth=SENTINEL_CORE_TOKEN)
    pcr_after_chk1 = vstate.pcr_banks[12]

    # Add observation to advance state
    t0 = time.time()
    thresh = NoiseCalibrationThreshold("th-seq-2", "crypto", {"acc": 0.9}, {"acc": 0.05}, {"acc": 0.5}, t0 - 1.0)
    obs = ObservationVector("obs-seq-2", "crypto", {"acc": 0.98}, "payload-seq2", t0)
    test_ledger.evaluate_and_record("claim-seq-2", obs, thresh)

    chk2 = mgr.create_checkpoint(anchor_hardware=True, caller_auth=SENTINEL_CORE_TOKEN)
    pcr_after_chk2 = vstate.pcr_banks[12]

    assert pcr_after_chk1 != pcr_after_chk2
    assert vstate.nv_indices["0x1c00010"] == bytes.fromhex(chk2.state_root_hash.lower())

    valid, _ = mgr.verify_checkpoint(chk2)
    assert valid is True

