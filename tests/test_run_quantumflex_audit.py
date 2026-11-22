"""Unit and fail-closed regression tests for scripts/run_quantumflex_audit.py."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.run_quantumflex_audit import QuantumFlexAuditor


def _by_name(auditor: QuantumFlexAuditor) -> dict:
    return {r["test"]: r for r in auditor.results}


def test_athena_audit_passes_on_401_gate_and_loopback_query(monkeypatch):
    auditor = QuantumFlexAuditor()

    monkeypatch.setattr(
        auditor,
        "http_get_json",
        lambda url, timeout=5.0: (
            (True, {"models": [{"name": "qwen2.5-coder:7b"}, {"name": "nomic-embed-text:latest"}]}, 2.0)
            if "11434" in url
            else (True, {"vector_count": 1744}, 1.0)
        ),
    )

    def fake_post(url, payload, timeout=5.0):
        if ":9001/api/athena/query" in url:
            return 401, "HTTP Error 401: Unauthorized", 1.5
        if ":8001/query" in url:
            return 200, {"answer": "R >= O", "sources": [{"id": 1}], "retrieval_status": "VERIFIED"}, 12.0
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(auditor, "http_post_json_with_status", fake_post)
    auditor.audit_ai_cluster()
    res = _by_name(auditor)
    assert res["Athena Gateway Auth Gate"]["passed"] is True
    assert "401" in res["Athena Gateway Auth Gate"]["detail"]
    assert res["Athena Vector Query"]["passed"] is True


@pytest.mark.parametrize("bad_status", [200, 500, None])
def test_athena_auth_gate_fails_if_unsigned_post_not_401(monkeypatch, bad_status):
    auditor = QuantumFlexAuditor()
    monkeypatch.setattr(auditor, "http_get_json", lambda url, timeout=5.0: (True, {"models": [], "vector_count": 1}, 1.0))

    def fake_post(url, payload, timeout=5.0):
        if ":9001/api/athena/query" in url:
            return bad_status, {"answer": "leaked"}, 1.0
        return 200, {"answer": "ok", "sources": [1]}, 1.0

    monkeypatch.setattr(auditor, "http_post_json_with_status", fake_post)
    auditor.audit_ai_cluster()
    res = _by_name(auditor)
    assert res["Athena Gateway Auth Gate"]["passed"] is False


@pytest.mark.parametrize("bad_status", [200, 403, None])
def test_invariant_auth_gate_fails_if_unsigned_post_not_401(monkeypatch, bad_status):
    auditor = QuantumFlexAuditor()
    monkeypatch.setattr(
        auditor,
        "http_post_json_with_status",
        lambda url, payload, timeout=5.0: (bad_status, {}, 1.0),
    )
    monkeypatch.setattr(
        "sentinel.invariant_gate.evaluate_all_invariants",
        lambda evaluator="quantumflex_audit": {
            "all_allowed": True,
            "overall_verdict": "ALLOW",
            "evaluations": {"system_solvency": {"allowed": True}},
        },
    )
    auditor.audit_invariant_gate()
    res = _by_name(auditor)
    assert res["Invariant Gateway Auth Gate"]["passed"] is False
    assert res["Universal Invariant (R >= O)"]["passed"] is True


def test_invariant_gate_fails_closed_when_any_invariant_denied(monkeypatch):
    auditor = QuantumFlexAuditor()
    monkeypatch.setattr(
        auditor,
        "http_post_json_with_status",
        lambda url, payload, timeout=5.0: (401, "HTTP Error 401: Unauthorized", 1.0),
    )
    monkeypatch.setattr(
        "sentinel.invariant_gate.evaluate_all_invariants",
        lambda evaluator="quantumflex_audit": {
            "all_allowed": False,
            "overall_verdict": "DENY",
            "evaluations": {
                "system_solvency": {"allowed": True},
                "tpm_attestation": {"allowed": False},
            },
        },
    )
    auditor.audit_invariant_gate()
    res = _by_name(auditor)
    assert res["Invariant Gateway Auth Gate"]["passed"] is True
    assert res["Universal Invariant (R >= O)"]["passed"] is False
    assert "tpm_attestation" in res["Universal Invariant (R >= O)"]["detail"]


def test_cli_help_exits_cleanly():
    proc = subprocess.run(
        [sys.executable, str(ROOT_DIR / "scripts" / "run_quantumflex_audit.py"), "--help"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0
    assert "--with-mutation-check" in proc.stdout
