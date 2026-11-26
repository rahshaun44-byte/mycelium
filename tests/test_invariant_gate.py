#!/usr/bin/env python3
"""
Unit tests for Quantum Flex System Integrity & Hardware Attestation Gate.
Validates real host memory telemetry (/proc/meminfo), Pluton TPM 2.0 NVRAM,
and PCR 15 register observation.
Distinguishes Solvency, Anchor Integrity, PCR Observation, and Attestation.
"""

import os
import pytest

from sentinel.invariant_gate import (
    check_system_solvency,
    check_tpm_anchor,
    check_tpm_pcr,
    check_tpm_attestation,
    evaluate_all_invariants,
)


def test_system_solvency_reads_procfs():
    """Verify check_system_solvency reads actual Linux kernel procfs telemetry."""
    telemetry = check_system_solvency()
    assert telemetry["domain"] == "digital"
    assert telemetry["resource_type"] == "SYSTEM_SOLVENCY"
    assert telemetry["available"] > 0
    assert telemetry["obligated"] >= 0
    assert telemetry["available"] >= telemetry["obligated"]
    assert telemetry["condition"] == "AVAILABLE >= OBLIGATED"
    assert telemetry["max_staleness_seconds"] == 30


def test_tpm_anchor_integrity_structure():
    """Verify check_tpm_anchor queries hardware NVRAM and software ledger tip."""
    telemetry = check_tpm_anchor()
    assert telemetry["domain"] == "hardware"
    assert telemetry["resource_type"] == "TPM_ANCHOR"
    assert "hardware_anchor" in telemetry
    assert "ledger_tip" in telemetry
    assert telemetry["condition"] == "HARDWARE == LEDGER"


def test_tpm_pcr_observation_reads_register():
    """Verify check_tpm_pcr queries live PCR register on TPM silicon."""
    telemetry = check_tpm_pcr(15)
    assert telemetry["domain"] == "hardware"
    assert telemetry["resource_type"] == "TPM_PCR15"
    assert "pcr_value" in telemetry
    assert telemetry["condition"] == "PCR READ SUCCESSFULLY"
    pcr = telemetry["pcr_value"]
    assert len(pcr) == 64 or "UNAVAILABLE" in pcr


def test_tpm_attestation_reports_unverified_quote():
    """Verify check_tpm_attestation truthfully reports unverified quote without overclaiming."""
    telemetry = check_tpm_attestation()
    assert telemetry["domain"] == "cryptographic"
    assert telemetry["resource_type"] == "TPM_ATTESTATION"
    assert telemetry["quote_verified"] is False
    assert telemetry["condition"] == "TPM QUOTE NOT VERIFIED"


def test_purged_unsupported_resources():
    """Verify obsolete water resources remain absent from the admission gate."""
    import sentinel.invariant_gate as gate_mod
    assert not hasattr(gate_mod, "check_physical_water")
    assert not hasattr(gate_mod, "check_water")


def test_composite_system_integrity_structure():
    """Verify composite audit structure cleanly separates the four states."""
    res = evaluate_all_invariants(evaluator="pytest_audit")
    assert "evaluations" in res
    evals = res["evaluations"]
    assert "system_solvency" in evals
    assert "tpm_anchor" in evals
    assert "tpm_pcr15" in evals
    assert "tpm_attestation" in evals
    assert evals["tpm_attestation"]["verdict"] == "NOT_ATTESTED"
    assert "overall_verdict" in res


def _stub_composite(monkeypatch, attestation_allowed: bool):
    """Stub every measurement and evaluation so only the composition rule is under test."""
    import sentinel.invariant_gate as gate_mod

    for name, rtype in (
        ("check_system_solvency", "SYSTEM_SOLVENCY"),
        ("check_tpm_anchor", "TPM_ANCHOR"),
        ("check_tpm_attestation", "TPM_ATTESTATION"),
    ):
        monkeypatch.setattr(gate_mod, name, lambda rtype=rtype: {"resource_type": rtype})
    monkeypatch.setattr(gate_mod, "check_tpm_pcr", lambda idx=15: {"resource_type": "TPM_PCR15"})

    def fake_evaluate(payload, evaluator="test"):
        allowed = attestation_allowed if payload["resource_type"] == "TPM_ATTESTATION" else True
        return {"allowed": allowed, "verdict": "STUB", "reason": "stub", "payload": payload}

    monkeypatch.setattr(gate_mod, "evaluate_invariant", fake_evaluate)
    return gate_mod


