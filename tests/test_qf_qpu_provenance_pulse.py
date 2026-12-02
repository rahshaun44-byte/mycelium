"""Tests for W1 (scripts/qf_qpu_provenance_pulse.py) and W2 (sentinel/policies/qpu_provenance.rego)."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scripts.qf_qpu_provenance_pulse import (
    DEFAULT_EVIDENCE_DIR,
    DEFAULT_SHA256SUMS,
    ProvenanceReceiptError,
    main as pulse_main,
    seal_pulse,
    verify_and_build_pulse,
)
from src.telemetry_signing import engine_line, verify_envelope

REPO_ROOT = Path(__file__).resolve().parent.parent
REGO_FILE = REPO_ROOT / "sentinel" / "policies" / "qpu_provenance.rego"
SECRET_RE = re.compile(r"apikey|token|seed|BEGIN", re.IGNORECASE)


def _all_live_receipts() -> list[Path]:
    return sorted(DEFAULT_EVIDENCE_DIR.glob("LIVE_RECEIPT_*.json"))


def test_all_six_live_receipts_build_valid_pulses_with_no_secrets() -> None:
    receipts = _all_live_receipts()
    assert len(receipts) == 6

    event_ids = set()
    for path in receipts:
        pulse = verify_and_build_pulse(path, DEFAULT_SHA256SUMS, hostname="qfx-yoga")
        assert pulse["kind"] == "qpu.provenance"
        assert pulse["principal"] == "reader-service-id"
        assert pulse["credited_entropy_bits"] == 0
        assert "counts" not in pulse
        assert "pubs" not in pulse
        assert not SECRET_RE.search(json.dumps(pulse))
        event_ids.add(pulse["event_id"])

        # Validate against W2 Rego policy when opa and policy file are available
        if shutil.which("opa") and REGO_FILE.exists():
            res = subprocess.run(
                ["opa", "eval", "-d", str(REGO_FILE), "-I", "data.quantumflex.qpu_provenance.allow"],
                input=json.dumps(pulse),
                text=True,
                capture_output=True,
                check=True,
            )
            out = json.loads(res.stdout)
            assert out["result"][0]["expressions"][0]["value"] is True, f"OPA rejected {path.name}"

    assert len(event_ids) == 6


def test_replay_produces_identical_idempotent_signed_envelope(tmp_path: Path) -> None:
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    key_path = tmp_path / "telemetry.pem"
    key_path.write_bytes(
        priv.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    env = {"QF_TELEMETRY_SIGNING_KEY": str(key_path), "QF_TELEMETRY_KEY_ID": "qfx-test-v1"}

    receipt = _all_live_receipts()[0]
    p1 = verify_and_build_pulse(receipt, DEFAULT_SHA256SUMS, hostname="qfx-yoga")
    p2 = verify_and_build_pulse(receipt, DEFAULT_SHA256SUMS, hostname="qfx-yoga")
    assert p1 == p2

    e1 = seal_pulse(p1, env=env)
    e2 = seal_pulse(p2, env=env)
    assert e1["event_id"] == e2["event_id"]
    assert e1["signed"] == e2["signed"]
    assert e1["sig"] == e2["sig"]

    verified = verify_envelope(e1, {"qfx-test-v1": pub})
    assert verified.event_id == p1["event_id"]
    assert verified.pulse["job_id"] == p1["job_id"]

    line = engine_line(e1)
    assert line.startswith("TELEMETRY|")
    assert "\n" not in line


def test_refuses_tampered_receipt_sha_mismatch(tmp_path: Path) -> None:
    src = _all_live_receipts()[0]
    tampered = tmp_path / src.name
    data = json.loads(src.read_text(encoding="utf-8"))
    data["job_status"] = "TAMPERED"
    tampered.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ProvenanceReceiptError, match="SHA256SUMS mismatch"):
        verify_and_build_pulse(tampered, DEFAULT_SHA256SUMS)


def test_refuses_all_match_false_even_if_in_sha256sums(tmp_path: Path) -> None:
    src = _all_live_receipts()[0]
    bad = tmp_path / src.name
    data = json.loads(src.read_text(encoding="utf-8"))
    data["comparison"]["all_match"] = False
    raw_bytes = json.dumps(data).encode("utf-8")
    bad.write_bytes(raw_bytes)

    import hashlib
    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"{hashlib.sha256(raw_bytes).hexdigest()}  {bad.name}\n", encoding="utf-8")

    with pytest.raises(ProvenanceReceiptError, match="all_match"):
        verify_and_build_pulse(bad, sums)


def test_cli_spool_only_writes_0600_jsonl_for_all_six(tmp_path: Path) -> None:
    spool = tmp_path / "telemetry_spool.jsonl"
    rc = pulse_main(["--all", "--spool-only", "--spool-file", str(spool)])
    assert rc == 0
    lines = [ln for ln in spool.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 6
    mode = stat.S_IMODE(os.stat(spool).st_mode)
    assert mode == 0o600


def test_cli_refuses_tampered_receipt_with_nonzero_exit(tmp_path: Path) -> None:
    src = _all_live_receipts()[0]
    tampered = tmp_path / src.name
    tampered.write_text(src.read_text(encoding="utf-8") + " ", encoding="utf-8")
    rc = pulse_main([str(tampered), "--dry-run"])
    assert rc == 1
