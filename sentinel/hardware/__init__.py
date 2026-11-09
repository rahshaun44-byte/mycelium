"""
QuantumFlex Hardware Trust & Provenance Package (Milestone 7 Priority 2)
Governing Invariant:
  Hardware verifies provenance; Governance verifies integrity; Epistemology ratifies knowledge.
  Hardware Trust != Epistemic Authority.
"""

from sentinel.hardware.tpm_anchor import (
    HardwareTrustState,
    HardwareAnchorError,
    VirtualTPMState,
    TPMCheckpointAnchor,
    PCR_EVENT_DOMAIN_TAG,
    ZERO_DIGEST_HEX,
    compute_pcr_checkpoint_event_digest,
    compute_expected_pcr_extension,
)

__all__ = [
    "HardwareTrustState",
    "HardwareAnchorError",
    "VirtualTPMState",
    "TPMCheckpointAnchor",
    "PCR_EVENT_DOMAIN_TAG",
    "ZERO_DIGEST_HEX",
    "compute_pcr_checkpoint_event_digest",
    "compute_expected_pcr_extension",
]