def test_composite_denies_without_verified_attestation(monkeypatch):
    """Admission requires attestation: solvency, anchor, and PCR alone must not ADMIT."""
    gate_mod = _stub_composite(monkeypatch, attestation_allowed=False)
    res = gate_mod.evaluate_all_invariants(evaluator="pytest_attestation_required")
    assert res["all_allowed"] is False
    assert res["overall_verdict"] == "DENY"


def test_composite_admits_only_when_all_four_allow(monkeypatch):
    """Guard against over-correction: all four invariants allowing still yields ADMIT."""
    gate_mod = _stub_composite(monkeypatch, attestation_allowed=True)
    res = gate_mod.evaluate_all_invariants(evaluator="pytest_attestation_required")
    assert res["all_allowed"] is True
    assert res["overall_verdict"] == "ADMIT"


# --- 2026-11-23: attestation must come from a verifier, never from an environment flag ---------------

@pytest.mark.parametrize("name,value", [
    ("QF_TPM_ATTESTATION_VERIFIED", "1"),
    ("QF_HARDWARE_ATTESTATION", "VERIFIED"),
    ("PIXEL_OPERATOR_KEY_ATTESTED", "1"),
])
def test_attestation_env_flags_do_not_count_as_verified(monkeypatch, name, value):
    """An environment variable is not a TPM quote. Setting one must not mark attestation verified."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)  # exercise the production path
    monkeypatch.setenv(name, value)
    payload = check_tpm_attestation()
    assert payload["quote_verified"] is False
    assert payload["reserve_measured"] == "UNVERIFIED_QUOTE"


def test_explicit_verifier_result_is_still_honoured():
    """A caller that has actually verified a quote can still say so explicitly."""
    assert check_tpm_attestation(verified=True)["quote_verified"] is True
    assert check_tpm_attestation(verified=False)["quote_verified"] is False


def test_evaluate_invariant_reports_whether_the_audit_was_committed(monkeypatch):
    """The result must say whether the audit row was written, so callers never claim a commit that failed."""
    import sentinel.invariant_gate as gate_mod
    monkeypatch.setattr(gate_mod, "query_opa_invariant", lambda payload: (False, "DENY", "test"))
    monkeypatch.setattr(gate_mod, "log_invariant_audit", lambda **kw: False)
    assert gate_mod.evaluate_invariant({"domain": "x"}, evaluator="pytest")["audit_committed"] is False
    monkeypatch.setattr(gate_mod, "log_invariant_audit", lambda **kw: True)
    assert gate_mod.evaluate_invariant({"domain": "x"}, evaluator="pytest")["audit_committed"] is True


def test_wasm_evaluator_failure_is_reported_not_silent(monkeypatch, caplog):
    """If the in-process Wasm evaluator crashes, the fallback to HTTP OPA must be logged, and an
    unreachable fallback must still deny."""
    import logging
    import sentinel.invariant_gate as gate_mod
    import sentinel.policies.wasm_gatekeeper as wg

    def boom():
        raise RuntimeError("wasm module corrupt")

    monkeypatch.delenv("FORCE_HTTP_OPA", raising=False)
    monkeypatch.setattr(wg, "get_reserve_wasm_gatekeeper", boom)
    monkeypatch.setenv("OPA_INVARIANT_URL", "http://127.0.0.1:9/unreachable")
    with caplog.at_level(logging.WARNING, logger="sentinel.invariant_gate"):
        allow, verdict, _ = gate_mod.query_opa_invariant({"domain": "x", "resource_type": "y"})
    assert allow is False
    assert any("Wasm evaluator failed" in r.getMessage() and "RuntimeError" in r.getMessage()
               for r in caplog.records)


def test_verify_live_tpm_quote_fails_closed_when_device_missing(tmp_path):
    from sentinel.invariant_gate import verify_live_tpm_quote

    ok, detail = verify_live_tpm_quote(pcr_index=15, tpm_device=tmp_path / "missing_tpmrm0")
    assert ok is False
    assert "not present" in detail


def test_verify_live_tpm_quote_fails_closed_on_checkquote_rejection_and_flushes(monkeypatch, tmp_path):
    import shutil
    import subprocess
    import sentinel.invariant_gate as gate_mod

    fake_tpm = tmp_path / "tpmrm0"
    fake_tpm.write_bytes(b"")
    monkeypatch.setattr(shutil, "which", lambda binary, path=None: f"/usr/bin/{binary}")

    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv[0])
        if argv[0] == "tpm2_checkquote":
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="ERROR: signature mismatch")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(gate_mod.subprocess, "run", fake_run)
    ok, detail = gate_mod.verify_live_tpm_quote(pcr_index=15, tpm_device=fake_tpm)
    assert ok is False
    assert "checkquote failed" in detail
    assert "tpm2_flushcontext" in calls

