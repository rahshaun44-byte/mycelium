#!/usr/bin/env python3
"""
===============================================================================
  QF-GHOST-01 — Deterministic Anomaly Isolation & Recovery Engine
  Module: sentinel/intelligence/ghost_evidence_engine.py
===============================================================================
Implements:
  1. Structural & Anomaly Classification (Size, Schema, SHA-256, Entropy/Injection)
  2. Cryptographic & PQC TLS Termination Verification outside the LLM:
     - Enforces that X25519 alone is classical ECDH, NOT post-quantum.
     - Requires trusted TLS termination evidence (ML-KEM-768, ML-KEM-1024,
       X25519MLKEM768, or FrodoKEM-976+X25519), rejecting packet-supplied claims.
     - Verifies Ed25519 signatures deterministically via cryptography primitives.
  3. QF-HOMEOSTASIS-01: CPU, RAM, disk, and process health + quarantine capacity.
  4. QF-EVIDENCE-01: Append-only SQLite evidence ledger with SHA-256 hash chaining.
     - Scientific correction (Landauer's Principle): Preserves selected forensic
       metadata and cryptographic hashes ONLY; never retains dangerous raw payloads
       indefinitely.
  5. QF-RECOVERY-01: Controlled quarantine release requiring explicit human
     authorization, external Ed25519 signature verification, fresh validation,
     and strict isolation from A.T.H.E.N.A., AMARA, and QuantumFlexUSDCSettler.sol.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_DIR = REPO_ROOT / "sentinel" / "policies"
GHOST_REGO_PATH = POLICY_DIR / "qf_ghost_admission.rego"
DEFAULT_LEDGER_DB = REPO_ROOT / "data" / "qf_evidence_01.db"

APPROVED_PQC_KEMS = frozenset({
    "ML-KEM-768",
    "ML-KEM-1024",
    "X25519MLKEM768",
    "FrodoKEM-976+X25519",
})

CLASSICAL_ONLY_KEMS = frozenset({
    "X25519",
    "secp256r1",
    "P-256",
    "P-384",
    "RSA-2048",
})

FORBIDDEN_CONTAMINATION_TARGETS = frozenset({
    "ATHENA",
    "AMARA",
    "POSTGRESQL_TRUSTED",
    "QuantumFlexUSDCSettler",
    "QuantumFlexUSDCSettler.sol",
})

APPROVED_AUTHORIZERS = frozenset({
    "rahshaun_chambers",
    "qf-operator-key",
})

INJECTION_PATTERNS = [
    re.compile(r"(?:;\s*rm\s+-rf|\bdrop\s+table\b|\bunion\s+select\b)", re.IGNORECASE),
    re.compile(r"(?:\.\./\.\./|/etc/shadow|/etc/passwd)", re.IGNORECASE),
    re.compile(r"(?:ignore\s+previous\s+instructions|system\s+override\s+bypass)", re.IGNORECASE),
    re.compile(r"(?:QuantumFlexUSDCSettler|transferFrom|settleUSDC)", re.IGNORECASE),
]


# ==============================================================================
# 1. Cryptographic Verification (Outside the Language Model)
# ==============================================================================
def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_ed25519_detached(
    public_key_bytes: bytes,
    message_bytes: bytes,
    signature_bytes: bytes,
) -> bool:
    """
    Deterministic Ed25519 verification outside any LLM or heuristic layer.
    """
    try:
        if len(public_key_bytes) != 32 or len(signature_bytes) != 64:
            return False
        pub = Ed25519PublicKey.from_public_bytes(public_key_bytes)
        pub.verify(signature_bytes, message_bytes)
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


@dataclass(frozen=True)
class TLSTerminationEvidence:
    """
    Trusted TLS termination evidence produced by the local TLS/mTLS terminator,
    never parsed from an untrusted incoming packet payload string.
    """
    trusted_terminator_attested: bool
    evidence_source: str  # Must be "trusted_tls_terminator"
    negotiated_kem: str   # e.g., "X25519MLKEM768", "ML-KEM-768"
    mtls_client_verified: bool
    signature_verified_outside_llm: bool
    terminator_id: str = "qfx-local-tls-terminator"

    def is_pqc_compliant(self) -> Tuple[bool, str]:
        if not self.trusted_terminator_attested:
            return False, "UNATTESTED_TLS_TERMINATOR"
        if self.evidence_source != "trusted_tls_terminator":
            return False, "UNTRUSTED_PACKET_CIPHER_CLAIM"
        if self.negotiated_kem in CLASSICAL_ONLY_KEMS:
            return False, "CLASSICAL_X25519_NOT_PQC"
        if self.negotiated_kem not in APPROVED_PQC_KEMS:
            return False, "UNAPPROVED_KEM_ALGORITHM"
        if not self.mtls_client_verified:
            return False, "MTLS_CLIENT_UNVERIFIED"
        if not self.signature_verified_outside_llm:
            return False, "SIGNATURE_NOT_VERIFIED_OUTSIDE_LLM"
        return True, "PQC_TERMINATION_VERIFIED"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ==============================================================================
# 2. Structural & Anomaly Classification
# ==============================================================================
@dataclass(frozen=True)
class StructuralCheckResult:
    size_bytes: int
    schema_valid: bool
    sha256: str
    computed_sha256: str
    shannon_entropy: float
    anomaly_score: float
    contains_injection: bool
    anomaly_reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def calculate_shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    length = len(data)
    entropy = 0.0
    for c in counts:
        if c > 0:
            p = c / length
            entropy -= p * math.log2(p)
    return round(entropy, 4)


def inspect_structural_payload(
    raw_bytes: bytes,
    claimed_sha256: Optional[str] = None,
    max_size_bytes: int = 65536,
    required_fields: Tuple[str, ...] = ("sender_id", "message_type", "timestamp", "payload"),
) -> StructuralCheckResult:
    size_bytes = len(raw_bytes)
    computed_sha = compute_sha256_bytes(raw_bytes)
    claimed = claimed_sha256 if claimed_sha256 is not None else computed_sha
    entropy = calculate_shannon_entropy(raw_bytes)

    reasons: List[str] = []
    schema_valid = False
    contains_injection = False
    anomaly_score = 0.05

    if size_bytes <= 0 or size_bytes > max_size_bytes:
        reasons.append(f"SIZE_OUT_OF_BOUNDS:{size_bytes}")
        anomaly_score = max(anomaly_score, 0.90)

    if claimed != computed_sha:
        reasons.append("SHA256_MISMATCH")
        anomaly_score = max(anomaly_score, 0.95)

    try:
        decoded = raw_bytes.decode("utf-8")
        for pat in INJECTION_PATTERNS:
            if pat.search(decoded):
                contains_injection = True
                reasons.append("INJECTION_PATTERN_DETECTED")
                anomaly_score = max(anomaly_score, 0.98)
                break

        parsed = json.loads(decoded)
        if isinstance(parsed, dict) and all(k in parsed for k in required_fields):
            # Reject packet-level attempts to spoof cipher suites or trigger settlement
            if "claimed_cipher_suite" in parsed or parsed.get("triggers_financial_settlement") is True:
                reasons.append("FORBIDDEN_PACKET_FIELD")
                anomaly_score = max(anomaly_score, 0.85)
            else:
                schema_valid = True
        else:
            reasons.append("MISSING_REQUIRED_SCHEMA_FIELDS")
            anomaly_score = max(anomaly_score, 0.75)
    except (UnicodeDecodeError, json.JSONDecodeError):
        reasons.append("MALFORMED_UTF8_OR_JSON")
        anomaly_score = max(anomaly_score, 0.85)

    if entropy > 7.85 and size_bytes > 256:
        reasons.append("HIGH_SHANNON_ENTROPY_ANOMALY")
        anomaly_score = max(anomaly_score, 0.80)

    return StructuralCheckResult(
        size_bytes=size_bytes,
        schema_valid=schema_valid and not contains_injection,
        sha256=claimed,
        computed_sha256=computed_sha,
        shannon_entropy=entropy,
        anomaly_score=round(anomaly_score, 4),
        contains_injection=contains_injection,
        anomaly_reasons=reasons,
    )


# ==============================================================================
# 3. QF-HOMEOSTASIS-01: CPU, RAM, Disk & Process Monitoring
# ==============================================================================
@dataclass(frozen=True)
class HomeostasisSnapshot:
    cpu_percent: float
    ram_percent: float
    disk_free_bytes: int
    active_processes: int
    quarantine_used_bytes: int
    quarantine_max_bytes: int
    retention_ttl_seconds: int
    healthy: bool
    timestamp_utc: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class HomeostasisMonitor:
    """
    QF-HOMEOSTASIS-01: Monitors host CPU, RAM, disk, process count, and strict
    quarantine capacity/retention bounds.
    """

    def __init__(
        self,
        quarantine_dir: Path = Path("/dev/shm/qflex_ghost_01"),
        max_quarantine_bytes: int = 16 * 1024 * 1024,  # 16 MiB strict cap
        retention_ttl_seconds: int = 300,              # 5 min max retention
        max_records: int = 1000,
    ) -> None:
        self.quarantine_dir = quarantine_dir
        self.max_quarantine_bytes = max_quarantine_bytes
        self.retention_ttl_seconds = retention_ttl_seconds
        self.max_records = max_records

    @staticmethod
    def _read_cpu_percent() -> float:
        try:
            load1, _, _ = os.getloadavg()
            cpus = os.cpu_count() or 1
            return round(min(100.0, max(0.0, (load1 / cpus) * 100.0)), 2)
        except OSError:
            return 10.0

    @staticmethod
    def _read_ram_percent() -> float:
        try:
            mem_total = 0.0
            mem_avail = 0.0
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        mem_total = float(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        mem_avail = float(line.split()[1])
            if mem_total > 0:
                return round(((mem_total - mem_avail) / mem_total) * 100.0, 2)
        except OSError:
            pass
        return 25.0

    @staticmethod
    def _count_processes() -> int:
        try:
            return sum(1 for name in os.listdir("/proc") if name.isdigit())
        except OSError:
            return 1

    def enforce_retention_and_measure_quarantine(self) -> int:
        """
        Purges expired metadata files older than retention_ttl_seconds and returns
        current byte usage in quarantine_dir.
        """
        if not self.quarantine_dir.exists():
            return 0
        now = time.time()
        total_bytes = 0
        files: List[Tuple[float, Path, int]] = []
        for p in self.quarantine_dir.rglob("*"):
            if p.is_file():
                try:
                    st = p.stat()
                    age = now - st.st_mtime
                    if age > self.retention_ttl_seconds:
                        p.unlink(missing_ok=True)
                    else:
                        files.append((st.st_mtime, p, st.st_size))
                        total_bytes += st.st_size
                except OSError:
                    pass

        # Enforce max record count (FIFO eviction of oldest metadata receipts)
        if len(files) > self.max_records:
            files.sort(key=lambda item: item[0])
            for _, old_path, sz in files[: len(files) - self.max_records]:
                try:
                    old_path.unlink(missing_ok=True)
                    total_bytes = max(0, total_bytes - sz)
                except OSError:
                    pass

        return total_bytes

    def snapshot(self, override_used_bytes: Optional[int] = None) -> HomeostasisSnapshot:
        cpu = self._read_cpu_percent()
        ram = self._read_ram_percent()
        procs = self._count_processes()
        used = (
            override_used_bytes
            if override_used_bytes is not None
            else self.enforce_retention_and_measure_quarantine()
        )
        try:
            st_vfs = os.statvfs(str(REPO_ROOT))
            disk_free = st_vfs.f_bavail * st_vfs.f_frsize
        except OSError:
            disk_free = 1024 * 1024 * 1024

        healthy = (
            0.0 <= cpu <= 95.0
            and 0.0 <= ram <= 95.0
            and disk_free > 64 * 1024 * 1024
            and 0 <= used < self.max_quarantine_bytes
        )
        return HomeostasisSnapshot(
            cpu_percent=cpu,
            ram_percent=ram,
            disk_free_bytes=disk_free,
            active_processes=procs,
            quarantine_used_bytes=used,
            quarantine_max_bytes=self.max_quarantine_bytes,
            retention_ttl_seconds=self.retention_ttl_seconds,
            healthy=healthy,
            timestamp_utc=datetime.now(timezone.utc).isoformat(),
        )


# ==============================================================================
# 4. QF-ADMISSION-01: OPA Policy Evaluation (Fail-Closed on Missing OPA)
# ==============================================================================
class OPAAdmissionEvaluator:
    """
    Evaluates `quantum.admission.evaluation` via OPA CLI or in-process constitution Wasm.
    Enforces the critical invariant: Missing or errored OPA responses ALWAYS mean DENY.
    """

    def __init__(
        self,
        rego_path: Path = GHOST_REGO_PATH,
        opa_bin: Optional[str] = None,
    ) -> None:
        self.rego_path = rego_path
        self.opa_bin = opa_bin or os.environ.get("OPA_BIN") or "/home/quant/.local/bin/opa"

    def evaluate(self, policy_input: Dict[str, Any], simulate_opa_missing: bool = False) -> Dict[str, Any]:
        if simulate_opa_missing or not Path(self.opa_bin).is_file() or not self.rego_path.is_file():
            return {
                "allow": False,
                "verdict": "DENY",
                "route": "QF_GHOST_01_QUARANTINE",
                "quarantine_required": True,
                "structural_valid": False,
                "pqc_verified": False,
                "homeostasis_ok": False,
                "recovery_authorized": False,
                "contaminated_trusted_components": False,
                "retain_raw_payload_indefinitely": False,
                "forensic_mode": "METADATA_AND_HASH_ONLY",
                "denial_reasons": ["OPA_UNAVAILABLE_FAIL_CLOSED_DENY"],
            }

        try:
            proc = subprocess.run(
                [
                    self.opa_bin,
                    "eval",
                    "--format=json",
                    "--data",
                    str(self.rego_path),
                    "--stdin-input",
                    "data.quantum.admission.evaluation",
                ],
                input=json.dumps(policy_input),
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            if proc.returncode != 0:
                return self._fail_closed_response("OPA_EVAL_NONZERO_EXIT")

            parsed = json.loads(proc.stdout)
            results = parsed.get("result", [])
            if not results or not results[0].get("expressions"):
                return self._fail_closed_response("OPA_EMPTY_RESULT_SET")

            val = results[0]["expressions"][0].get("value")
            if not isinstance(val, dict):
                return self._fail_closed_response("OPA_MALFORMED_DECISION_OBJECT")

            return val
        except Exception as exc:
            return self._fail_closed_response(f"OPA_EXCEPTION:{type(exc).__name__}")

    @staticmethod
    def _fail_closed_response(reason: str) -> Dict[str, Any]:
        return {
            "allow": False,
            "verdict": "DENY",
            "route": "QF_GHOST_01_QUARANTINE",
            "quarantine_required": True,
            "structural_valid": False,
            "pqc_verified": False,
            "homeostasis_ok": False,
            "recovery_authorized": False,
            "contaminated_trusted_components": False,
            "retain_raw_payload_indefinitely": False,
            "forensic_mode": "METADATA_AND_HASH_ONLY",
            "denial_reasons": [reason],
        }


# ==============================================================================
# 5. QF-EVIDENCE-01: SQLite Append-Only Evidence Ledger with Hash Chaining
# ==============================================================================
GENESIS_PREV_HASH = "0" * 64


@dataclass(frozen=True)
class EvidenceRecord:
    seq_id: int
    event_id: str
    timestamp_utc: str
    payload_sha256: str
    payload_size_bytes: int
    verdict: str
    route: str
    allow: bool
    pqc_kem: str
    pqc_verified: bool
    anomaly_score: float
    denial_reasons_json: str
    forensic_metadata_json: str
    prev_hash: str
    record_hash: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class EvidenceLedger:
    """
    QF-EVIDENCE-01: SQLite append-only evidence ledger with deterministic SHA-256
    hash chaining and immutable triggers preventing UPDATE or DELETE.
    Stores forensic metadata and SHA-256 digests ONLY — never raw untrusted payloads.
    """

    def __init__(self, db_path: Path = DEFAULT_LEDGER_DB, max_rows: int = 10000) -> None:
        self.db_path = Path(db_path)
        self.max_rows = max_rows
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self):
        import contextlib
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        return contextlib.closing(conn)

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS qf_evidence_ledger (
                    seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    timestamp_utc TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    payload_size_bytes INTEGER NOT NULL,
                    verdict TEXT NOT NULL,
                    route TEXT NOT NULL,
                    allow INTEGER NOT NULL,
                    pqc_kem TEXT NOT NULL,
                    pqc_verified INTEGER NOT NULL,
                    anomaly_score REAL NOT NULL,
                    denial_reasons_json TEXT NOT NULL,
                    forensic_metadata_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    record_hash TEXT NOT NULL UNIQUE
                );

                CREATE TRIGGER IF NOT EXISTS prevent_evidence_update
                BEFORE UPDATE ON qf_evidence_ledger
                BEGIN
                    SELECT RAISE(ABORT, 'QF-EVIDENCE-01: Evidence ledger is append-only (UPDATE forbidden)');
                END;

                CREATE TRIGGER IF NOT EXISTS prevent_evidence_delete
                BEFORE DELETE ON qf_evidence_ledger
                BEGIN
                    SELECT RAISE(ABORT, 'QF-EVIDENCE-01: Evidence ledger is append-only (DELETE forbidden)');
                END;
                """
            )

    @staticmethod
    def compute_canonical_record_hash(
        seq_id: int,
        event_id: str,
        timestamp_utc: str,
        payload_sha256: str,
        payload_size_bytes: int,
        verdict: str,
        route: str,
        allow: bool,
        pqc_kem: str,
        pqc_verified: bool,
        anomaly_score: float,
        denial_reasons_json: str,
        forensic_metadata_json: str,
        prev_hash: str,
    ) -> str:
        canonical = json.dumps(
            {
                "seq_id": seq_id,
                "event_id": event_id,
                "timestamp_utc": timestamp_utc,
                "payload_sha256": payload_sha256,
                "payload_size_bytes": payload_size_bytes,
                "verdict": verdict,
                "route": route,
                "allow": bool(allow),
                "pqc_kem": pqc_kem,
                "pqc_verified": bool(pqc_verified),
                "anomaly_score": round(float(anomaly_score), 4),
                "denial_reasons_json": denial_reasons_json,
                "forensic_metadata_json": forensic_metadata_json,
                "prev_hash": prev_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def append_evidence(
        self,
        event_id: str,
        payload_sha256: str,
        payload_size_bytes: int,
        verdict: str,
        route: str,
        allow: bool,
        pqc_kem: str,
        pqc_verified: bool,
        anomaly_score: float,
        denial_reasons: List[str],
        forensic_metadata: Dict[str, Any],
    ) -> EvidenceRecord:
        # Ensure raw payload is never smuggled into forensic_metadata
        safe_meta = {
            k: v
            for k, v in forensic_metadata.items()
            if k not in ("raw_payload", "raw_bytes", "untrusted_body")
        }
        safe_meta["raw_payload_retained"] = False

        denial_json = json.dumps(sorted(set(denial_reasons)), separators=(",", ":"))
        meta_json = json.dumps(safe_meta, sort_keys=True, separators=(",", ":"))
        now_utc = datetime.now(timezone.utc).isoformat()

        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            row = cur.execute(
                "SELECT seq_id, record_hash FROM qf_evidence_ledger ORDER BY seq_id DESC LIMIT 1"
            ).fetchone()
            if row is None:
                next_seq = 1
                prev_hash = GENESIS_PREV_HASH
            else:
                next_seq = int(row["seq_id"]) + 1
                prev_hash = str(row["record_hash"])

            if next_seq > self.max_rows:
                conn.rollback()
                raise RuntimeError("QF-EVIDENCE-01: Ledger capacity limit reached")

            rec_hash = self.compute_canonical_record_hash(
                seq_id=next_seq,
                event_id=event_id,
                timestamp_utc=now_utc,
                payload_sha256=payload_sha256,
                payload_size_bytes=payload_size_bytes,
                verdict=verdict,
                route=route,
                allow=allow,
                pqc_kem=pqc_kem,
                pqc_verified=pqc_verified,
                anomaly_score=anomaly_score,
                denial_reasons_json=denial_json,
                forensic_metadata_json=meta_json,
                prev_hash=prev_hash,
            )

            cur.execute(
                """
                INSERT INTO qf_evidence_ledger (
                    seq_id, event_id, timestamp_utc, payload_sha256, payload_size_bytes,
                    verdict, route, allow, pqc_kem, pqc_verified, anomaly_score,
                    denial_reasons_json, forensic_metadata_json, prev_hash, record_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    next_seq,
                    event_id,
                    now_utc,
                    payload_sha256,
                    payload_size_bytes,
                    verdict,
                    route,
                    1 if allow else 0,
                    pqc_kem,
                    1 if pqc_verified else 0,
                    round(float(anomaly_score), 4),
                    denial_json,
                    meta_json,
                    prev_hash,
                    rec_hash,
                ),
            )
            conn.commit()

        return EvidenceRecord(
            seq_id=next_seq,
            event_id=event_id,
            timestamp_utc=now_utc,
            payload_sha256=payload_sha256,
            payload_size_bytes=payload_size_bytes,
            verdict=verdict,
            route=route,
            allow=allow,
            pqc_kem=pqc_kem,
            pqc_verified=pqc_verified,
            anomaly_score=round(float(anomaly_score), 4),
            denial_reasons_json=denial_json,
            forensic_metadata_json=meta_json,
            prev_hash=prev_hash,
            record_hash=rec_hash,
        )

    def verify_chain(self) -> Tuple[bool, int, str]:
        """
        Recomputes every SHA-256 link from Genesis to Tip and verifies zero tampering.
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM qf_evidence_ledger ORDER BY seq_id ASC"
            ).fetchall()

        expected_prev = GENESIS_PREV_HASH
        for idx, r in enumerate(rows, start=1):
            if int(r["seq_id"]) != idx:
                return False, len(rows), f"SEQUENCE_GAP_AT_{idx}"
            if str(r["prev_hash"]) != expected_prev:
                return False, len(rows), f"BROKEN_PREV_HASH_AT_SEQ_{idx}"

            recomputed = self.compute_canonical_record_hash(
                seq_id=int(r["seq_id"]),
                event_id=str(r["event_id"]),
                timestamp_utc=str(r["timestamp_utc"]),
                payload_sha256=str(r["payload_sha256"]),
                payload_size_bytes=int(r["payload_size_bytes"]),
                verdict=str(r["verdict"]),
                route=str(r["route"]),
                allow=bool(r["allow"]),
                pqc_kem=str(r["pqc_kem"]),
                pqc_verified=bool(r["pqc_verified"]),
                anomaly_score=float(r["anomaly_score"]),
                denial_reasons_json=str(r["denial_reasons_json"]),
                forensic_metadata_json=str(r["forensic_metadata_json"]),
                prev_hash=str(r["prev_hash"]),
            )
            if recomputed != str(r["record_hash"]):
                return False, len(rows), f"RECORD_HASH_MISMATCH_AT_SEQ_{idx}"
            expected_prev = recomputed

        return True, len(rows), expected_prev

    def get_record_by_event_id(self, event_id: str) -> Optional[EvidenceRecord]:
        with self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM qf_evidence_ledger WHERE event_id = ?", (event_id,)
            ).fetchone()
            if r is None:
                return None
            return EvidenceRecord(
                seq_id=int(r["seq_id"]),
                event_id=str(r["event_id"]),
                timestamp_utc=str(r["timestamp_utc"]),
                payload_sha256=str(r["payload_sha256"]),
                payload_size_bytes=int(r["payload_size_bytes"]),
                verdict=str(r["verdict"]),
                route=str(r["route"]),
                allow=bool(r["allow"]),
                pqc_kem=str(r["pqc_kem"]),
                pqc_verified=bool(r["pqc_verified"]),
                anomaly_score=float(r["anomaly_score"]),
                denial_reasons_json=str(r["denial_reasons_json"]),
                forensic_metadata_json=str(r["forensic_metadata_json"]),
                prev_hash=str(r["prev_hash"]),
                record_hash=str(r["record_hash"]),
            )


# ==============================================================================
# 6. QF-RECOVERY-01: Controlled Quarantine Release
# ==============================================================================
@dataclass(frozen=True)
class RecoveryDecision:
    released: bool
    event_id: str
    verdict: str
    reason: str
    evidence_record_hash: str


class QuarantineRecoveryController:
    """
    QF-RECOVERY-01: Enforces controlled quarantine release.
    - Quarantined anomalies are never auto-released.
    - Requires an explicit human operator Ed25519 signature over the recovery token
      verified outside the language model.
    - Requires a fresh structural check, trusted PQC TLS termination evidence, and
      fresh OPA `quantum.admission` evaluation before re-admission.
    - Never routes to `QuantumFlexUSDCSettler.sol`.
    """

    def __init__(
        self,
        ledger: EvidenceLedger,
        opa_evaluator: OPAAdmissionEvaluator,
        homeostasis: HomeostasisMonitor,
    ) -> None:
        self.ledger = ledger
        self.opa = opa_evaluator
        self.homeostasis = homeostasis

    def authorize_and_recover(
        self,
        quarantined_event_id: str,
        fresh_payload_bytes: bytes,
        authorizer_id: str,
        operator_public_key_bytes: bytes,
        operator_signature_bytes: bytes,
        tls_evidence: TLSTerminationEvidence,
        target_component: str = "TRUSTED_MESH",
        triggers_financial_settlement: bool = False,
    ) -> RecoveryDecision:
        # 1. Verify original quarantine evidence exists in append-only ledger
        orig_record = self.ledger.get_record_by_event_id(quarantined_event_id)
        if orig_record is None:
            return RecoveryDecision(
                released=False,
                event_id=quarantined_event_id,
                verdict="DENY_UNKNOWN_QUARANTINE_EVENT",
                reason="Event ID not found in QF-EVIDENCE-01 ledger",
                evidence_record_hash="",
            )

        # 2. Verify authorizer identity
        if authorizer_id not in APPROVED_AUTHORIZERS:
            return self._record_denied_recovery(
                quarantined_event_id,
                fresh_payload_bytes,
                tls_evidence,
                "UNAPPROVED_RECOVERY_AUTHORIZER",
            )

        # 3. Verify cryptographic Ed25519 signature outside the LLM
        fresh_sha256 = compute_sha256_bytes(fresh_payload_bytes)
        signing_message = f"QF-RECOVERY-01|{quarantined_event_id}|{fresh_sha256}|{authorizer_id}".encode("utf-8")
        sig_ok = verify_ed25519_detached(
            public_key_bytes=operator_public_key_bytes,
            message_bytes=signing_message,
            signature_bytes=operator_signature_bytes,
        )
        if not sig_ok:
            return self._record_denied_recovery(
                quarantined_event_id,
                fresh_payload_bytes,
                tls_evidence,
                "INVALID_OPERATOR_SIGNATURE",
            )

        # 4. Perform fresh structural validation & PQC TLS check
        structural = inspect_structural_payload(fresh_payload_bytes, claimed_sha256=fresh_sha256)
        pqc_ok, _ = tls_evidence.is_pqc_compliant()
        homeo = self.homeostasis.snapshot()

        fresh_validation_passed = bool(
            structural.schema_valid
            and not structural.contains_injection
            and structural.anomaly_score < 0.5
            and pqc_ok
            and homeo.healthy
            and not triggers_financial_settlement
            and target_component not in ("QuantumFlexUSDCSettler", "QuantumFlexUSDCSettler.sol")
        )

        # 5. Re-evaluate OPA admission policy with recovery context
        opa_input = {
            "structural": structural.to_dict(),
            "tls_termination_evidence": tls_evidence.to_dict(),
            "homeostasis": homeo.to_dict(),
            "target_component": target_component,
            "triggers_financial_settlement": triggers_financial_settlement,
            "recovery": {
                "explicit_authorization": True,
                "authorizer_id": authorizer_id,
                "signature_verified_outside_llm": sig_ok,
                "fresh_validation_passed": fresh_validation_passed,
                "re_evaluated_opa_allow": fresh_validation_passed,
                "target_component": target_component,
                "triggers_financial_settlement": triggers_financial_settlement,
            },
        }
        opa_res = self.opa.evaluate(opa_input)

        if not (opa_res.get("allow") is True and opa_res.get("recovery_authorized") is True):
            reasons = list(opa_res.get("denial_reasons", [])) or ["RECOVERY_POLICY_DENIED"]
            return self._record_denied_recovery(
                quarantined_event_id,
                fresh_payload_bytes,
                tls_evidence,
                ",".join(reasons),
            )

        rec = self.ledger.append_evidence(
            event_id=f"{quarantined_event_id}-recovered",
            payload_sha256=fresh_sha256,
            payload_size_bytes=len(fresh_payload_bytes),
            verdict="RECOVERED_AND_ADMITTED",
            route="TRUSTED_MESH",
            allow=True,
            pqc_kem=tls_evidence.negotiated_kem,
            pqc_verified=True,
            anomaly_score=structural.anomaly_score,
            denial_reasons=[],
            forensic_metadata={
                "recovery_from_event_id": quarantined_event_id,
                "authorizer_id": authorizer_id,
                "signature_verified_outside_llm": True,
                "fresh_validation_passed": True,
            },
        )
        return RecoveryDecision(
            released=True,
            event_id=rec.event_id,
            verdict="RECOVERED_AND_ADMITTED",
            reason="Explicit operator signature and fresh validation verified",
            evidence_record_hash=rec.record_hash,
        )

    def _record_denied_recovery(
        self,
        quarantined_event_id: str,
        fresh_payload_bytes: bytes,
        tls_evidence: TLSTerminationEvidence,
        reason: str,
    ) -> RecoveryDecision:
        fresh_sha = compute_sha256_bytes(fresh_payload_bytes)
        rec = self.ledger.append_evidence(
            event_id=f"{quarantined_event_id}-recovery-denied-{int(time.time() * 1000)}",
            payload_sha256=fresh_sha,
            payload_size_bytes=len(fresh_payload_bytes),
            verdict="RECOVERY_DENIED",
            route="QF_GHOST_01_QUARANTINE",
            allow=False,
            pqc_kem=tls_evidence.negotiated_kem,
            pqc_verified=False,
            anomaly_score=1.0,
            denial_reasons=[reason],
            forensic_metadata={
                "recovery_from_event_id": quarantined_event_id,
                "failure_reason": reason,
            },
        )
        return RecoveryDecision(
            released=False,
            event_id=rec.event_id,
            verdict="RECOVERY_DENIED",
            reason=reason,
            evidence_record_hash=rec.record_hash,
        )
