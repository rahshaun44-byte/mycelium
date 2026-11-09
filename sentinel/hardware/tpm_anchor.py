"""
QuantumFlex Milestone 7: Priority 2.2 — Hardware-Backed Checkpoint Anchoring
Governing Invariants:
  1. Hardware Trust != Epistemic Authority.
     (Hardware verifies provenance; Governance verifies integrity; Epistemology ratifies knowledge).
  2. Fail-Closed Hardware Trust Model:
     H in { UNANCHORED, ANCHORED, MISMATCH }
     Hardware failure must NEVER silently downgrade an operation requiring hardware anchoring.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
from typing import Any, Dict, Optional, Tuple, Union

from sentinel.learning.truth_equation import (
    CapabilityToken,
    EpistemicCapability,
    resolve_capability,
    SENTINEL_CORE_TOKEN,
)

logger = logging.getLogger("QuantumFlex.TPMAnchor")

DEFAULT_NV_INDEX = "0x1c00010"
DEFAULT_PCR_INDEX = 12
PCR_EVENT_DOMAIN_TAG = "quantumflex-checkpoint-pcr12-v1"
ZERO_DIGEST_HEX = "0" * 64


class HardwareTrustState(str, Enum):
    """
    Explicit three-state hardware trust model.
    """
    UNANCHORED = "UNANCHORED"   # Software governance authoritative, no hardware anchor requested or attached
    ANCHORED = "ANCHORED"       # Software, NVRAM 0x1c00010, and PCR 12 evidence independently agree
    MISMATCH = "MISMATCH"       # Hardware evidence diverges from software ledger state (fail-closed, investigate)


class HardwareAnchorError(Exception):
    """Raised when hardware anchoring fails or hardware mismatch is detected."""
    pass


def compute_pcr_checkpoint_event_digest(state_root_hex: str, sequence_tip: int) -> str:
    """
    Computes domain-separated measurement event digest for PCR extension.
    event = SHA256( PCR_EVENT_DOMAIN_TAG || ":" || sequence_tip || ":" || state_root_hex )
    """
    raw = f"{PCR_EVENT_DOMAIN_TAG}:{sequence_tip}:{state_root_hex.lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_expected_pcr_extension(prior_pcr_hex: str, event_digest_hex: str) -> str:
    """
    Simulates / computes expected TPM PCR extension:
    new_pcr = SHA256( prior_pcr || event_digest )
    """
    prior_bytes = bytes.fromhex(prior_pcr_hex.lower().removeprefix("0x").zfill(64))
    event_bytes = bytes.fromhex(event_digest_hex.lower().removeprefix("0x").zfill(64))
    h = hashlib.sha256(prior_bytes + event_bytes).hexdigest()
    return f"0x{h}"


@dataclass
class VirtualTPMState:
    """
    Virtual in-memory TPM state simulator for deterministic verification,
    testing fault injection, unavailability, authorization failure, and rollbacks.
    """
    nv_indices: Dict[str, bytes] = field(default_factory=dict)
    pcr_banks: Dict[int, str] = field(default_factory=lambda: {12: f"0x{ZERO_DIGEST_HEX}"})
    nv_attributes: Dict[str, str] = field(default_factory=lambda: {
        "0x1c00010": "ownerwrite|policywrite|ownerread|written"
    })
    nv_sizes: Dict[str, int] = field(default_factory=lambda: {"0x1c00010": 32})
    is_available: bool = True
    owner_auth_locked: bool = False
    injected_write_error: Optional[str] = None
    injected_extend_error: Optional[str] = None


class TPMCheckpointAnchor:
    """
    Hardware-backed anchor adapter managing NVRAM index 0x1c00010
    and PCR 12 event measurements.
    """

    def __init__(
        self,
        nv_index: str = DEFAULT_NV_INDEX,
        pcr_index: int = DEFAULT_PCR_INDEX,
        use_virtual: bool = True,
        virtual_state: Optional[VirtualTPMState] = None
    ):
        self.nv_index = nv_index.lower()
        self.pcr_index = pcr_index
        self.use_virtual = use_virtual
        self.virtual_state = virtual_state or VirtualTPMState()

    def check_authorization(self, caller_auth: Union[CapabilityToken, str, Any]) -> None:
        """
        Enforces positive ANCHOR_HARDWARE capability token requirement.
        Fail-closed: Prohibits unauthorized or untrusted callers from anchoring hardware.
        """
        token = resolve_capability(caller_auth)
        if not token.has_capability(EpistemicCapability.ANCHOR_HARDWARE):
            raise PermissionError(
                f"Authority violation: Principal '{token.principal_id}' lacks positive "
                f"ANCHOR_HARDWARE capability required for TPM anchoring."
            )

    def read_nvram_anchor(self) -> Tuple[bool, str]:
        """
        Non-destructive read of the 32-byte hash at NVRAM index 0x1c00010.
        Returns (success, hex_string_or_error).
        """
        if self.use_virtual:
            if not self.virtual_state.is_available:
                return False, "VIRTUAL_TPM_UNAVAILABLE"
            data = self.virtual_state.nv_indices.get(self.nv_index)
            if data is None:
                return True, ZERO_DIGEST_HEX
            return True, data.hex()

        try:
            res = subprocess.run(
                ["tpm2_nvread", "-C", "o", "-s", "32", self.nv_index],
                capture_output=True,
                timeout=5
            )
            if res.returncode != 0:
                return False, f"NVREAD_FAILED: {res.stderr.decode('utf-8', errors='replace').strip()}"
            if len(res.stdout) != 32:
                return False, f"NVREAD_INVALID_SIZE: expected 32 bytes, got {len(res.stdout)}"
            return True, res.stdout.hex()
        except Exception as e:
            return False, f"NVREAD_EXCEPTION: {str(e)}"

    def read_pcr_value(self) -> Tuple[bool, str]:
        """
        Reads the current SHA-256 value of PCR 12.
        Returns (success, hex_string_or_error).
        """
        if self.use_virtual:
            if not self.virtual_state.is_available:
                return False, "VIRTUAL_TPM_UNAVAILABLE"
            return True, self.virtual_state.pcr_banks.get(self.pcr_index, f"0x{ZERO_DIGEST_HEX}")

        try:
            res = subprocess.run(
                ["tpm2_pcrread", f"sha256:{self.pcr_index}"],
                capture_output=True,
                text=True,
                timeout=5
            )
            if res.returncode != 0:
                return False, f"PCRREAD_FAILED: {res.stderr.strip()}"

            for line in res.stdout.splitlines():
                line = line.strip()
                if f"{self.pcr_index}:" in line or f"{self.pcr_index} :" in line:
                    val = line.split(":", 1)[1].strip()
                    return True, val
            return False, "PCRREAD_NO_VALUE_FOUND"
        except Exception as e:
            return False, f"PCRREAD_EXCEPTION: {str(e)}"

    def extend_pcr(self, event_digest_hex: str) -> Tuple[bool, str]:
        """
        Extends PCR 12 with domain-separated measurement event.
        """
        event_clean = event_digest_hex.lower().removeprefix("0x").strip()
        if len(event_clean) != 64:
            return False, f"INVALID_EVENT_DIGEST_LENGTH: {len(event_clean)}"

        if self.use_virtual:
            if not self.virtual_state.is_available:
                return False, "VIRTUAL_TPM_UNAVAILABLE"
            if self.virtual_state.injected_extend_error:
                return False, self.virtual_state.injected_extend_error
            prior = self.virtual_state.pcr_banks.get(self.pcr_index, f"0x{ZERO_DIGEST_HEX}")
            new_pcr = compute_expected_pcr_extension(prior, event_clean)
            self.virtual_state.pcr_banks[self.pcr_index] = new_pcr
            return True, new_pcr

        try:
            cmd = ["tpm2_pcrextend", f"{self.pcr_index}:sha256={event_clean}"]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if res.returncode != 0:
                return False, f"PCREXTEND_FAILED: {res.stderr.strip()}"
            # Read back current value
            ok, pcr_val = self.read_pcr_value()
            return ok, pcr_val
        except Exception as e:
            return False, f"PCREXTEND_EXCEPTION: {str(e)}"

    def write_nvram_anchor(self, state_root_hex: str) -> Tuple[bool, str]:
        """
        Writes the 32-byte state root hash into NVRAM index 0x1c00010 using owner hierarchy.
        Performs read-back verification.
        """
        state_root_clean = state_root_hex.lower().removeprefix("0x").strip()
        if len(state_root_clean) != 64:
            return False, f"INVALID_STATE_ROOT_LENGTH: expected 64 hex chars, got {len(state_root_clean)}"

        payload_bytes = bytes.fromhex(state_root_clean)

        if self.use_virtual:
            if not self.virtual_state.is_available:
                return False, "VIRTUAL_TPM_UNAVAILABLE"
            if self.virtual_state.owner_auth_locked:
                return False, "TPM_OWNER_AUTH_LOCKED"
            if self.virtual_state.injected_write_error:
                return False, self.virtual_state.injected_write_error
            self.virtual_state.nv_indices[self.nv_index] = payload_bytes
            return True, "NVWRITE_SUCCESS"

        try:
            cmd = ["tpm2_nvwrite", "-C", "o", "-s", "32", self.nv_index]
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE
            )
            _, stderr = proc.communicate(input=payload_bytes, timeout=5)
            if proc.returncode != 0:
                return False, f"NVWRITE_FAILED: {stderr.decode('utf-8', errors='replace').strip()}"

            # Read-back verification
            read_ok, current_hex = self.read_nvram_anchor()
            if not read_ok:
                return False, f"NVWRITE_READBACK_FAILED: {current_hex}"
            if current_hex.lower() != state_root_clean:
                return False, f"NVWRITE_READBACK_MISMATCH: wrote {state_root_clean} != read {current_hex}"

            return True, "NVWRITE_SUCCESS"
        except Exception as e:
            return False, f"NVWRITE_EXCEPTION: {str(e)}"

    def execute_hardware_anchoring(
        self,
        state_root_hex: str,
        sequence_tip: int,
        caller_auth: Union[CapabilityToken, str, Any] = SENTINEL_CORE_TOKEN
    ) -> Dict[str, Any]:
        """
        Full coordinated hardware anchoring workflow:
        1. Verifies positive caller capability token.
        2. Pre-flight check: reads current NVRAM and PCR 12 values.
        3. Computes domain-separated PCR event measurement.
        4. Extends PCR 12.
        5. Writes state root hash to NVRAM index 0x1c00010.
        6. Verifies exact read-back consistency.
        Fails closed on any error (never returns false success).
        """
        # Step 1: Authorization
        self.check_authorization(caller_auth)

        # Step 2: Pre-flight check
        nv_ok, prior_nv = self.read_nvram_anchor()
        if not nv_ok:
            raise HardwareAnchorError(f"Pre-flight NVRAM read failed: {prior_nv}")

        pcr_ok, prior_pcr = self.read_pcr_value()
        if not pcr_ok:
            raise HardwareAnchorError(f"Pre-flight PCR read failed: {prior_pcr}")

        # Step 3: Domain-separated event digest
        event_digest = compute_pcr_checkpoint_event_digest(state_root_hex, sequence_tip)
        expected_pcr = compute_expected_pcr_extension(prior_pcr, event_digest)

        # Step 4: Extend PCR 12
        pcr_ext_ok, extended_pcr = self.extend_pcr(event_digest)
        if not pcr_ext_ok:
            raise HardwareAnchorError(f"Hardware anchoring failed at PCR extension: {extended_pcr}")

        # Step 5: Write NVRAM index 0x1c00010
        nv_write_ok, write_msg = self.write_nvram_anchor(state_root_hex)
        if not nv_write_ok:
            raise HardwareAnchorError(
                f"Hardware anchoring failed at NVRAM write (interrupted state, PCR extended): {write_msg}"
            )

        # Step 6: Final verification
        final_nv_ok, final_nv = self.read_nvram_anchor()
        if not final_nv_ok or final_nv.lower() != state_root_hex.lower():
            raise HardwareAnchorError(
                f"Hardware anchoring post-write verification mismatch: NVRAM {final_nv} != {state_root_hex}"
            )

        return {
            "trust_state": HardwareTrustState.ANCHORED.value,
            "anchored": True,
            "tpm_nvram_index": self.nv_index,
            "nvram_digest": final_nv.lower(),
            "tpm_pcr_index": self.pcr_index,
            "pcr_prior": prior_pcr,
            "pcr_event_digest": event_digest,
            "pcr_extended": extended_pcr,
            "pcr_expected": expected_pcr,
            "sequence_tip": sequence_tip,
        }

    def verify_hardware_anchor(
        self,
        checkpoint_data: Dict[str, Any],
        live_nv_override: Optional[str] = None,
        live_pcr_override: Optional[str] = None
    ) -> Tuple[HardwareTrustState, str]:
        """
        Independent verification of hardware anchor evidence against live or provided state.
        Returns (HardwareTrustState, detail_message).
        """
        hw_meta = checkpoint_data.get("hardware_anchor", {})
        is_anchored_claimed = hw_meta.get("anchored", False)
        state_root_expected = checkpoint_data.get("state_root_hash", "").lower()

        # If checkpoint did not request or claim hardware anchoring
        if not is_anchored_claimed:
            return HardwareTrustState.UNANCHORED, "Checkpoint is software-governed (UNANCHORED)"

        # Check expected fields in hardware_anchor metadata
        claimed_nv = hw_meta.get("nvram_digest", "").lower()
        if claimed_nv != state_root_expected:
            return HardwareTrustState.MISMATCH, (
                f"Metadata divergence: checkpoint state_root {state_root_expected} != "
                f"hardware_anchor nvram_digest {claimed_nv}"
            )

        # Read live NVRAM
        if live_nv_override is not None:
            live_nv = live_nv_override.lower()
            nv_ok = True
        else:
            nv_ok, live_nv_res = self.read_nvram_anchor()
            live_nv = live_nv_res.lower() if nv_ok else ""

        if not nv_ok:
            return HardwareTrustState.MISMATCH, f"Live TPM NVRAM read failed: {live_nv_res}"

        # Compare live NVRAM against expected state root
        if live_nv != state_root_expected:
            return HardwareTrustState.MISMATCH, (
                f"Physical NVRAM mismatch on {self.nv_index}: "
                f"hardware {live_nv} != expected {state_root_expected}"
            )

        # Read live PCR 12
        if live_pcr_override is not None:
            live_pcr = live_pcr_override
            pcr_ok = True
        else:
            pcr_ok, live_pcr = self.read_pcr_value()

        if not pcr_ok:
            return HardwareTrustState.MISMATCH, f"Live TPM PCR read failed: {live_pcr}"

        expected_pcr = hw_meta.get("pcr_extended")
        if expected_pcr:
            clean_live_pcr = live_pcr.lower().removeprefix("0x")
            clean_expected_pcr = expected_pcr.lower().removeprefix("0x")
            if clean_live_pcr != clean_expected_pcr:
                return HardwareTrustState.MISMATCH, (
                    f"PCR {self.pcr_index} measurement mismatch: "
                    f"live {clean_live_pcr} != expected {clean_expected_pcr}"
                )

        return HardwareTrustState.ANCHORED, "Hardware anchor verified: NVRAM and PCR evidence match state root"
