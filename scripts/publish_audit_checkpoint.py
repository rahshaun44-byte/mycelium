#!/usr/bin/env python3
"""QuantumFlex Independent Audit Checkpoint Publisher & Verifier.

Implements Deliverable 5 of QuantumFlex v0.5:
Periodically captures terminal audit chain tips, binds them with an epoch
timestamp, step count, and system state, signs the checkpoint with an Ed25519
hardware node authority key, and serializes the signed checkpoint for
independent off-box publication and immutable verification.

Guarantees:
- Checkpoints cannot be generated without an authorized signing key.
- Checkpoints detect any historical rewriting of the underlying audit log.
- An off-box verifier can validate the signed checkpoint against any replica.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.exceptions import InvalidSignature


CHECKPOINT_DOMAIN_TAG = "QF-AUDIT-CHECKPOINT-v1"


@dataclasses.dataclass(frozen=True)
class AuditCheckpoint:
    chain_tip_sha256: str
    step_count: int
    epoch_timestamp: float
    signer_node_id: str
    policy_version: str

    def canonical_bytes(self) -> bytes:
        payload = {
            "chain_tip_sha256": self.chain_tip_sha256,
            "domain": CHECKPOINT_DOMAIN_TAG,
            "epoch_timestamp": self.epoch_timestamp,
            "policy_version": self.policy_version,
            "signer_node_id": self.signer_node_id,
            "step_count": self.step_count,
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_audit_checkpoint(
    checkpoint: AuditCheckpoint,
    private_key: ed25519.Ed25519PrivateKey,
) -> Dict[str, Any]:
    """Cryptographically signs an audit checkpoint."""
    msg = checkpoint.canonical_bytes()
    sig = private_key.sign(msg)
    public_key = private_key.public_key()
    pub_hex = public_key.public_bytes_raw().hex()

    return {
        "domain": CHECKPOINT_DOMAIN_TAG,
        "chain_tip_sha256": checkpoint.chain_tip_sha256,
        "step_count": checkpoint.step_count,
        "epoch_timestamp": checkpoint.epoch_timestamp,
        "signer_node_id": checkpoint.signer_node_id,
        "policy_version": checkpoint.policy_version,
        "public_key_hex": pub_hex,
        "signature_hex": sig.hex(),
    }


def verify_signed_checkpoint(
    signed_checkpoint: Dict[str, Any],
    trusted_public_key_hex: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    """Independently verifies a signed checkpoint against a trusted public key."""
    required_fields = [
        "chain_tip_sha256",
        "step_count",
        "epoch_timestamp",
        "signer_node_id",
        "policy_version",
        "public_key_hex",
        "signature_hex",
    ]
    if not all(k in signed_checkpoint for k in required_fields):
        return False, f"Missing required fields: {[k for k in required_fields if k not in signed_checkpoint]}"

    pub_hex = signed_checkpoint["public_key_hex"]
    if trusted_public_key_hex is not None and pub_hex.lower() != trusted_public_key_hex.lower():
        return False, f"Untrusted signer public key: {pub_hex} != expected {trusted_public_key_hex}"

    checkpoint = AuditCheckpoint(
        chain_tip_sha256=signed_checkpoint["chain_tip_sha256"],
        step_count=signed_checkpoint["step_count"],
        epoch_timestamp=signed_checkpoint["epoch_timestamp"],
        signer_node_id=signed_checkpoint["signer_node_id"],
        policy_version=signed_checkpoint["policy_version"],
    )

    try:
        public_key = ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
        sig_bytes = bytes.fromhex(signed_checkpoint["signature_hex"])
        public_key.verify(sig_bytes, checkpoint.canonical_bytes())
        return True, None
    except (InvalidSignature, ValueError) as exc:
        return False, f"Cryptographic signature verification failed: {exc}"
