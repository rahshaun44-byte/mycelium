"""
QuantumFlex Milestone 7: Epistemic Ledger Checkpoint Manager (P1.3)
Governing Invariant: The system can become more intelligent without becoming more authoritative.

Features:
- Deterministic state root calculation over epistemic memory (H_tip).
- Checkpoint export with cryptographic signature binding (Ed25519).
- External hardware anchoring interface (TPM 2.0 NVRAM index 0x1c00010, PCR 12, QETA beacon).
- SQLite WAL recovery & rollback detection.
- Complete fail-closed verification.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field, asdict
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Any, Dict, Optional, Tuple, Union
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives import serialization

from sentinel.learning.epistemic_ledger import EpistemicLedger, GENESIS_HASH
from sentinel.hardware.tpm_anchor import (
    HardwareTrustState,
    HardwareAnchorError,
    TPMCheckpointAnchor,
)
from sentinel.learning.truth_equation import (
    CapabilityToken,
    EpistemicCapability,
    resolve_capability,
    SENTINEL_CORE_TOKEN,
)


DEFAULT_PINNED_PUBKEY = Path(__file__).resolve().parents[2] / "release" / "release_signing_key.pub"


@dataclass(frozen=True)
class LedgerCheckpoint:
    checkpoint_id: str
    sequence_tip: int
    chain_tip_hash: str
    knowledge_state_root: str
    observations_count: int
    evaluations_count: int
    thresholds_count: int
    state_root_hash: str
    timestamp: float = field(default_factory=time.time)
    hardware_anchor: Dict[str, Any] = field(default_factory=dict)
    signature_b64: Optional[str] = None
    key_id: str = "release-a5-ed25519-v1"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> LedgerCheckpoint:
        return cls(**data)

    @classmethod
    def from_json(cls, text: str) -> LedgerCheckpoint:
        return cls.from_dict(json.loads(text))


def compute_state_root(
    checkpoint_id: str,
    sequence_tip: int,
    chain_tip_hash: str,
    knowledge_state_root: str,
    observations_count: int,
    evaluations_count: int,
    thresholds_count: int,
    timestamp: float
) -> str:
    """
    Computes deterministic SHA256 composite digest for the checkpoint state root.
    """
    payload = (
        f"{checkpoint_id}:{sequence_tip}:{chain_tip_hash}:"
        f"{knowledge_state_root}:{observations_count}:{evaluations_count}:"
        f"{thresholds_count}:{round(timestamp, 4)}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class LedgerCheckpointManager:
    """
    Manages checkpoints, hardware anchoring, and WAL recovery verification
    for EpistemicLedger.
    """

    def __init__(
        self,
        ledger: EpistemicLedger,
        export_dir: Optional[Path] = None,
        hardware_anchor_adapter: Optional[TPMCheckpointAnchor] = None
    ):
        self.ledger = ledger
        self.hardware_anchor_adapter = hardware_anchor_adapter or TPMCheckpointAnchor()
        self.hardware_anchor_adapter = hardware_anchor_adapter
        if export_dir is None:
            self.export_dir = Path(ledger.db_path).parent / "checkpoints"
        else:
            self.export_dir = Path(export_dir)
        self.export_dir.mkdir(parents=True, exist_ok=True)

    def create_checkpoint(
        self,
        anchor_hardware: bool = False,
        signing_key: Optional[ed25519.Ed25519PrivateKey] = None,
        key_id: str = "release-a5-ed25519-v1",
        caller_auth: Union[CapabilityToken, str, Any] = SENTINEL_CORE_TOKEN
    ) -> LedgerCheckpoint:
        """
        Creates a new immutable checkpoint of the current ledger state.
        Flushes WAL, calculates state root hash, and optionally signs and anchors.
        """
        now = time.time()
        chk_id = f"chk-{int(now)}-{uuid.uuid4().hex[:8]}"

        with self.ledger._get_connection() as conn:
            # Step 1: Flush WAL completely to guarantee clean on-disk state
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            cur = conn.cursor()

            # Step 2: Get truth evaluations tip
            cur.execute("""
            SELECT sequence_id, record_hash
            FROM truth_evaluations
            ORDER BY sequence_id DESC LIMIT 1;
            """)
            tip_row = cur.fetchone()
            if tip_row:
                sequence_tip = int(tip_row[0])
                chain_tip_hash = str(tip_row[1])
            else:
                sequence_tip = 0
                chain_tip_hash = GENESIS_HASH

            # Step 3: Get knowledge state root
            cur.execute("""
            SELECT claim_id, tier, confidence, state_hash
            FROM knowledge_states
            ORDER BY claim_id ASC;
            """)
            ks_rows = cur.fetchall()
            ks_payload = "|".join(
                f"{r[0]}:{r[1]}:{round(r[2], 6)}:{r[3]}" for r in ks_rows
            )
            knowledge_state_root = hashlib.sha256(ks_payload.encode("utf-8")).hexdigest()

            # Step 4: Record counts
            cur.execute("SELECT COUNT(*) FROM raw_observations;")
            obs_count = int(cur.fetchone()[0])

            cur.execute("SELECT COUNT(*) FROM truth_evaluations;")
            eval_count = int(cur.fetchone()[0])

            cur.execute("SELECT COUNT(*) FROM preregistered_thresholds;")
            thresh_count = int(cur.fetchone()[0])

        state_root_hash = compute_state_root(
            checkpoint_id=chk_id,
            sequence_tip=sequence_tip,
            chain_tip_hash=chain_tip_hash,
            knowledge_state_root=knowledge_state_root,
            observations_count=obs_count,
            evaluations_count=eval_count,
            thresholds_count=thresh_count,
            timestamp=now
        )

        sig_b64: Optional[str] = None
        if signing_key is not None:
            raw_sig = signing_key.sign(state_root_hash.encode("utf-8"))
            sig_b64 = base64.b64encode(raw_sig).decode("ascii")

        # Step 5: Hardware-backed anchoring
        if anchor_hardware:
            anchor = self.hardware_anchor_adapter or TPMCheckpointAnchor()
            hw_anchor = anchor.execute_hardware_anchoring(
                state_root_hex=state_root_hash,
                sequence_tip=sequence_tip,
                caller_auth=caller_auth
            )
            hw_anchor["qeta_beacon_epoch"] = int(now)
        else:
            hw_anchor = {
                "trust_state": HardwareTrustState.UNANCHORED.value,
                "anchored": False,
                "tpm_nvram_index": "0x1c00010",
                "tpm_pcr_index": 12,
                "qeta_beacon_epoch": int(now),
            }

        checkpoint = LedgerCheckpoint(
            checkpoint_id=chk_id,
            sequence_tip=sequence_tip,
            chain_tip_hash=chain_tip_hash,
            knowledge_state_root=knowledge_state_root,
            observations_count=obs_count,
            evaluations_count=eval_count,
            thresholds_count=thresh_count,
            state_root_hash=state_root_hash,
            timestamp=now,
            hardware_anchor=hw_anchor,
            signature_b64=sig_b64,
            key_id=key_id
        )

        out_path = self.export_dir / f"{chk_id}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(checkpoint.to_json())

        return checkpoint

    def verify_checkpoint(
        self,
        checkpoint: LedgerCheckpoint,
        public_key: Optional[Union[ed25519.Ed25519PublicKey, Path, str]] = None,
        require_hardware_anchor: bool = False,
        live_nv_override: Optional[str] = None,
        live_pcr_override: Optional[str] = None
    ) -> Tuple[bool, str]:
        checkpoint: LedgerCheckpoint,
        public_key: Optional[Union[ed25519.Ed25519PublicKey, Path, str]] = None,
        require_hardware_anchor: bool = False,
        live_nv_override: Optional[str] = None,
        live_pcr_override: Optional[str] = None
    ) -> Tuple[bool, str]:
        """
        Validates checkpoint integrity against the underlying database.
        Checks:
        1. state_root_hash matches field values.
        2. Cryptographic signature is valid (if signature present).
        3. Database has not been rolled back behind checkpoint sequence_tip.
        4. Chain hash at sequence_tip matches checkpoint.chain_tip_hash.
        5. Append-only ledger cryptographic continuity up to sequence_tip.
        """
        # 1. Recompute and verify state_root_hash
        expected_root = compute_state_root(
            checkpoint_id=checkpoint.checkpoint_id,
            sequence_tip=checkpoint.sequence_tip,
            chain_tip_hash=checkpoint.chain_tip_hash,
            knowledge_state_root=checkpoint.knowledge_state_root,
            observations_count=checkpoint.observations_count,
            evaluations_count=checkpoint.evaluations_count,
            thresholds_count=checkpoint.thresholds_count,
            timestamp=checkpoint.timestamp
        )
        if expected_root != checkpoint.state_root_hash:
            return False, f"STATE_ROOT_MISMATCH: computed {expected_root} != {checkpoint.state_root_hash}"

        # 2. Verify signature if present
        if checkpoint.signature_b64 is not None:
            if public_key is None:
                public_key = DEFAULT_PINNED_PUBKEY

            pub: ed25519.Ed25519PublicKey
            if isinstance(public_key, (str, Path)):
                key_path = Path(public_key)
                if not key_path.exists():
                    return False, f"PUBLIC_KEY_MISSING: {key_path}"
                with open(key_path, "rb") as kf:
                    pub = serialization.load_pem_public_key(kf.read())
            elif isinstance(public_key, ed25519.Ed25519PublicKey):
                pub = public_key
            else:
                return False, f"INVALID_PUBLIC_KEY_TYPE: {type(public_key)}"

            try:
                sig_bytes = base64.b64decode(checkpoint.signature_b64)
                pub.verify(sig_bytes, checkpoint.state_root_hash.encode("utf-8"))
            except (InvalidSignature, ValueError) as err:
                return False, f"SIGNATURE_INVALID: {err}"

        # 3. Check database consistency with checkpoint
        with self.ledger._get_connection() as conn:
            cur = conn.cursor()

            # Check sequence tip
            cur.execute("SELECT sequence_id, record_hash FROM truth_evaluations ORDER BY sequence_id DESC LIMIT 1;")
            current_tip = cur.fetchone()
            current_seq = current_tip[0] if current_tip else 0

            if current_seq < checkpoint.sequence_tip:
                return False, f"ROLLBACK_DETECTED: current db sequence {current_seq} < checkpoint sequence {checkpoint.sequence_tip}"

            # Check record hash at sequence_tip
            if checkpoint.sequence_tip > 0:
                cur.execute(
                    "SELECT record_hash FROM truth_evaluations WHERE sequence_id = ?;",
                    (checkpoint.sequence_tip,)
                )
                row = cur.fetchone()
                if not row:
                    return False, f"CHECKPOINT_ANCHOR_RECORD_MISSING: sequence_id {checkpoint.sequence_tip}"
                if row[0] != checkpoint.chain_tip_hash:
                    return False, (
                        f"CHAIN_TIP_DIVERGENCE: sequence_id {checkpoint.sequence_tip} has record_hash "
                        f"{row[0]} != checkpoint hash {checkpoint.chain_tip_hash}"
                    )

        # 4. Verify cryptographic chain continuity
        is_chain_valid, n_records, chain_msg = self.ledger.verify_ledger_integrity()
        if not is_chain_valid:
            return False, f"CHAIN_CONTINUITY_BROKEN: {chain_msg}"

        # 5. Hardware anchor verification (Three-state model: UNANCHORED, ANCHORED, MISMATCH)
        anchor = self.hardware_anchor_adapter or TPMCheckpointAnchor()
        hw_state, hw_msg = anchor.verify_hardware_anchor(
            checkpoint_data=checkpoint.to_dict(),
            live_nv_override=live_nv_override,
            live_pcr_override=live_pcr_override
        )

        if hw_state == HardwareTrustState.MISMATCH:
            return False, f"HARDWARE_ANCHOR_MISMATCH: {hw_msg}"

        if require_hardware_anchor and hw_state != HardwareTrustState.ANCHORED:
            return False, f"HARDWARE_ANCHOR_MANDATORY_VIOLATION: {hw_msg}"

        if hw_state == HardwareTrustState.ANCHORED:
            return True, "CHECKPOINT_VERIFIED"

        return True, "CHECKPOINT_VERIFIED"

    def verify_wal_recovery(self) -> Tuple[bool, str]:
        """
        Verifies SQLite WAL recovery and database structural integrity.
        """
        with self.ledger._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA integrity_check;")
            integrity_rows = cur.fetchall()
            if not integrity_rows or integrity_rows[0][0] != "ok":
                return False, f"INTEGRITY_CHECK_FAILED: {integrity_rows}"

            cur.execute("PRAGMA quick_check;")
            quick_rows = cur.fetchall()
            if not quick_rows or quick_rows[0][0] != "ok":
                return False, f"QUICK_CHECK_FAILED: {quick_rows}"

            # Flush WAL
            cur.execute("PRAGMA wal_checkpoint(PASSIVE);")

        # Verify ledger cryptographic chain continuity
        is_valid, count, msg = self.ledger.verify_ledger_integrity()
        if not is_valid:
            return False, f"WAL_RECOVERY_CHAIN_INVALID: {msg}"

        return True, f"WAL_RECOVERY_HEALTHY: {count} verified records"

