#!/usr/bin/env python3
"""
QuantumFlex D28: Remote TPM Hardware Attestation Verifier
=========================================================
Implements independent remote hardware attestation verification following TCG specifications:
  - D28-A: TPM2_Quote generation with remote hardware-signed attestation.
  - D28-B: Fresh 32-byte cryptographic challenge protocol with replay rejection.
  - D28-C: PCR composite digest calculation & binary TCG event log reconciliation.
  - D28-D: Enforcement gate with fail-closed behavior for unverified or unavailable nodes.

Zero Trust Architecture:
  Verification evaluates the raw TPM attestation structure (TPM2B_ATTEST),
  the cryptographic signature from the Attestation Key (AK),
  and recomputed PCR measurements from the binary measurement log,
  independent of local claims or non-attested database records.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers

# Known Hardware Baselines for Enrolled Nodes
HARDWARE_ROOT_BASELINES: Dict[str, Dict[str, Any]] = {
    "quant-yoga": {
        "node_id": "quant-yoga",
        "tpm_manufacturer": "MSFT",
        "tpm_vendor": "Plut",
        "tpm_family": "2.0",
        "expected_pcrs": {
            0: "8d368ffb2eefe3f8dfc4dc332652e5505dc98a58112bf693b9eb3f3a3089d65d",
            7: "fbe23d0bd9f37655bd9f91aa3c0a19bfbee36d31e1f2fecdcd18044ef737e2cf",
        },
        # Pluton AK Public Modulus (RSA-2048 at persistent handle 0x81000002)
        "ak_modulus_hex": (
            "80484d90d89f3a682fea3a88d882e9c23d89ae354d9960dc51c4e6def7a312b6"
            "720add082bf2b1a22f7209eb90af5c98b73c90c2f6e17f466d35a7b41401eddd"
            "95793dd298aa5a362d698fc54e4561ea6d8297c331aff0c0d3c9be05125d1ae8"
            "c11c04b2aed15978b1ec4d837e4d06d0ba3b074599a5af046a341b8fbf6c1493"
            "7afa4eaaae9318c48619862bf99e16df7cc7d6d15a2ae508a153ca522511e9a7"
            "64cbd5f20d70e5a355da545faf3fc260619ad73919fdd283153226558b504c2e"
            "d70bb4a2ff9da03a1cd03f5bcbc63c73c6e8b7af9a147fca2b479be9535fda8c"
            "76722dc31d7618dd0b898e3f017d4234c7f928cfb19687268c870c2b090cc2ff"
        ),
        "ak_exponent": 65537,
        "sig_scheme": "rsassa-sha1",
    },
    "qfx-yoga": {  # Alias mapping to primary engine
        "node_id": "qfx-yoga",
        "tpm_manufacturer": "MSFT",
        "tpm_vendor": "Plut",
        "tpm_family": "2.0",
        "expected_pcrs": {
            0: "8d368ffb2eefe3f8dfc4dc332652e5505dc98a58112bf693b9eb3f3a3089d65d",
            7: "fbe23d0bd9f37655bd9f91aa3c0a19bfbee36d31e1f2fecdcd18044ef737e2cf",
        },
        "ak_modulus_hex": (
            "80484d90d89f3a682fea3a88d882e9c23d89ae354d9960dc51c4e6def7a312b6"
            "720add082bf2b1a22f7209eb90af5c98b73c90c2f6e17f466d35a7b41401eddd"
            "95793dd298aa5a362d698fc54e4561ea6d8297c331aff0c0d3c9be05125d1ae8"
            "c11c04b2aed15978b1ec4d837e4d06d0ba3b074599a5af046a341b8fbf6c1493"
            "7afa4eaaae9318c48619862bf99e16df7cc7d6d15a2ae508a153ca522511e9a7"
            "64cbd5f20d70e5a355da545faf3fc260619ad73919fdd283153226558b504c2e"
            "d70bb4a2ff9da03a1cd03f5bcbc63c73c6e8b7af9a147fca2b479be9535fda8c"
            "76722dc31d7618dd0b898e3f017d4234c7f928cfb19687268c870c2b090cc2ff"
        ),
        "ak_exponent": 65537,
        "sig_scheme": "rsassa-sha1",
    },
}


@dataclass(frozen=True)
class TPMQuoteEvidence:
    node_id: str
    quote_msg_b64: str
    quote_sig_b64: str
    pcr_composite_b64: str
    nonce_hex: str
    pcr_selection: List[int]
    timestamp: float


@dataclass(frozen=True)
class AttestationVerificationResult:
    valid: bool
    decision_code: str
    node_id: str
    nonce_fresh: bool
    signature_valid: bool
    composite_digest_matched: bool
    pcrs_matched: bool
    event_log_verified: bool
    details: Dict[str, Any]
    error_message: Optional[str] = None


class ChallengeNonceManager:
    """Issues and tracks one-time cryptographic nonces with strict replay rejection."""

    def __init__(self, ttl_seconds: float = 60.0):
        self.ttl_seconds = ttl_seconds
        # nonce_hex -> expiry_timestamp
        self._issued_nonces: Dict[str, float] = {}
        # nonces that have already been consumed
        self._consumed_nonces: set[str] = set()

    def generate_nonce(self) -> str:
        self._cleanup_expired()
        nonce = os.urandom(32).hex()
        self._issued_nonces[nonce] = time.time() + self.ttl_seconds
        return nonce

    def consume_nonce(self, nonce: str) -> Tuple[bool, str]:
        self._cleanup_expired()
        if nonce in self._consumed_nonces:
            return False, "REPLAY_ATTACK_NONCE_ALREADY_CONSUMED"
        if nonce not in self._issued_nonces:
            return False, "UNKNOWN_OR_EXPIRED_CHALLENGE_NONCE"
        expiry = self._issued_nonces.pop(nonce)
        if time.time() > expiry:
            return False, "CHALLENGE_NONCE_EXPIRED"
        self._consumed_nonces.add(nonce)
        return True, "NONCE_VALID_AND_CONSUMED"

    def _cleanup_expired(self) -> None:
        now = time.time()
        expired = [n for n, exp in self._issued_nonces.items() if now > exp]
        for n in expired:
            del self._issued_nonces[n]


def parse_tpms_attest(quote_msg_bytes: bytes) -> Dict[str, Any]:
    """
    Parses a TPM2B_ATTEST structure containing TPMS_ATTEST:
      magic (4 bytes, 0xFF544347)
      type (2 bytes, 0x8018 for TPM_ST_ATTEST_QUOTE)
      qualifiedSigner (TPM2B_NAME: 2 bytes size + name)
      extraData (TPM2B_DATA: 2 bytes size + nonce)
      clockInfo (TPMS_CLOCK_INFO: 17 bytes)
      firmwareVersion (8 bytes)
      attested (TPMU_ATTEST: for quote: pcrSelect + pcrDigest)
    """
    if len(quote_msg_bytes) < 32:
        raise ValueError("Attestation message buffer too small")

    magic, attest_type = struct.unpack(">IH", quote_msg_bytes[:6])
    if magic != 0xFF544347:
        raise ValueError(f"Invalid TPM attest magic: {hex(magic)}, expected 0xff544347")
    if attest_type != 0x8018:
        raise ValueError(f"Invalid TPM attest type: {hex(attest_type)}, expected 0x8018 (TPM_ST_ATTEST_QUOTE)")

    q_name_len = struct.unpack(">H", quote_msg_bytes[6:8])[0]
    q_name = quote_msg_bytes[8:8 + q_name_len]
    offset = 8 + q_name_len

    extra_data_len = struct.unpack(">H", quote_msg_bytes[offset:offset + 2])[0]
    extra_data = quote_msg_bytes[offset + 2:offset + 2 + extra_data_len]
    offset += 2 + extra_data_len

    offset += 17  # skip clockInfo
    firmware_version = struct.unpack(">Q", quote_msg_bytes[offset:offset + 8])[0]
    offset += 8

    # TPMS_QUOTE_INFO
    pcr_select_count = struct.unpack(">I", quote_msg_bytes[offset:offset + 4])[0]
    offset += 4

    pcr_selections = []
    for _ in range(pcr_select_count):
        alg_id, size = struct.unpack(">HB", quote_msg_bytes[offset:offset + 3])
        pcr_mask = quote_msg_bytes[offset + 3:offset + 3 + size]
        offset += 3 + size
        pcr_selections.append({"alg_id": hex(alg_id), "size": size, "mask": pcr_mask.hex()})

    pcr_digest_len = struct.unpack(">H", quote_msg_bytes[offset:offset + 2])[0]
    pcr_digest = quote_msg_bytes[offset + 2:offset + 2 + pcr_digest_len]

    return {
        "magic": hex(magic),
        "type": hex(attest_type),
        "signer_name": q_name.hex(),
        "extra_data_nonce": extra_data.hex(),
        "firmware_version": firmware_version,
        "pcr_selections": pcr_selections,
        "pcr_digest": pcr_digest.hex(),
    }


def parse_tcg_binary_bios_measurements(log_bytes: bytes) -> Dict[str, Any]:
    """
    Parses TCG event log and recomputes the SHA-256 PCR bank from events.
    """
    if len(log_bytes) < 32:
        return {"total_events": 0, "recomputed_pcrs": {}}

    alg_lengths = {
        0x0004: 20,  # SHA1
        0x000B: 32,  # SHA256
        0x000C: 48,  # SHA384
        0x000D: 64,  # SHA512
    }

    # First event: TCG_PCClientPCREvent (SHA1 header / specID)
    pcr_index, event_type, digest, event_size = struct.unpack("<II20sI", log_bytes[:32])
    offset = 32 + event_size

    pcr_banks = {i: bytes(32) for i in range(24)}
    events_count = 0

    while offset < len(log_bytes):
        if offset + 12 > len(log_bytes):
            break
        pcr, ev_type, dig_count = struct.unpack("<III", log_bytes[offset:offset + 12])
        offset += 12
        digests = {}
        for _ in range(dig_count):
            alg_id = struct.unpack("<H", log_bytes[offset:offset + 2])[0]
            offset += 2
            d_len = alg_lengths.get(alg_id, 32)
            d_val = log_bytes[offset:offset + d_len]
            offset += d_len
            digests[alg_id] = d_val

        if offset + 4 > len(log_bytes):
            break
        ev_size = struct.unpack("<I", log_bytes[offset:offset + 4])[0]
        offset += 4
        ev_data = log_bytes[offset:offset + ev_size]
        offset += ev_size

        # Extend SHA256
        if 0x000B in digests and pcr < 24:
            pcr_banks[pcr] = hashlib.sha256(pcr_banks[pcr] + digests[0x000B]).digest()
            events_count += 1

    return {
        "total_events": events_count,
        "recomputed_pcrs": {pcr: val.hex() for pcr, val in pcr_banks.items()},
    }


def compute_tpm_pcr_composite_digest(pcr_values: Dict[int, bytes], hash_alg: str = "sha1") -> bytes:
    """
    Computes composite digest over selected PCRs in index order.
    Pluton TPM quotes use sha1 over concatenated PCR values for the quote digest.
    """
    sorted_pcrs = sorted(pcr_values.keys())
    concatenated = b"".join(pcr_values[i] for i in sorted_pcrs)
    if hash_alg == "sha1":
        return hashlib.sha1(concatenated).digest()
    elif hash_alg == "sha256":
        return hashlib.sha256(concatenated).digest()
    else:
        raise ValueError(f"Unsupported hash algorithm: {hash_alg}")


class RemoteTPMAttestationVerifier:
    """
    Independent hardware attestation verifier.
    Performs remote cryptographic verification of TPM2_Quote evidence against
    known silicon identities, PCR baselines, and TCG event logs.
    """

    def __init__(
        self,
        nonce_manager: Optional[ChallengeNonceManager] = None,
        baselines: Optional[Dict[str, Dict[str, Any]]] = None,
    ):
        self.nonce_manager = nonce_manager or ChallengeNonceManager()
        self.baselines = baselines or HARDWARE_ROOT_BASELINES
        self.is_online = True  # Can be toggled to simulate verifier outage

    def create_challenge(self) -> str:
        if not self.is_online:
            raise ConnectionError("Hardware Attestation Verifier service is unavailable (Simulated Outage).")
        return self.nonce_manager.generate_nonce()

    def generate_local_quote(self, nonce_hex: str, ak_handle: str = "0x81000002") -> TPMQuoteEvidence:
        """
        Executes local tpm2_quote against hardware silicon to obtain a freshly signed quote.
        """
        tmp_dir = Path("/tmp/qf_d28_attestation")
        tmp_dir.mkdir(parents=True, exist_ok=True)
        msg_file = tmp_dir / f"quote_{nonce_hex[:8]}.msg"
        sig_file = tmp_dir / f"quote_{nonce_hex[:8]}.sig"
        pcr_file = tmp_dir / f"quote_{nonce_hex[:8]}.pcr"

        cmd = [
            "tpm2_quote",
            "-c", ak_handle,
            "-l", "sha256:0,7",
            "-q", nonce_hex,
            "-g", "sha1",
            "-m", str(msg_file),
            "-s", str(sig_file),
            "-o", str(pcr_file),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"tpm2_quote execution failed: {res.stderr}")

        msg_bytes = msg_file.read_bytes()
        sig_bytes = sig_file.read_bytes()
        pcr_bytes = pcr_file.read_bytes()

        # Clean up temporary disk files
        for p in (msg_file, sig_file, pcr_file):
            if p.exists():
                p.unlink()

        return TPMQuoteEvidence(
            node_id="quant-yoga",
            quote_msg_b64=base64.b64encode(msg_bytes).decode("ascii"),
            quote_sig_b64=base64.b64encode(sig_bytes).decode("ascii"),
            pcr_composite_b64=base64.b64encode(pcr_bytes).decode("ascii"),
            nonce_hex=nonce_hex,
            pcr_selection=[0, 7],
            timestamp=time.time(),
        )

    def verify_attestation(
        self,
        evidence: TPMQuoteEvidence,
        tcg_event_log_path: Optional[Union[str, Path]] = None,
        override_expected_nonce: Optional[str] = None,
    ) -> AttestationVerificationResult:
        """
        Independently verifies TPM quote evidence:
          1. Verifier availability (Fail-Closed if verifier is offline).
          2. Freshness check against NonceManager (Replay rejection).
          3. AK Public Key Signature verification (RSASSA-PKCS1-v1_5 SHA-1).
          4. TPMS_ATTEST parsing and extraData nonce match.
          5. PCR Composite Digest verification against expected baseline PCRs.
          6. Optional TCG binary measurement log event replay and reconciliation.
        """
        node_id = evidence.node_id
        if not self.is_online:
            return AttestationVerificationResult(
                valid=False,
                decision_code="VERIFIER_SERVICE_UNAVAILABLE",
                node_id=node_id,
                nonce_fresh=False,
                signature_valid=False,
                composite_digest_matched=False,
                pcrs_matched=False,
                event_log_verified=False,
                details={},
                error_message="Hardware Attestation Verifier is offline; failing closed.",
            )

        # 1. Nonce Freshness Check
        if override_expected_nonce is not None:
            nonce_ok = (evidence.nonce_hex == override_expected_nonce)
            nonce_msg = "OVERRIDDEN_NONCE_VERIFIED" if nonce_ok else "OVERRIDDEN_NONCE_MISMATCH"
        else:
            nonce_ok, nonce_msg = self.nonce_manager.consume_nonce(evidence.nonce_hex)

        if not nonce_ok:
            return AttestationVerificationResult(
                valid=False,
                decision_code=f"NONCE_VERIFICATION_FAILED_{nonce_msg}",
                node_id=node_id,
                nonce_fresh=False,
                signature_valid=False,
                composite_digest_matched=False,
                pcrs_matched=False,
                event_log_verified=False,
                details={"nonce_error": nonce_msg},
                error_message=f"Nonce check failed: {nonce_msg}",
            )

        # 2. Check Node Hardware Baseline
        baseline = self.baselines.get(node_id)
        if not baseline:
            return AttestationVerificationResult(
                valid=False,
                decision_code="NODE_NOT_ENROLLED_IN_HARDWARE_BASELINE",
                node_id=node_id,
                nonce_fresh=True,
                signature_valid=False,
                composite_digest_matched=False,
                pcrs_matched=False,
                event_log_verified=False,
                details={},
                error_message=f"Node {node_id} has no registered hardware attestation baseline.",
            )

        msg_bytes = base64.b64decode(evidence.quote_msg_b64)
        sig_raw_bytes = base64.b64decode(evidence.quote_sig_b64)

        # 3. Parse TPMS_ATTEST message structure
        try:
            attest_info = parse_tpms_attest(msg_bytes)
        except Exception as e:
            return AttestationVerificationResult(
                valid=False,
                decision_code="MALFORMED_TPMS_ATTEST_STRUCTURE",
                node_id=node_id,
                nonce_fresh=True,
                signature_valid=False,
                composite_digest_matched=False,
                pcrs_matched=False,
                event_log_verified=False,
                details={"parse_error": str(e)},
                error_message=f"Could not parse TPMS_ATTEST: {e}",
            )

        # Nonce bound in silicon message must match challenge
        if attest_info["extra_data_nonce"] != evidence.nonce_hex:
            return AttestationVerificationResult(
                valid=False,
                decision_code="ATTEST_EXTRA_DATA_NONCE_MISMATCH",
                node_id=node_id,
                nonce_fresh=True,
                signature_valid=False,
                composite_digest_matched=False,
                pcrs_matched=False,
                event_log_verified=False,
                details={"attest_nonce": attest_info["extra_data_nonce"], "expected": evidence.nonce_hex},
                error_message="TPMS_ATTEST extraData does not match challenge nonce.",
            )

        # 4. Cryptographic Signature Verification using AK Public Key
        n = int(baseline["ak_modulus_hex"], 16)
        e = baseline["ak_exponent"]
        pub_key = RSAPublicNumbers(e, n).public_key(default_backend())

        # tpm2_quote outputs signature with header; last 256 bytes is raw RSA-2048 sig
        sig_bytes = sig_raw_bytes[-256:] if len(sig_raw_bytes) >= 256 else sig_raw_bytes
        try:
            pub_key.verify(sig_bytes, msg_bytes, padding.PKCS1v15(), hashes.SHA1())
            sig_valid = True
        except (InvalidSignature, Exception) as exc:
            return AttestationVerificationResult(
                valid=False,
                decision_code="AK_SIGNATURE_INVALID",
                node_id=node_id,
                nonce_fresh=True,
                signature_valid=False,
                composite_digest_matched=False,
                pcrs_matched=False,
                event_log_verified=False,
                details={"sig_error": str(exc)},
                error_message=f"Hardware AK signature verification failed: {exc}",
            )

        # 5. PCR Composite Digest Verification
        expected_pcrs = baseline["expected_pcrs"]
        pcr_map = {idx: bytes.fromhex(expected_pcrs[idx]) for idx in evidence.pcr_selection if idx in expected_pcrs}
        if len(pcr_map) != len(evidence.pcr_selection):
            return AttestationVerificationResult(
                valid=False,
                decision_code="INCOMPLETE_BASELINE_PCRS",
                node_id=node_id,
                nonce_fresh=True,
                signature_valid=True,
                composite_digest_matched=False,
                pcrs_matched=False,
                event_log_verified=False,
                details={},
                error_message="Missing baseline definitions for requested PCR selections.",
            )

        computed_composite = compute_tpm_pcr_composite_digest(pcr_map, hash_alg="sha1")
        if computed_composite.hex() != attest_info["pcr_digest"]:
            return AttestationVerificationResult(
                valid=False,
                decision_code="PCR_COMPOSITE_DIGEST_MISMATCH",
                node_id=node_id,
                nonce_fresh=True,
                signature_valid=True,
                composite_digest_matched=False,
                pcrs_matched=False,
                event_log_verified=False,
                details={
                    "computed_digest": computed_composite.hex(),
                    "quote_pcr_digest": attest_info["pcr_digest"],
                },
                error_message=f"Computed PCR composite ({computed_composite.hex()}) != Quote PCR digest ({attest_info['pcr_digest']})",
            )

        # 6. Optional Binary TCG Event Log Verification
        event_log_ok = False
        event_details = {}
        if tcg_event_log_path:
            p = Path(tcg_event_log_path)
            if p.is_file():
                try:
                    log_data = parse_tcg_binary_bios_measurements(p.read_bytes())
                    recomputed = log_data.get("recomputed_pcrs", {})
                    # Compare PCR 0 and 7 against expected baseline
                    pcr0_match = recomputed.get(0) == expected_pcrs[0].lower()
                    pcr7_match = recomputed.get(7) == expected_pcrs[7].lower()
                    if pcr0_match and pcr7_match:
                        event_log_ok = True
                        event_details = {
                            "replayed_events": log_data["total_events"],
                            "pcr0_replayed": recomputed.get(0),
                            "pcr7_replayed": recomputed.get(7),
                        }
                    else:
                        return AttestationVerificationResult(
                            valid=False,
                            decision_code="TCG_EVENT_LOG_PCR_DIVERGENCE",
                            node_id=node_id,
                            nonce_fresh=True,
                            signature_valid=True,
                            composite_digest_matched=True,
                            pcrs_matched=False,
                            event_log_verified=False,
                            details={"event_recomputed": recomputed, "expected": expected_pcrs},
                            error_message="Replayed TCG binary event log diverges from verified PCR baseline.",
                        )
                except Exception as log_exc:
                    event_details["event_log_parse_error"] = str(log_exc)

        return AttestationVerificationResult(
            valid=True,
            decision_code="REMOTE_TPM2_QUOTE_VERIFIED",
            node_id=node_id,
            nonce_fresh=True,
            signature_valid=True,
            composite_digest_matched=True,
            pcrs_matched=True,
            event_log_verified=event_log_ok,
            details={
                "attest_info": attest_info,
                "composite_digest": computed_composite.hex(),
                "event_log": event_details,
            },
            error_message=None,
        )


def main():
    print("=" * 65)
    print("  QUANTUMFLEX D28: REMOTE TPM HARDWARE ATTESTATION VERIFIER")
    print("=" * 65)

    verifier = RemoteTPMAttestationVerifier()
    nonce = verifier.create_challenge()
    print(f"[+] Fresh Challenge Nonce: {nonce}")

    print("[*] Generating local TPM2_Quote from Microsoft Pluton TPM 2.0...")
    try:
        evidence = verifier.generate_local_quote(nonce)
        print(f"[+] Quote generated for node: {evidence.node_id}")
    except Exception as exc:
        print(f"[-] Quote generation failed: {exc}")
        return 1

    tcg_log = "/sys/kernel/security/tpm0/binary_bios_measurements"
    print(f"[*] Verifying attestation evidence with TCG event log: {tcg_log}")
    result = verifier.verify_attestation(evidence, tcg_event_log_path=tcg_log)

    if result.valid:
        print(f"[+] ATTESTATION SUCCESS: {result.decision_code}")
        print(f"    Node:                   {result.node_id}")
        print(f"    Nonce Freshness:        {result.nonce_fresh}")
        print(f"    AK Signature:           {result.signature_valid}")
        print(f"    PCR Composite Digest:   {result.composite_digest_matched}")
        print(f"    TCG Event Log Replayed: {result.event_log_verified}")
        return 0
    else:
        print(f"[-] ATTESTATION FAILED: {result.decision_code} - {result.error_message}")
        return 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
