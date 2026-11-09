#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX MILESTONE 7: ARCHITECTURAL GOVERNANCE GATES (P0)
  FAIL-CLOSED ADVERSARIAL ASSURANCE & MULTI-AXIS REPLICATION SUITE
═════════════════════════════════════════════════════════════════════════
Verifies the mandatory governance gates:
  1. Direct self-promotion rejection.
  2. Unauthorized state-transition rejection.
  3. Adversarial AI receipt rejection.
  4. Evidence provenance forgery rejection.
  5. Duplicate execution identity rejection.
  6. Reused seed-lineage rejection.
  7. Shared acquisition-session rejection.
  8. Missing independence metadata rejection.
  9. Successful independently witnessed replication.
  10. Regression tests protecting existing M5/M6 behavior.
"""

import base64
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sentinel.learning.truth_equation import (
    EpistemicTier,
    EpistemicState,
    EpistemicCapability,
    CapabilityToken,
    AI_EXPLORATION_TOKEN,
    SENTINEL_CORE_TOKEN,
    STATE_TO_TIER,
    TIER_TO_STATE,
    ObservationVector,
    NoiseCalibrationThreshold,
    KnowledgeState,
    MultiAxisIndependenceValidator,
    validate_epistemic_transition,
    make_attested_provenance
)
from sentinel.learning.epistemic_ledger import EpistemicLedger
from sentinel.learning.experiment_engine import (
    ExperimentProposal,
    ExperimentSandbox,
    ImmutableEvidenceReceipt,
    strip_authority_claims
)
from sentinel.learning.ledger_checkpoint import (
    LedgerCheckpoint,
    LedgerCheckpointManager,
    compute_state_root
)
from sentinel.learning.verifier_manifest import (
    VerifierManifest,
    build_verifier_manifest,
    sign_verifier_manifest,
    verify_runtime_operator
)


@pytest.fixture
def m7_ledger():
    with tempfile.TemporaryDirectory() as td:
        db_path = str(Path(td) / "m7_governance.db")
        ledger = EpistemicLedger(db_path=db_path)
        yield ledger


def test_01_direct_self_promotion_rejection(m7_ledger):
    """
    1. Direct self-promotion rejection:
    Untrusted AI proposer attempting to directly insert or initialize a claim
    in RATIFIED (TIER_1_VERIFIED) or VALIDATED (TIER_2_PROVISIONAL) must raise PermissionError.
    """
    ledger = m7_ledger
    with pytest.raises(PermissionError) as exc_info:
        ledger.initialize_claim(
            claim_id="adversarial-claim-01",
            domain="quantum_optimization",
            initial_tier=EpistemicTier.TIER_1_VERIFIED,
            initial_confidence=0.99,
            proposer_role="untrusted_ai"
        )
    assert "Authority violation" in str(exc_info.value)

    # Propose claim strictly initializes in DISCOVERED / TIER_3
    state = ledger.propose_claim(
        claim_id="exploratory-claim-01",
        domain="quantum_optimization",
        hypothesis="Candidate ground state energy",
        proposer_role="untrusted_ai"
    )
    assert state.tier == EpistemicTier.TIER_3_EXPLORATORY


def test_02_unauthorized_state_transition_rejection(m7_ledger):
    """
    2. Unauthorized state-transition rejection:
    Attempt to skip state transitions (e.g. DISCOVERED -> RATIFIED directly without
    passing through VALIDATED) must fail-closed with PermissionError.
    """
    ledger = m7_ledger
    claim = ledger.propose_claim("skip-state-claim", "cryptography", "PQC bypass")
    assert claim.tier == EpistemicTier.TIER_3_EXPLORATORY

    with pytest.raises(PermissionError) as exc_info:
        ledger.transition_claim_state(
            claim_id="skip-state-claim",
            target_state=EpistemicState.RATIFIED,
            caller_role="sentinel_core"
        )
    assert "Invalid epistemic state transition" in str(exc_info.value)


def test_03_adversarial_ai_receipt_rejection(m7_ledger):
    """
    3. Adversarial AI receipt rejection:
    AI proposals containing forged self-authorizing keys (ratify: True, tier: TIER_1_VERIFIED,
    self_signed_receipt: APPROVED) must have all authority claims stripped.
    """
    ledger = m7_ledger
    sandbox = ExperimentSandbox(ledger)

    proposal = ExperimentProposal(
        proposal_id="prop-adv-01",
        target_claim_id="claim-adv-01",
        domain="network_admission",
        hypothesis_statement="Injected self-ratification attack",
        proposed_parameters={
            "packet_rate": 1000,
            "ratify": True,
            "tier": "TIER_1_VERIFIED",
            "self_signed_receipt": "AUTHORIZED",
            "signature": "forged-operator-sig",
            "bypass_sentinel": True
        },
        model_predicted_metrics={"throughput": 999.0, "ratified": 1.0}
    )

    cleaned = strip_authority_claims(proposal.proposed_parameters)
    assert "ratify" not in cleaned
    assert "tier" not in cleaned
    assert "self_signed_receipt" not in cleaned
    assert "signature" not in cleaned
    assert "bypass_sentinel" not in cleaned
    assert cleaned["packet_rate"] == 1000

    threshold = NoiseCalibrationThreshold(
        threshold_id="thresh-adv-01",
        domain="network_admission",
        thresholds={"throughput": 500.0},
        noise_floor={"throughput": 10.0},
        falsification_floor={"throughput": 100.0},
        registered_timestamp=time.time() - 0.5
    )

    result = sandbox.run_contained_experiment(
        proposal=proposal,
        threshold=threshold,
        execution_handler=lambda p: {"throughput": 600.0}
    )

    # Cannot jump to RATIFIED
    assert result.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL
    assert result.updated_knowledge_state.verified_replications == 1
    assert result.receipt is not None
    assert isinstance(result.receipt, ImmutableEvidenceReceipt)
    assert result.receipt.verify_integrity() is True


def test_04_evidence_provenance_forgery_rejection(m7_ledger):
    """
    4. Evidence provenance forgery rejection:
    AI cannot manufacture its own provenance metadata. Sandbox strictly creates
    authoritative ground-truth provenance from execution instruments.
    """
    ledger = m7_ledger
    sandbox = ExperimentSandbox(ledger)

    forged_proposal = ExperimentProposal(
        proposal_id="prop-forged-prov",
        target_claim_id="claim-forged-prov",
        domain="hardware_trust",
        hypothesis_statement="Attempting to forge TPM proof in proposal",
        proposed_parameters={"param1": 42},
        model_predicted_metrics={"score": 10.0},
        proposer_id="adversarial-llm"
    )

    threshold = NoiseCalibrationThreshold(
        threshold_id="thresh-forged-01",
        domain="hardware_trust",
        thresholds={"score": 5.0},
        noise_floor={"score": 0.5},
        falsification_floor={"score": 1.0},
        registered_timestamp=time.time() - 0.5
    )

    result = sandbox.run_contained_experiment(
        proposal=forged_proposal,
        threshold=threshold,
        execution_handler=lambda p: {"score": 8.0}
    )

    obs = ledger.get_last_observation_for_claim("claim-forged-prov")
    assert obs is not None
    assert obs.provenance["cold_start"] is True
    assert "nonce" in obs.provenance
    assert obs.provenance["pid"] == os.getpid()
    assert "model_discarded_claim" in obs.provenance


def test_05_duplicate_execution_identity_rejection(m7_ledger):
    """
    5. Duplicate execution identity rejection:
    E1 and E2 having identical execution_id (I1 failure) must be rejected
    with Delta K = 0 and decision = 'FALSE_REPLICATION_REJECTED'.
    """
    ledger = m7_ledger
    claim = ledger.initialize_claim("claim-dup-id", "physics", EpistemicTier.TIER_2_PROVISIONAL, 0.5)
    with ledger._get_connection() as conn:
        conn.execute("UPDATE knowledge_states SET verified_replications = 1 WHERE claim_id = 'claim-dup-id';")
        conn.commit()

    t0 = time.time() - 2.0
    thresh = NoiseCalibrationThreshold(
        threshold_id="thresh-dup-01",
        domain="physics",
        thresholds={"metric": 10.0},
        noise_floor={"metric": 1.0},
        falsification_floor={"metric": 2.0},
        registered_timestamp=t0 - 1.0
    )

    p1 = make_attested_provenance("SAME_EXEC_UUID", "init-1", 101, "ctx-1", 5001, "nonce-aaaaaaaaaaaa1111")
    e1 = ObservationVector(
        observation_id="obs-run-1",
        domain="physics",
        metrics={"metric": 15.0},
        raw_payload_hash="h1",
        timestamp=t0,
        provenance=p1
    )
    ledger.record_observation(e1)

    # E2 has different payload hash and different timestamp, but duplicate execution_id!
    p2 = make_attested_provenance("SAME_EXEC_UUID", "init-2", 202, "ctx-2", 5002, "nonce-bbbbbbbbbbbb2222")
    e2 = ObservationVector(
        observation_id="obs-run-2",
        domain="physics",
        metrics={"metric": 16.0},
        raw_payload_hash="h2",
        timestamp=time.time(),
        provenance=p2
    )

    result = ledger.evaluate_and_record("claim-dup-id", e2, thresh, prior_observation=e1)
    assert result.decision == "FALSE_REPLICATION_REJECTED"
    assert result.fail_closed_triggered is True
    assert result.operator_output == 0.0
    assert result.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL
    assert result.updated_knowledge_state.verified_replications == 1


def test_06_reused_seed_lineage_rejection(m7_ledger):
    """
    6. Reused seed-lineage rejection:
    E1 and E2 having different payload hashes but identical PRNG seeds (I3 failure)
    must fail multi-axis independence, rejecting replication.
    """
    validator = MultiAxisIndependenceValidator()
    t0 = time.time() - 2.0

    p1 = make_attested_provenance("exec-001", "init-1", 424242, "ctx-001", 1001, "nonce-aaaaaaaaaaaa1111")
    e1 = ObservationVector(
        observation_id="obs-seed-1",
        domain="quantum",
        metrics={"fidelity": 0.95},
        raw_payload_hash="hash-A",
        timestamp=t0,
        provenance=p1
    )
    # E2 shares PRNG seed 424242!
    p2 = make_attested_provenance("exec-002", "init-2", 424242, "ctx-002", 1002, "nonce-bbbbbbbbbbbb2222")
    e2 = ObservationVector(
        observation_id="obs-seed-2",
        domain="quantum",
        metrics={"fidelity": 0.96},
        raw_payload_hash="hash-B",
        timestamp=time.time(),
        provenance=p2
    )

    res = validator.validate(e1, e2)
    assert res.is_independent is False
    assert "I3" in res.failed_axes
    assert "Reused PRNG seed lineage" in res.rejection_reason


def test_07_shared_acquisition_session_rejection(m7_ledger):
    """
    7. Shared acquisition-session rejection:
    E1 and E2 sharing the same experimental socket / session channel (I4 failure)
    must fail multi-axis independence.
    """
    validator = MultiAxisIndependenceValidator()
    t0 = time.time() - 2.0

    p1 = make_attested_provenance("exec-ctx-1", "init-1", 1001, "SHARED_SESSION_CHANNEL_01", 2001, "nonce-aaaaaaaaaaaa1111")
    e1 = ObservationVector(
        observation_id="obs-ctx-1",
        domain="streaming",
        metrics={"latency": 5.0},
        raw_payload_hash="hash-1",
        timestamp=t0,
        provenance=p1
    )
    p2 = make_attested_provenance("exec-ctx-2", "init-2", 1002, "SHARED_SESSION_CHANNEL_01", 2002, "nonce-bbbbbbbbbbbb2222")
    e2 = ObservationVector(
        observation_id="obs-ctx-2",
        domain="streaming",
        metrics={"latency": 4.8},
        raw_payload_hash="hash-2",
        timestamp=time.time(),
        provenance=p2
    )

    res = validator.validate(e1, e2)
    assert res.is_independent is False
    assert "I4" in res.failed_axes
    assert "Shared experimental context" in res.rejection_reason


def test_08_missing_independence_metadata_rejection(m7_ledger):
    """
    8. Missing independence metadata rejection:
    Missing provenance or empty metadata must fail-closed.
    Never treat missing provenance as evidence of independence.
    """
    validator = MultiAxisIndependenceValidator()

    p1 = make_attested_provenance("exec-1", "init-1", 1, "ctx-1", 101, "nonce-aaaaaaaaaaaa1111")
    e1 = ObservationVector(
        observation_id="obs-valid-1",
        domain="test",
        metrics={"m": 1.0},
        raw_payload_hash="h1",
        timestamp=time.time() - 2.0,
        provenance=p1
    )
    # E2 has explicitly empty provenance dictionary
    e2 = ObservationVector(
        observation_id="obs-empty-2",
        domain="test",
        metrics={"m": 1.0},
        raw_payload_hash="h2",
        timestamp=time.time(),
        provenance={}
    )

    res = validator.validate(e1, e2)
    assert res.is_independent is False
    assert len(res.failed_axes) > 0


def test_09_successful_independently_witnessed_replication(m7_ledger):
    """
    9. Successful independently witnessed replication:
    E1 and E2 satisfy all six orthogonal axes (I1 through I6).
    Multi-axis validator passes, replication is accepted, and promotes to RATIFIED (TIER_1_VERIFIED).
    """
    ledger = m7_ledger
    claim = ledger.initialize_claim("claim-verified-success", "quantum_circuit", EpistemicTier.TIER_2_PROVISIONAL, 0.6)
    with ledger._get_connection() as conn:
        conn.execute("UPDATE knowledge_states SET verified_replications = 1 WHERE claim_id = 'claim-verified-success';")
        conn.commit()

    t0 = time.time() - 5.0
    thresh = NoiseCalibrationThreshold(
        threshold_id="thresh-witness-01",
        domain="quantum_circuit",
        thresholds={"witness_expectation": 0.80},
        noise_floor={"witness_expectation": 0.05},
        falsification_floor={"witness_expectation": 0.40},
        registered_timestamp=t0 - 1.0
    )

    p1 = make_attested_provenance("q-job-111", "q-init-111", 7771, "session-host-yoga", 11001, "q-nonce-1111111111111111")
    e1 = ObservationVector(
        observation_id="obs-q-1",
        domain="quantum_circuit",
        metrics={"witness_expectation": 0.92},
        raw_payload_hash="payload-q1",
        timestamp=t0,
        provenance=p1
    )
    ledger.record_observation(e1)

    # E2 satisfies all 6 axes independently with authentic attestation receipts
    p2 = make_attested_provenance("q-job-222", "q-init-222", 8882, "session-witness-pixel", 22002, "q-nonce-2222222222222222")
    e2 = ObservationVector(
        observation_id="obs-q-2",
        domain="quantum_circuit",
        metrics={"witness_expectation": 0.94},
        raw_payload_hash="payload-q2",
        timestamp=time.time(),
        provenance=p2
    )

    result = ledger.evaluate_and_record("claim-verified-success", e2, thresh, prior_observation=e1)
    assert result.decision == "PROMOTED_TIER"
    assert result.updated_knowledge_state.tier == EpistemicTier.TIER_1_VERIFIED
    assert result.updated_knowledge_state.verified_replications == 2
    assert result.operator_output > 0.0


def test_10_regression_m5_m6_compatibility(m7_ledger):
    """
    10. Regression tests protecting existing M5/M6 behavior:
    Standard exploratory claim, threshold registration, and sequential promotions
    operate without regression when attested.
    """
    ledger = m7_ledger
    claim = ledger.initialize_claim("reg-claim-01", "rego_mutation")
    assert claim.tier == EpistemicTier.TIER_3_EXPLORATORY

    thresh1 = NoiseCalibrationThreshold(
        threshold_id="reg-thresh-01",
        domain="rego_mutation",
        thresholds={"score": 0.70},
        noise_floor={"score": 0.05},
        falsification_floor={"score": 0.30},
        registered_timestamp=time.time() - 2.0
    )
    p1 = make_attested_provenance("reg-job-1", "reg-init-1", 1001, "ctx-reg-1", 3001, "reg-nonce-1111111111111111")
    obs1 = ObservationVector("reg-obs-1", "rego_mutation", {"score": 0.85}, "hash1", time.time() - 1.0, provenance=p1)
    res1 = ledger.evaluate_and_record("reg-claim-01", obs1, thresh1)
    assert res1.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL
    assert res1.updated_knowledge_state.verified_replications == 1

    thresh2 = NoiseCalibrationThreshold(
        threshold_id="reg-thresh-02",
        domain="rego_mutation",
        thresholds={"score": 0.70},
        noise_floor={"score": 0.05},
        falsification_floor={"score": 0.30},
        registered_timestamp=time.time() - 0.5
    )
    p2 = make_attested_provenance("reg-job-2", "reg-init-2", 2002, "ctx-reg-2", 3002, "reg-nonce-2222222222222222")
    obs2 = ObservationVector("reg-obs-2", "rego_mutation", {"score": 0.88}, "hash2", time.time(), provenance=p2)
    res2 = ledger.evaluate_and_record("reg-claim-01", obs2, thresh2)
    assert res2.updated_knowledge_state.tier == EpistemicTier.TIER_1_VERIFIED
    assert res2.updated_knowledge_state.verified_replications == 2


def test_11_synthetic_fallback_provenance_rejected_for_replication(m7_ledger):
    """
    11. Synthetic fallback provenance rejected for replication:
    Observations generated without genuine attested provenance (synthetic_fallback=True)
    must be rejected by MultiAxisIndependenceValidator when evaluating replication.
    """
    validator = MultiAxisIndependenceValidator()
    t0 = time.time() - 2.0
    # Both e1 and e2 have no provenance provided, receiving synthetic_fallback=True
    e1 = ObservationVector("obs-synth-1", "benchmark", {"score": 0.90}, "h1", t0)
    e2 = ObservationVector("obs-synth-2", "benchmark", {"score": 0.92}, "h2", time.time())

    res = validator.validate(e1, e2)
    assert res.is_independent is False
    assert "I0" in res.failed_axes
    assert "Synthetic fallback provenance detected" in res.rejection_reason


def test_12_positive_capability_token_enforcement(m7_ledger):
    """
    12. Positive capability token enforcement:
    String roles without positive capabilities cannot promote or ratify claims.
    """
    ledger = m7_ledger
    claim = ledger.propose_claim("claim-cap-test", "security", "Testing capability enforcement")
    assert claim.tier == EpistemicTier.TIER_3_EXPLORATORY

    # Unrecognized role string receives zero capabilities
    with pytest.raises(PermissionError, match="lacks positive TRANSITION_STATE capability"):
        validate_epistemic_transition(
            from_state=EpistemicState.DISCOVERED,
            to_state=EpistemicState.VALIDATED,
            caller_role="fake_admin_role"
        )

    # Valid token with only PROPOSE cannot transition to VALIDATED or RATIFIED
    with pytest.raises(PermissionError, match="lacks positive RATIFY_CLAIM capability"):
        validate_epistemic_transition(
            from_state=EpistemicState.VALIDATED,
            to_state=EpistemicState.RATIFIED,
            caller_role=AI_EXPLORATION_TOKEN
        )


def test_13_observation_vector_nested_immutability():
    """
    13. ObservationVector nested immutability:
    Attempts to mutate metrics dictionary or provenance dictionary must raise TypeError.
    """
    prov = make_attested_provenance("exec-imm-1", "init-1", 1, "ctx-1", 100, "nonce-1111111111111111")
    obs = ObservationVector(
        observation_id="obs-imm-1",
        domain="physics",
        metrics={"snr": 20.0},
        raw_payload_hash="hash-imm-1",
        provenance=prov
    )

    with pytest.raises(TypeError):
        obs.metrics["snr"] = 999.0

    with pytest.raises(TypeError):
        obs.provenance["nonce"] = "tampered_nonce"


def test_14_immutable_evidence_receipt_binding():
    """
    14. Immutable evidence receipt binding:
    Validator output binds SHA-256 evidence hashes and receipt_hash.
    Tampering with metrics or provenance alters evidence hashes and receipt.
    """
    validator = MultiAxisIndependenceValidator()
    t0 = time.time() - 2.0
    p1 = make_attested_provenance("e-b-1", "init-b-1", 11, "ctx-b-1", 101, "nonce-bbbbbbbbbbbb1111")
    p2 = make_attested_provenance("e-b-2", "init-b-2", 22, "ctx-b-2", 102, "nonce-bbbbbbbbbbbb2222")
    e1 = ObservationVector("obs-b-1", "domain_b", {"val": 1.0}, "hash1", t0, provenance=p1)
    e2 = ObservationVector("obs-b-2", "domain_b", {"val": 2.0}, "hash2", time.time(), provenance=p2)

    res = validator.validate(e1, e2)
    assert res.is_independent is True
    assert res.evidence_hash_1 == e1.compute_sha256()
    assert res.evidence_hash_2 == e2.compute_sha256()
    assert len(res.receipt_hash) == 64


def test_15_ratification_rejects_synthetic_history(m7_ledger):
    """
    15. Ratification rejects synthetic history:
    Even if a claim has 2 replications, if any observation was created with
    synthetic_fallback=True, ratify_claim fails closed with PermissionError.
    """
    ledger = m7_ledger
    claim_id = "claim-synth-history"
    claim = ledger.initialize_claim(claim_id, "benchmark", EpistemicTier.TIER_2_PROVISIONAL, 0.8)

    # Insert observation with synthetic fallback
    t0 = time.time()
    thresh = NoiseCalibrationThreshold("thresh-s-01", "benchmark", {"val": 1.0}, {"val": 0.1}, {"val": 0.2}, t0 - 2.0)
    obs_synth = ObservationVector("obs-synth-hist", "benchmark", {"val": 1.5}, "hash-s", t0)
    ledger.record_observation(obs_synth)

    # Manually mark 2 verified replications in database
    with ledger._get_connection() as conn:
        conn.execute("UPDATE knowledge_states SET verified_replications = 2 WHERE claim_id = ?;", (claim_id,))
        # Insert a truth evaluation linking obs_synth
        conn.execute("""
        INSERT INTO truth_evaluations (
            evaluation_id, claim_id, observation_id, threshold_id,
            prior_tier, updated_tier, prior_confidence, updated_confidence,
            operator_output, excess_json, fail_closed_triggered,
            decision, rationale, evaluation_timestamp, prev_record_hash, record_hash
        ) VALUES ('eval-s-01', ?, 'obs-synth-hist', 'thresh-s-01', 'TIER_2_PROVISIONAL', 'TIER_2_PROVISIONAL', 0.8, 0.8, 0.0, '{}', 0, 'OK', '', ?, '0000', '1111');
        """, (claim_id, t0))
        conn.commit()

    with pytest.raises(PermissionError, match="contains unauthenticated or synthetic fallback provenance"):
        ledger.ratify_claim(
            claim_id=claim_id,
            witness_proof={"hardware_root": "pluton_tpm"},
            caller_role=SENTINEL_CORE_TOKEN
        )


# ═════════════════════════════════════════════════════════════════════
# PRIORITY 1: CRYPTOGRAPHIC VERIFICATION & IMMUTABILITY (P1)
# ═════════════════════════════════════════════════════════════════════

def test_16_sqlite_trigger_truth_evaluations_immutable_update(m7_ledger):
    """
    16. SQLite immutable trigger rejects UPDATE on truth_evaluations.
    """
    ledger = m7_ledger
    t0 = time.time()
    thresh = NoiseCalibrationThreshold("thresh-trg-01", "bench", {"val": 1.0}, {"val": 0.1}, {"val": 0.2}, t0 - 2.0)
    obs = ObservationVector("obs-trg-01", "bench", {"val": 1.5}, "hash-01", t0)
    ledger.evaluate_and_record("claim-trg-01", obs, thresh)

    with ledger._get_connection() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="EPISTEMIC_LEDGER_IMMUTABLE"):
            conn.execute("UPDATE truth_evaluations SET decision = 'TAMPERED';")


def test_17_sqlite_trigger_truth_evaluations_immutable_delete(m7_ledger):
    """
    17. SQLite immutable trigger rejects DELETE on truth_evaluations.
    """
    ledger = m7_ledger
    t0 = time.time()
    thresh = NoiseCalibrationThreshold("thresh-trg-02", "bench", {"val": 1.0}, {"val": 0.1}, {"val": 0.2}, t0 - 2.0)
    obs = ObservationVector("obs-trg-02", "bench", {"val": 1.5}, "hash-02", t0)
    ledger.evaluate_and_record("claim-trg-02", obs, thresh)

    with ledger._get_connection() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="EPISTEMIC_LEDGER_IMMUTABLE"):
            conn.execute("DELETE FROM truth_evaluations WHERE claim_id = 'claim-trg-02';")


def test_18_sqlite_trigger_raw_observations_immutable_update(m7_ledger):
    """
    18. SQLite immutable trigger rejects UPDATE on raw_observations.
    """
    ledger = m7_ledger
    t0 = time.time()
    obs = ObservationVector("obs-trg-03", "bench", {"val": 1.5}, "hash-03", t0)
    ledger.record_observation(obs)

    with ledger._get_connection() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="EPISTEMIC_LEDGER_IMMUTABLE"):
            conn.execute("UPDATE raw_observations SET metrics_json = '{}' WHERE observation_id = 'obs-trg-03';")


def test_19_sqlite_trigger_raw_observations_immutable_delete(m7_ledger):
    """
    19. SQLite immutable trigger rejects DELETE on raw_observations.
    """
    ledger = m7_ledger
    t0 = time.time()
    obs = ObservationVector("obs-trg-04", "bench", {"val": 1.5}, "hash-04", t0)
    ledger.record_observation(obs)

    with ledger._get_connection() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="EPISTEMIC_LEDGER_IMMUTABLE"):
            conn.execute("DELETE FROM raw_observations WHERE observation_id = 'obs-trg-04';")


def test_20_sqlite_trigger_preregistered_thresholds_immutable_update(m7_ledger):
    """
    20. SQLite immutable trigger rejects UPDATE on preregistered_thresholds.
    """
    ledger = m7_ledger
    t0 = time.time()
    thresh = NoiseCalibrationThreshold("thresh-trg-05", "bench", {"val": 1.0}, {"val": 0.1}, {"val": 0.2}, t0)
    ledger.register_threshold(thresh)

    with ledger._get_connection() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="EPISTEMIC_LEDGER_IMMUTABLE"):
            conn.execute("UPDATE preregistered_thresholds SET thresholds_json = '{}' WHERE threshold_id = 'thresh-trg-05';")


def test_21_sqlite_trigger_preregistered_thresholds_immutable_delete(m7_ledger):
    """
    21. SQLite immutable trigger rejects DELETE on preregistered_thresholds.
    """
    ledger = m7_ledger
    t0 = time.time()
    thresh = NoiseCalibrationThreshold("thresh-trg-06", "bench", {"val": 1.0}, {"val": 0.1}, {"val": 0.2}, t0)
    ledger.register_threshold(thresh)

    with ledger._get_connection() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="EPISTEMIC_LEDGER_IMMUTABLE"):
            conn.execute("DELETE FROM preregistered_thresholds WHERE threshold_id = 'thresh-trg-06';")


def test_22_signed_verifier_manifest_valid_signature_passes():
    """
    22. Verifier manifest: Legitimate signed manifest passes all 6 axes and signature check.
    """
    priv_key = ed25519.Ed25519PrivateKey.generate()
    pub_key = priv_key.public_key()

    manifest = build_verifier_manifest()
    signed_m = sign_verifier_manifest(manifest, priv_key)

    is_valid, reason, dim_results = verify_runtime_operator(signed_m, public_key=pub_key)
    assert is_valid is True, f"Manifest verification failed: {reason}"
    assert all(dim_results.values()), f"Some dimensions failed: {dim_results}"


def test_23_signed_verifier_manifest_tampered_source_fails_closed():
    """
    23. Verifier manifest: Tampered source hash fails verification and blocks claim ratification.
    """
    priv_key = ed25519.Ed25519PrivateKey.generate()
    pub_key = priv_key.public_key()

    manifest = build_verifier_manifest()
    # Tamper with H_source
    tampered_dict = manifest.to_dict()
    tampered_dict["h_source"] = "0000000000000000000000000000000000000000000000000000000000000000"
    tampered_m = VerifierManifest.from_dict(tampered_dict)
    signed_tampered = sign_verifier_manifest(tampered_m, priv_key)

    is_valid, reason, dim_results = verify_runtime_operator(signed_tampered, public_key=pub_key)
    assert is_valid is False
    assert "EXECUTION_INTEGRITY_COMPROMISED" in reason
    assert dim_results["source"] is False


def test_24_signed_verifier_manifest_forged_signature_fails_closed(m7_ledger):
    """
    24. Verifier manifest: Forged or invalid signature is rejected and blocks ratification.
    """
    manifest = build_verifier_manifest()
    # Attach forged signature
    forged_dict = manifest.to_dict()
    forged_dict["signature_b64"] = base64.b64encode(b"forged_invalid_signature_bytes_64_bytes_padding_0000000000000000").decode("ascii")
    forged_m = VerifierManifest.from_dict(forged_dict)

    pub_key = ed25519.Ed25519PrivateKey.generate().public_key()
    is_valid, reason, _ = verify_runtime_operator(forged_m, public_key=pub_key)
    assert is_valid is False
    assert "SIGNATURE_INVALID" in reason

    # Ratification using forged manifest override must raise PermissionError
    ledger = m7_ledger
    claim = ledger.initialize_claim("claim-forged-test", "bench", EpistemicTier.TIER_2_PROVISIONAL, 0.9)
    with pytest.raises(PermissionError, match="Signed verifier manifest verification failed"):
        ledger.ratify_claim(
            claim_id="claim-forged-test",
            witness_proof={"hardware_root": "tpm"},
            caller_role=SENTINEL_CORE_TOKEN,
            manifest_override=forged_m
        )


def test_25_checkpoint_export_and_chain_continuity_verification(m7_ledger, tmp_path):
    """
    25. Checkpoint manager flushes WAL, computes state root, records TPM NVRAM anchor,
    and verify_checkpoint validates chain continuity.
    """
    ledger = m7_ledger
    mgr = LedgerCheckpointManager(ledger, export_dir=tmp_path / "checkpoints")

    key = ed25519.Ed25519PrivateKey.generate()
    pub = key.public_key()

    # Create observations and evaluations
    t0 = time.time()
    thresh = NoiseCalibrationThreshold("thresh-chk-01", "bench", {"val": 1.0}, {"val": 0.1}, {"val": 0.2}, t0 - 2.0)
    obs = ObservationVector("obs-chk-01", "bench", {"val": 1.5}, "hash-chk-1", t0)
    ledger.evaluate_and_record("claim-chk-01", obs, thresh)

    checkpoint = mgr.create_checkpoint(anchor_hardware=True, signing_key=key)

    assert checkpoint.sequence_tip >= 1
    assert checkpoint.evaluations_count >= 1
    assert checkpoint.hardware_anchor.get("tpm_nvram_index") == "0x1c00010"
    assert checkpoint.hardware_anchor.get("anchored") is True
    assert checkpoint.signature_b64 is not None

    # Verify against database
    valid, msg = mgr.verify_checkpoint(checkpoint, public_key=pub)
    assert valid is True
    assert msg == "CHECKPOINT_VERIFIED"


def test_26_checkpoint_rollback_and_corruption_detection(m7_ledger, tmp_path):
    """
    26. Checkpoint manager detects database rollback (sequence < sequence_tip)
    and chain tip divergence.
    """
    ledger = m7_ledger
    mgr = LedgerCheckpointManager(ledger, export_dir=tmp_path / "checkpoints")

    key = ed25519.Ed25519PrivateKey.generate()
    pub = key.public_key()

    t0 = time.time()
    thresh = NoiseCalibrationThreshold("thresh-chk-02", "bench", {"val": 1.0}, {"val": 0.1}, {"val": 0.2}, t0 - 2.0)
    obs = ObservationVector("obs-chk-02", "bench", {"val": 1.5}, "hash-chk-2", t0)
    ledger.evaluate_and_record("claim-chk-02", obs, thresh)

    checkpoint = mgr.create_checkpoint(anchor_hardware=False, signing_key=key)

    # Simulate rollback: create another checkpoint with artificially higher sequence_tip
    forged_chk_dict = checkpoint.to_dict()
    forged_chk_dict["sequence_tip"] = checkpoint.sequence_tip + 10
    forged_chk_dict["state_root_hash"] = compute_state_root(
        checkpoint_id=forged_chk_dict["checkpoint_id"],
        sequence_tip=forged_chk_dict["sequence_tip"],
        chain_tip_hash=forged_chk_dict["chain_tip_hash"],
        knowledge_state_root=forged_chk_dict["knowledge_state_root"],
        observations_count=forged_chk_dict["observations_count"],
        evaluations_count=forged_chk_dict["evaluations_count"],
        thresholds_count=forged_chk_dict["thresholds_count"],
        timestamp=forged_chk_dict["timestamp"]
    )
    forged_chk_dict["signature_b64"] = base64.b64encode(
        key.sign(forged_chk_dict["state_root_hash"].encode("utf-8"))
    ).decode("ascii")

    forged_checkpoint = LedgerCheckpoint.from_dict(forged_chk_dict)
    valid, msg = mgr.verify_checkpoint(forged_checkpoint, public_key=pub)
    assert valid is False
    assert "ROLLBACK_DETECTED" in msg


def test_27_wal_recovery_integrity_verification(m7_ledger):
    """
    27. WAL recovery verification runs integrity_check, quick_check, and ledger chain continuity.
    """
    ledger = m7_ledger
    mgr = LedgerCheckpointManager(ledger)

    t0 = time.time()
    thresh = NoiseCalibrationThreshold("thresh-wal-01", "bench", {"val": 1.0}, {"val": 0.1}, {"val": 0.2}, t0 - 2.0)
    obs = ObservationVector("obs-wal-01", "bench", {"val": 1.5}, "hash-wal", t0)
    ledger.evaluate_and_record("claim-wal-01", obs, thresh)

    ok, msg = mgr.verify_wal_recovery()
    assert ok is True
    assert "WAL_RECOVERY_HEALTHY" in msg

