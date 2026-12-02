#!/usr/bin/env python3
"""
QuantumFlex QPU Provenance Pulse Producer (W1)
==============================================
Converts verified read-only IBM Quantum LIVE_RECEIPT_*.json files into signed
`qpu.provenance` telemetry pulses for the existing Kafka -> AMARA -> Ledger
pipeline.

Hard invariants:
- Credited entropy = 0 (physical-experiment provenance only, never RNG).
- Refuses any receipt unless `comparison.all_match is True` and the file's
  SHA-256 matches `docs/evidence/qf_prov_01/SHA256SUMS`.
- Never emits raw counts arrays, API keys, tokens, or seeds.
- Deterministic `event_id` (`qpu-prov:<job_id>:<receipt_sha256[:16]>`) and
  deterministic `retrieved_at` so replays are idempotent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.kafka_security import kafka_security_kwargs  # noqa: E402
from src.telemetry_signing import load_private_key, sign_pulse  # noqa: E402

try:
    from kafka import KafkaProducer
    KAFKA_AVAILABLE = True
except ImportError:
    KAFKA_AVAILABLE = False

DEFAULT_EVIDENCE_DIR = REPO_ROOT / "docs" / "evidence" / "qf_prov_01"
DEFAULT_SHA256SUMS = DEFAULT_EVIDENCE_DIR / "SHA256SUMS"
DEFAULT_SPOOL_FILE = Path.home() / ".local" / "share" / "quantum-flex-mycelium" / "telemetry_spool.jsonl"

ALLOWED_BACKENDS = frozenset({"ibm_kingston", "ibm_marrakesh", "ibm_fez"})
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
FORBIDDEN_SECRET_RE = re.compile(r"apikey|token|seed|BEGIN", re.IGNORECASE)


class ProvenanceReceiptError(ValueError):
    """Raised when a QPU receipt fails integrity or schema verification."""


def load_sha256sums(sums_path: Path) -> dict[str, str]:
    """Parse a standard `sha256sum` file into {filename: hex_digest}."""
    if not sums_path.exists():
        raise ProvenanceReceiptError(f"SHA256SUMS file not found: {sums_path}")
    mapping: dict[str, str] = {}
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        digest, filename = parts[0].lower(), parts[-1].lstrip("*")
        if HEX64_RE.match(digest):
            mapping[filename] = digest
    return mapping


def compute_file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_and_build_pulse(
    receipt_path: Path,
    sha256sums_path: Path = DEFAULT_SHA256SUMS,
    *,
    hostname: str | None = None,
    retrieved_at: str | None = None,
) -> dict[str, Any]:
    """Verify a LIVE_RECEIPT JSON file against SHA256SUMS and build a `qpu.provenance` pulse."""
    if not receipt_path.is_file():
        raise ProvenanceReceiptError(f"Receipt file not found: {receipt_path}")

    receipt_sha256 = compute_file_sha256(receipt_path)
    sums = load_sha256sums(sha256sums_path)
    expected_for_name = sums.get(receipt_path.name)
    if expected_for_name != receipt_sha256:
        raise ProvenanceReceiptError(
            f"SHA256SUMS mismatch for {receipt_path.name}: "
            f"actual={receipt_sha256}, expected={expected_for_name}"
        )

    try:
        raw = json.loads(receipt_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProvenanceReceiptError(f"Invalid JSON in {receipt_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ProvenanceReceiptError("Receipt root must be a JSON object")

    comparison = raw.get("comparison")
    if not isinstance(comparison, dict) or comparison.get("all_match") is not True:
        raise ProvenanceReceiptError("Receipt comparison.all_match is not strictly true")

    job_id = raw.get("job_id")
    backend = raw.get("backend")
    job_status = raw.get("job_status")
    measurement_digest = raw.get("measurement_digest_sha256")
    isa_hashes = raw.get("isa_circuit_sha256")

    if not isinstance(job_id, str) or not job_id.strip() or "|" in job_id:
        raise ProvenanceReceiptError(f"Invalid job_id: {job_id!r}")
    if backend not in ALLOWED_BACKENDS:
        raise ProvenanceReceiptError(f"Backend {backend!r} not in allowlist {sorted(ALLOWED_BACKENDS)}")
    if job_status != "DONE":
        raise ProvenanceReceiptError(f"Unexpected job_status: {job_status!r} (expected 'DONE')")
    if not isinstance(measurement_digest, str) or not HEX64_RE.match(measurement_digest):
        raise ProvenanceReceiptError("Invalid measurement_digest_sha256")
    if (
        not isinstance(isa_hashes, list)
        or not isa_hashes
        or not all(isinstance(h, str) and HEX64_RE.match(h) for h in isa_hashes)
    ):
        raise ProvenanceReceiptError("Invalid isa_circuit_sha256 list")

    metrics = raw.get("metrics")
    ghz_fidelity_bps: int | None = None
    ucb_bps: int | None = None
    if metrics is not None:
        if not isinstance(metrics, dict):
            raise ProvenanceReceiptError("metrics must be an object when present")
        if "correlation_bps" in metrics and metrics["correlation_bps"] is not None:
            val = metrics["correlation_bps"]
            if isinstance(val, bool) or not isinstance(val, int) or not (0 <= val <= 10000):
                raise ProvenanceReceiptError(f"Invalid correlation_bps: {val!r}")
            ghz_fidelity_bps = val
        if "witness_ucb_bps" in metrics and metrics["witness_ucb_bps"] is not None:
            val = metrics["witness_ucb_bps"]
            if isinstance(val, bool) or not isinstance(val, int) or not (-10000 <= val <= 10000):
                raise ProvenanceReceiptError(f"Invalid witness_ucb_bps: {val!r}")
            ucb_bps = val

    # Deterministic timestamp from receipt file mtime unless explicitly provided,
    # so replaying the same receipt produces the exact same canonical signed payload.
    ts = retrieved_at or datetime.fromtimestamp(
        receipt_path.stat().st_mtime, tz=timezone.utc
    ).isoformat(timespec="seconds")

    event_id = f"qpu-prov:{job_id}:{receipt_sha256[:16]}"
    pulse: dict[str, Any] = {
        "event_id": event_id,
        "kind": "qpu.provenance",
        "hostname": hostname or socket.gethostname(),
        "timestamp": ts,
        "retrieved_at": ts,
        "status": "QPU_PROVENANCE_VERIFIED",
        "verdict": "ADMIT",
        "principal": "reader-service-id",
        "credited_entropy_bits": 0,
        "job_id": job_id,
        "backend": backend,
        "job_status": job_status,
        "measurement_digest": measurement_digest,
        "isa_circuit_sha256": list(isa_hashes),
        "ghz_fidelity_bps": ghz_fidelity_bps,
        "ucb_bps": ucb_bps,
        "receipt_sha256": receipt_sha256,
    }

    serialized = json.dumps(pulse, sort_keys=True, separators=(",", ":"))
    if FORBIDDEN_SECRET_RE.search(serialized):
        raise ProvenanceReceiptError("Produced pulse matched forbidden secret pattern")

    return pulse


def seal_pulse(pulse: dict[str, Any], env: dict[str, str] | None = None) -> dict[str, Any]:
    """Wrap pulse in a signed Ed25519 envelope when QF_TELEMETRY_SIGNING_KEY is configured."""
    env_map = os.environ if env is None else env
    key_path = env_map.get("QF_TELEMETRY_SIGNING_KEY", "").strip()
    if not key_path:
        return pulse
    key_id = env_map.get("QF_TELEMETRY_KEY_ID", "qfx-yoga-telemetry-v1").strip()
    key = load_private_key(key_path)
    return sign_pulse(pulse, key, key_id)


def append_spool(envelope: dict[str, Any], spool_file: Path = DEFAULT_SPOOL_FILE) -> None:
    """Append a single envelope to the 0600 JSONL spool file."""
    spool_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(spool_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(envelope, sort_keys=True, separators=(",", ":")) + "\n")
    os.chmod(spool_file, 0o600)


def emit_envelope(
    envelope: dict[str, Any],
    *,
    broker: str,
    topic: str,
    spool_file: Path,
    spool_only: bool = False,
) -> str:
    """Produce to Kafka or fall back to local JSONL spool. Returns 'kafka' or 'spool'."""
    if spool_only or not KAFKA_AVAILABLE:
        append_spool(envelope, spool_file)
        return "spool"
    producer = None
    try:
        producer = KafkaProducer(
            bootstrap_servers=[broker],
            value_serializer=lambda v: json.dumps(v).encode("utf-8"),
            request_timeout_ms=10000,
            acks="all",
            retries=3,
            max_in_flight_requests_per_connection=1,
            **kafka_security_kwargs(),
        )
        fut = producer.send(topic, value=envelope)
        fut.get(timeout=12)
        producer.flush(timeout=5)
        return "kafka"
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] Kafka produce failed ({type(exc).__name__}: {exc}); spooling locally.", file=sys.stderr)
        append_spool(envelope, spool_file)
        return "spool"
    finally:
        if producer is not None:
            try:
                producer.close(timeout=1)
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Emit signed qpu.provenance telemetry pulses from verified receipts.")
    ap.add_argument("receipts", nargs="*", help="Paths to LIVE_RECEIPT_*.json files")
    ap.add_argument("--all", action="store_true", help="Process all LIVE_RECEIPT_*.json in docs/evidence/qf_prov_01/")
    ap.add_argument("--sha256sums", default=str(DEFAULT_SHA256SUMS), help="Path to SHA256SUMS")
    ap.add_argument("--broker", default=os.getenv("QF_KAFKA_BROKER", "127.0.0.1:9092"))
    ap.add_argument("--topic", default=os.getenv("QF_KAFKA_TOPIC", "qf-telemetry"))
    ap.add_argument("--spool-file", default=str(DEFAULT_SPOOL_FILE))
    ap.add_argument("--spool-only", action="store_true", help="Write directly to local spool without Kafka")
    ap.add_argument("--dry-run", action="store_true", help="Verify and print JSON pulses without producing")
    args = ap.parse_args(argv)

    paths: list[Path] = [Path(p) for p in args.receipts]
    if args.all:
        paths.extend(sorted(DEFAULT_EVIDENCE_DIR.glob("LIVE_RECEIPT_*.json")))
    if not paths:
        ap.error("Provide one or more receipt paths or pass --all")

    sums_path = Path(args.sha256sums)
    spool_path = Path(args.spool_file)

    for path in paths:
        try:
            pulse = verify_and_build_pulse(path, sums_path)
            envelope = seal_pulse(pulse)
        except Exception as exc:
            print(f"[REFUSED] {path.name}: {exc}", file=sys.stderr)
            return 1

        if args.dry_run:
            print(json.dumps(envelope, sort_keys=True))
            continue

        dest = emit_envelope(
            envelope,
            broker=args.broker,
            topic=args.topic,
            spool_file=spool_path,
            spool_only=args.spool_only,
        )
        print(f"[OK] {pulse['event_id']} ({pulse['backend']}) -> {dest}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
