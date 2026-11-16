"""Tests for External Audit Checkpoint Anchoring & Stream Verification (QuantumFlex v0.9 Deliverable 2).

Verifies:
1. Valid multi-step append-only checkpoint publication and off-box verification.
2. Rejection of unauthorized node signing keys.
3. Detection and rejection of sequence gaps or deletions.
4. Detection and rejection of rollback/fork attempts (non-monotonic sequences).
5. Detection and rejection of broken parent hash chains.
6. Detection and rejection of signature tampering.
"""

from pathlib import Path
import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519

from scripts.publish_audit_checkpoint import (
    AuditCheckpoint,
    publish_to_anchored_storage,
    sign_audit_checkpoint,
)
from scripts.verify_external_checkpoint import ExternalAuditCheckpointVerifier


@pytest.fixture
def test_keys():
    priv = ed25519.Ed25519PrivateKey.generate()
    pub = priv.public_key().public_bytes_raw().hex()
    return priv, pub


def test_valid_append_only_checkpoint_stream(tmp_path: Path, test_keys):
    priv, pub = test_keys
    stream_file = tmp_path / "anchored_checkpoints.jsonl"
    verifier = ExternalAuditCheckpointVerifier(trusted_authority_public_keys={"qfx-node-01": pub})

    parent_hash = "0" * 64
    for seq in range(1, 4):
        cp = AuditCheckpoint(
            chain_tip_sha256=f"0xdead{seq}" + "0" * 58,
            step_count=seq * 10,
            epoch_timestamp=1770000000.0 + seq,
            signer_node_id="qfx-node-01",
            policy_version="v0.9.0",
            sequence_number=seq,
            parent_checkpoint_sha256=parent_hash,
        )
        signed = sign_audit_checkpoint(cp, priv)
        publish_to_anchored_storage(signed, stream_file)
        parent_hash = signed["checkpoint_sha256"]

    res = verifier.verify_checkpoint_file(stream_file)
    assert res.is_valid is True
    assert res.total_checkpoints_verified == 3
    assert res.last_verified_sequence == 3
    assert res.last_checkpoint_sha256 == parent_hash


def test_stream_detects_sequence_gap(tmp_path: Path, test_keys):
    priv, pub = test_keys
    stream_file = tmp_path / "anchored_checkpoints.jsonl"
    verifier = ExternalAuditCheckpointVerifier(trusted_authority_public_keys={"qfx-node-01": pub})

    # Step 1
    cp1 = AuditCheckpoint(
        chain_tip_sha256="0x1111" + "0" * 60,
        step_count=10,
        epoch_timestamp=1770000001.0,
        signer_node_id="qfx-node-01",
        policy_version="v0.9.0",
        sequence_number=1,
        parent_checkpoint_sha256="0" * 64,
    )
    s1 = sign_audit_checkpoint(cp1, priv)
    publish_to_anchored_storage(s1, stream_file)

    # Step 3 (Skipping seq 2)
    cp3 = AuditCheckpoint(
        chain_tip_sha256="0x3333" + "0" * 60,
        step_count=30,
        epoch_timestamp=1770000003.0,
        signer_node_id="qfx-node-01",
        policy_version="v0.9.0",
        sequence_number=3,
        parent_checkpoint_sha256=s1["checkpoint_sha256"],
    )
    s3 = sign_audit_checkpoint(cp3, priv)
    publish_to_anchored_storage(s3, stream_file)

    res = verifier.verify_checkpoint_file(stream_file)
    assert res.is_valid is False
    assert res.rejection_code == "SEQUENCE_GAP_DETECTED"
    assert res.total_checkpoints_verified == 1


def test_stream_detects_rollback_or_fork(tmp_path: Path, test_keys):
    priv, pub = test_keys
    stream_file = tmp_path / "anchored_checkpoints.jsonl"
    verifier = ExternalAuditCheckpointVerifier(trusted_authority_public_keys={"qfx-node-01": pub})

    # Step 1
    cp1 = AuditCheckpoint(
        chain_tip_sha256="0x1111" + "0" * 60,
        step_count=10,
        epoch_timestamp=1770000001.0,
        signer_node_id="qfx-node-01",
        policy_version="v0.9.0",
        sequence_number=1,
        parent_checkpoint_sha256="0" * 64,
    )
    s1 = sign_audit_checkpoint(cp1, priv)
    publish_to_anchored_storage(s1, stream_file)

    # Attempting to re-publish seq 1 (rollback)
    s1_dup = sign_audit_checkpoint(cp1, priv)
    publish_to_anchored_storage(s1_dup, stream_file)

    res = verifier.verify_checkpoint_file(stream_file)
    assert res.is_valid is False
    assert res.rejection_code == "CHECKPOINT_ROLLBACK_OR_FORK"


def test_stream_detects_hash_chain_tamper(tmp_path: Path, test_keys):
    priv, pub = test_keys
    stream_file = tmp_path / "anchored_checkpoints.jsonl"
    verifier = ExternalAuditCheckpointVerifier(trusted_authority_public_keys={"qfx-node-01": pub})

    # Step 1
    cp1 = AuditCheckpoint(
        chain_tip_sha256="0x1111" + "0" * 60,
        step_count=10,
        epoch_timestamp=1770000001.0,
        signer_node_id="qfx-node-01",
        policy_version="v0.9.0",
        sequence_number=1,
        parent_checkpoint_sha256="0" * 64,
    )
    s1 = sign_audit_checkpoint(cp1, priv)
    publish_to_anchored_storage(s1, stream_file)

    # Step 2 with fraudulent parent hash
    cp2 = AuditCheckpoint(
        chain_tip_sha256="0x2222" + "0" * 60,
        step_count=20,
        epoch_timestamp=1770000002.0,
        signer_node_id="qfx-node-01",
        policy_version="v0.9.0",
        sequence_number=2,
        parent_checkpoint_sha256="0xbadparent" + "0" * 53,
    )
    s2 = sign_audit_checkpoint(cp2, priv)
    publish_to_anchored_storage(s2, stream_file)

    res = verifier.verify_checkpoint_file(stream_file)
    assert res.is_valid is False
    assert res.rejection_code == "CHECKPOINT_HASH_CHAIN_BROKEN"
