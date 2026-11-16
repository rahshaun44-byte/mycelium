"""Unit & property tests for QuantumFlex Unified Truth Log Gate (`src/truth_gate.py`)."""

from __future__ import annotations

from pathlib import Path
import pytest

from src.truth_gate import (
    EvidenceProvenance,
    GhostSinkPreserver,
    REQUIRED_OBSERVATION_FIELDS,
    ToolPermissionCategory,
    TruthDecision,
    TruthLogGate,
    authorize_mcp_tool_call,
    compute_truth_residual,
)


def _base_valid_observation(now: float = 1_794_750_000.0) -> dict:
    return {
        "event_id": "evt-001",
        "timestamp": now,
        "source_node": "qfx-yoga",
        "source_service": "quantum-flex-engine-mycelium",
        "event_type": "mlkem768_handshake_latency",
        "observed_value": 1.02,
        "expected_baseline": 1.00,
        "evidence_reference": "tpm2://nvram/0x1c00010#sha256:094ca8177ac1451d",
        "confidence": 0.99,
        "classification": "CRYPTO_ADMISSION",
        "provenance": EvidenceProvenance.DIRECT_MEASUREMENT.value,
    }


def test_truth_equation_residual_and_nonfinite_rejection() -> None:
    dev, y_val = compute_truth_residual(1.05, 1.00, correction_k=0.01)
    assert pytest.approx(dev, rel=1e-6) == 0.05
    assert pytest.approx(y_val, rel=1e-6) == 0.06

    with pytest.raises(ValueError, match="finite numeric"):
        compute_truth_residual(float("nan"), 1.0)
    with pytest.raises(ValueError, match="finite numeric"):
        compute_truth_residual(1.0, float("inf"))


def test_verified_observation_satisfies_13_field_schema(tmp_path: Path) -> None:
    sink = GhostSinkPreserver(ledger_path=tmp_path / "ledger.jsonl")
    gate = TruthLogGate(ghost_sink=sink)
    now = 1_794_750_000.0

    decision, record, ghost_entry = gate.evaluate(_base_valid_observation(now), now=now)

    assert decision is TruthDecision.VERIFIED
    assert int(decision) == 1
    assert record.decision == "VERIFIED"
    assert ghost_entry is None

    ok, msg = record.validate_schema()
    assert ok is True, msg
    payload = record.to_dict()
    for field in REQUIRED_OBSERVATION_FIELDS:
        assert field in payload


@pytest.mark.parametrize(
    "provenance",
    [
        EvidenceProvenance.AI_INFERENCE,
        EvidenceProvenance.HUMAN_ASSERTION,
        EvidenceProvenance.THIRD_PARTY_ADVISORY,
    ],
)
def test_non_authoritative_provenance_never_yields_verified(
    tmp_path: Path, provenance: EvidenceProvenance
) -> None:
    """AI inference, human assertions, and unconfirmed advisories can NEVER yield VERIFIED (+1)."""
    sink = GhostSinkPreserver(ledger_path=tmp_path / "ledger.jsonl")
    gate = TruthLogGate(ghost_sink=sink)
    now = 1_794_750_000.0

    obs = _base_valid_observation(now)
    obs["provenance"] = provenance.value

    decision, record, ghost_entry = gate.evaluate(obs, now=now)

    assert decision is TruthDecision.UNKNOWN
    assert int(decision) == 0
    assert record.decision == "UNKNOWN"
    assert "non_authoritative_provenance_cannot_verify" in record.reason
    assert ghost_entry is not None
    assert ghost_entry["decision"] == "UNKNOWN"


def test_missing_fields_and_expired_baselines_fail_closed_to_unknown(tmp_path: Path) -> None:
    sink = GhostSinkPreserver(ledger_path=tmp_path / "ledger.jsonl")
    gate = TruthLogGate(ghost_sink=sink)
    now = 1_794_750_000.0

    obs_missing = _base_valid_observation(now)
    del obs_missing["evidence_reference"]
    decision_m, record_m, ghost_m = gate.evaluate(obs_missing, now=now)
    assert decision_m is TruthDecision.UNKNOWN
    assert "missing_required_fields:evidence_reference" in record_m.reason
    assert ghost_m is not None

    obs_expired = _base_valid_observation(now)
    decision_e, record_e, ghost_e = gate.evaluate(obs_expired, now=now, baseline_expired=True)
    assert decision_e is TruthDecision.UNKNOWN
    assert record_e.reason == "expected_baseline_expired"
    assert ghost_e is not None

    obs_stale = _base_valid_observation(now - 300.0)
    decision_s, record_s, ghost_s = gate.evaluate(obs_stale, now=now)
    assert decision_s is TruthDecision.UNKNOWN
    assert "stale_observation" in record_s.reason
    assert ghost_s is not None


