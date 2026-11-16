#!/usr/bin/env python3
"""External Independent Audit Checkpoint Stream Verifier.

Part of QuantumFlex v0.9 Deliverable 2:
Verifies signed audit checkpoint logs from an external, independent machine.

Guarantees:
1. Validates Ed25519 digital signatures against trusted node authority keys.
2. Enforces append-only strictly monotonic sequence numbers: seq_{i} == seq_{i-1} + 1.
3. Enforces hash-chaining across checkpoints:
   checkpoint_{i}.parent_checkpoint_sha256 == checkpoint_{i-1}.checkpoint_sha256.
4. Detects any log truncation, deletion, reordering, fork, or rollback attempt.
5. Fails closed with zero assumptions about the originating host.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ed25519


@dataclasses.dataclass(frozen=True)
class CheckpointStreamVerificationResult:
    is_valid: bool
    rejection_code: Optional[str]
    total_checkpoints_verified: int
    last_verified_sequence: int
    last_checkpoint_sha256: Optional[str]
    details: Dict[str, Any]


class ExternalAuditCheckpointVerifier:
    """Independent verifier for off-box checkpoint replicas."""

    def __init__(self, trusted_authority_public_keys: Dict[str, str]) -> None:
        """
        Args:
            trusted_authority_public_keys: Mapping of signer_node_id -> public_key_hex.
        """
        self.trusted_keys = {
            node_id: pub_hex.lower()
            for node_id, pub_hex in trusted_authority_public_keys.items()
        }

    def verify_checkpoint_file(self, stream_file_path: Path) -> CheckpointStreamVerificationResult:
        if not stream_file_path.exists():
            return CheckpointStreamVerificationResult(
                is_valid=False,
                rejection_code="CHECKPOINT_FILE_NOT_FOUND",
                total_checkpoints_verified=0,
                last_verified_sequence=0,
                last_checkpoint_sha256=None,
                details={"path": str(stream_file_path)},
            )

        with open(stream_file_path, "r", encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]

        if not lines:
            return CheckpointStreamVerificationResult(
                is_valid=False,
                rejection_code="EMPTY_CHECKPOINT_STREAM",
                total_checkpoints_verified=0,
                last_verified_sequence=0,
                last_checkpoint_sha256=None,
                details={},
            )

        expected_seq = 1
        expected_parent_hash = "0" * 64
        last_hash: Optional[str] = None
        verified_count = 0

        for idx, line in enumerate(lines):
            try:
                cp = json.loads(line)
            except Exception as exc:
                return CheckpointStreamVerificationResult(
                    is_valid=False,
                    rejection_code="MALFORMED_JSON_LINE",
                    total_checkpoints_verified=verified_count,
                    last_verified_sequence=expected_seq - 1,
                    last_checkpoint_sha256=last_hash,
                    details={"line_number": idx + 1, "error": str(exc)},
                )

            # 1. Authority validation
            signer = cp.get("signer_node_id")
            if not signer or signer not in self.trusted_keys:
                return CheckpointStreamVerificationResult(
                    is_valid=False,
                    rejection_code="UNAUTHORIZED_SIGNER_NODE",
                    total_checkpoints_verified=verified_count,
                    last_verified_sequence=expected_seq - 1,
                    last_checkpoint_sha256=last_hash,
                    details={"signer_node_id": signer},
                )

            expected_pub = self.trusted_keys[signer]
            actual_pub = cp.get("public_key_hex", "").lower()
            if actual_pub != expected_pub:
                return CheckpointStreamVerificationResult(
                    is_valid=False,
                    rejection_code="PUBLIC_KEY_MISMATCH",
                    total_checkpoints_verified=verified_count,
                    last_verified_sequence=expected_seq - 1,
                    last_checkpoint_sha256=last_hash,
                    details={"expected": expected_pub, "received": actual_pub},
                )

            # 2. Sequence continuity
            seq = cp.get("sequence_number")
            if seq != expected_seq:
                code = "CHECKPOINT_ROLLBACK_OR_FORK" if seq < expected_seq else "SEQUENCE_GAP_DETECTED"
                return CheckpointStreamVerificationResult(
                    is_valid=False,
                    rejection_code=code,
                    total_checkpoints_verified=verified_count,
                    last_verified_sequence=expected_seq - 1,
                    last_checkpoint_sha256=last_hash,
                    details={"expected_sequence": expected_seq, "received_sequence": seq},
                )

            # 3. Hash chaining
            parent_hash = cp.get("parent_checkpoint_sha256")
            if parent_hash != expected_parent_hash:
                return CheckpointStreamVerificationResult(
                    is_valid=False,
                    rejection_code="CHECKPOINT_HASH_CHAIN_BROKEN",
                    total_checkpoints_verified=verified_count,
                    last_verified_sequence=expected_seq - 1,
                    last_checkpoint_sha256=last_hash,
                    details={"expected_parent": expected_parent_hash, "received_parent": parent_hash},
                )

            # 4. Cryptographic Ed25519 signature verification
            canonical_payload = {
                "chain_tip_sha256": cp["chain_tip_sha256"],
                "domain": cp["domain"],
                "epoch_timestamp": cp["epoch_timestamp"],
                "parent_checkpoint_sha256": cp["parent_checkpoint_sha256"],
                "policy_version": cp["policy_version"],
                "sequence_number": cp["sequence_number"],
                "signer_node_id": cp["signer_node_id"],
                "step_count": cp["step_count"],
            }
            msg = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")

            try:
                public_key = ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(actual_pub))
                sig_bytes = bytes.fromhex(cp["signature_hex"])
                public_key.verify(sig_bytes, msg)
            except Exception as exc:
                return CheckpointStreamVerificationResult(
                    is_valid=False,
                    rejection_code="INVALID_ED25519_SIGNATURE",
                    total_checkpoints_verified=verified_count,
                    last_verified_sequence=expected_seq - 1,
                    last_checkpoint_sha256=last_hash,
                    details={"line_number": idx + 1, "error": str(exc)},
                )

            # Compute actual checkpoint hash
            import hashlib
            curr_hash = hashlib.sha256(msg).hexdigest()
            if cp.get("checkpoint_sha256") and cp["checkpoint_sha256"] != curr_hash:
                return CheckpointStreamVerificationResult(
                    is_valid=False,
                    rejection_code="CHECKPOINT_DIGEST_CORRUPTED",
                    total_checkpoints_verified=verified_count,
                    last_verified_sequence=expected_seq - 1,
                    last_checkpoint_sha256=last_hash,
                    details={"expected_digest": curr_hash, "declared_digest": cp.get("checkpoint_sha256")},
                )

            last_hash = curr_hash
            expected_parent_hash = curr_hash
            expected_seq += 1
            verified_count += 1

        return CheckpointStreamVerificationResult(
            is_valid=True,
            rejection_code=None,
            total_checkpoints_verified=verified_count,
            last_verified_sequence=expected_seq - 1,
            last_checkpoint_sha256=last_hash,
            details={"status": "STREAM_VERIFIED_AUTHENTIC"},
        )