def test_invalid_signature_tamper_and_unregistered_node_yield_invalid(tmp_path: Path) -> None:
    sink = GhostSinkPreserver(ledger_path=tmp_path / "ledger.jsonl")
    gate = TruthLogGate(ghost_sink=sink)
    now = 1_794_750_000.0

    obs_bad_sig = _base_valid_observation(now)
    decision_sig, record_sig, ghost_sig = gate.evaluate(
        obs_bad_sig, now=now, signature_valid=False
    )
    assert decision_sig is TruthDecision.INVALID
    assert int(decision_sig) == -1
    assert record_sig.reason == "cryptographic_signature_invalid"
    assert ghost_sig is not None

    obs_unregistered = _base_valid_observation(now)
    obs_unregistered["source_node"] = "rogue-laptop"
    decision_node, record_node, ghost_node = gate.evaluate(obs_unregistered, now=now)
    assert decision_node is TruthDecision.INVALID
    assert "unregistered_source_node:rogue-laptop" in record_node.reason
    assert ghost_node is not None

    obs_dev = _base_valid_observation(now)
    obs_dev["observed_value"] = 5.00  # deviation = 4.0 > 0.25
    decision_dev, record_dev, _ = gate.evaluate(obs_dev, now=now)
    assert decision_dev is TruthDecision.INVALID
    assert "deviation_exceeds_threshold" in record_dev.reason

    # Verify the Ghost Sink hash chain across all preserved entries
    chain_ok, count, status = sink.verify_chain()
    assert chain_ok is True, status
    assert count == 3


def test_unreachable_opa_adapter_fails_closed_to_unknown(tmp_path: Path) -> None:
    sink = GhostSinkPreserver(ledger_path=tmp_path / "ledger.jsonl")

    def broken_opa(_payload: dict) -> dict:
        raise ConnectionError("OPA socket unreachable")

    gate = TruthLogGate(ghost_sink=sink, opa_evaluator=broken_opa)
    now = 1_794_750_000.0
    decision, record, ghost_entry = gate.evaluate(_base_valid_observation(now), now=now)

    assert decision is TruthDecision.UNKNOWN
    assert "opa_evaluator_unreachable:ConnectionError" in record.reason
    assert ghost_entry is not None


def test_mcp_tool_permission_boundaries() -> None:
    # Unknown tool defaults to READ_ONLY
    allowed, cat, reason = authorize_mcp_tool_call(
        "unmapped_custom_tool", truth_decision=TruthDecision.UNKNOWN
    )
    assert allowed is True
    assert cat is ToolPermissionCategory.READ_ONLY
    assert reason == "unknown_tool_defaulted_to_read_only"

    # EXECUTE_CHANGE blocked when truth state is UNKNOWN or quorum is missing
    allowed_u, cat_u, _ = authorize_mcp_tool_call(
        "production_state_transition",
        truth_decision=TruthDecision.UNKNOWN,
        quorum_verified=True,
    )
    assert allowed_u is False
    assert cat_u is ToolPermissionCategory.EXECUTE_CHANGE

    allowed_nq, _, reason_nq = authorize_mcp_tool_call(
        "production_state_transition",
        truth_decision=TruthDecision.VERIFIED,
        quorum_verified=False,
    )
    assert allowed_nq is False
    assert reason_nq == "requires_3_of_3_tripartite_quorum"

    # EXECUTE_CHANGE permitted only when both VERIFIED and 3-of-3 quorum holds
    allowed_ok, _, _ = authorize_mcp_tool_call(
        "production_state_transition",
        truth_decision=TruthDecision.VERIFIED,
        quorum_verified=True,
    )
    assert allowed_ok is True

    # EMERGENCY_RECOVERY requires explicit attestation
    allowed_er_no, _, _ = authorize_mcp_tool_call(
        "emergency_recovery_transition",
        truth_decision=TruthDecision.UNKNOWN,
        emergency_recovery_approved=False,
    )
    assert allowed_er_no is False

    allowed_er_yes, cat_er, _ = authorize_mcp_tool_call(
        "emergency_recovery_transition",
        truth_decision=TruthDecision.UNKNOWN,
        emergency_recovery_approved=True,
    )
    assert allowed_er_yes is True
    assert cat_er is ToolPermissionCategory.EMERGENCY_RECOVERY
