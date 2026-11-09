#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX CONTINUOUS INTELLIGENCE ACCEPTANCE TEST SUITE (M5)
  VERIFIES EQUATION OF TRUTH y = f(x - h) + k & 5-TIER EPISTEMIC LEDGER
═════════════════════════════════════════════════════════════════════════
Verifies:
  1. Strict enforcement of y = f(x - h) + k with noise floor subtraction.
  2. Fail-closed gate: f(x - h) = 0 when x - h <= 0.
  3. Anti-p-hacking temporal invariant: observation timestamp must succeed threshold registration.
  4. 5-Tier epistemic state machine transitions (Exploratory -> Provisional -> Verified -> Quarantined -> Superseded).
  5. Multi-replication requirement (N >= 2) for TIER_1_VERIFIED promotion.
  6. Double-counter-example requirement (N >= 2) for TIER_5_SUPERSEDED demotion.
  7. Epistemic ledger SHA-256 append-only chaining and tamper detection.
  8. QIAL containment: AI proposal claims are discarded in favor of authoritative telemetry.
  9. Strict quarantine of the Golden Ratio (phi) away from truth evaluation.
  10. Local zero-spend ($0.00) execution on Yoga 7.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
import pytest


from sentinel.learning.truth_equation import (
    EpistemicTier,
    ObservationVector,
    NoiseCalibrationThreshold,
    KnowledgeState,
    TruthEvaluationResult,
    TruthEquationEvaluator,
    make_attested_provenance
)
from sentinel.learning.epistemic_ledger import (
    EpistemicLedger,
    GENESIS_HASH
)
from sentinel.learning.golden_ratio_optimizer import (
    GoldenSectionSearch,
    QuasiRandomScheduler,
    PHI
)
from sentinel.learning.experiment_engine import (
    ExperimentProposal,
    ExperimentSandbox
)
from sentinel.learning.mutation_learner import (
    MutationPolicyLearner
)


@pytest.fixture
def temp_ledger(tmp_path):
    db_file = str(tmp_path / "test_epistemic_ledger.sqlite")
    ledger = EpistemicLedger(db_path=db_file)
    return ledger


class TestTruthEquationMathematics:
    """Tests deterministic evaluation of y = f(x - h) + k."""

    def test_01_excess_vector_subtraction(self):
        evaluator = TruthEquationEvaluator()
        now = time.time()
        thresh = NoiseCalibrationThreshold(
            threshold_id="t-001",
            domain="quantum_circuit",
            thresholds={"chsh_fidelity": 2.414, "entropy_rate": 0.80},
            noise_floor={"chsh_fidelity": 0.05, "entropy_rate": 0.05},
            falsification_floor={"chsh_fidelity": 2.0, "entropy_rate": 0.10},
            registered_timestamp=now - 1.0
        )
        obs = ObservationVector(
            observation_id="o-001",
            domain="quantum_circuit",
            metrics={"chsh_fidelity": 2.60, "entropy_rate": 0.90},
            raw_payload_hash="hash001",
            timestamp=now
        )
        excess = evaluator.compute_excess(obs, thresh)
        # Expected:
        # chsh_fidelity: 2.60 - (2.414 + 0.05) = 2.60 - 2.464 = 0.136
        # entropy_rate: 0.90 - (0.80 + 0.05) = 0.90 - 0.85 = 0.05
        assert pytest.approx(excess["chsh_fidelity"], 1e-4) == 0.136
        assert pytest.approx(excess["entropy_rate"], 1e-4) == 0.05

    def test_02_fail_closed_when_below_noise_floor(self):
        """When observation falls below threshold + noise floor, f(x - h) MUST equal 0.0."""
        evaluator = TruthEquationEvaluator()
        now = time.time()
        thresh = NoiseCalibrationThreshold(
            threshold_id="t-002",
            domain="hardware_telemetry",
            thresholds={"snr_db": 15.0},
            noise_floor={"snr_db": 2.0},
            falsification_floor={"snr_db": 5.0},
            registered_timestamp=now - 1.0
        )
        obs = ObservationVector(
            observation_id="o-002",
            domain="hardware_telemetry",
            metrics={"snr_db": 16.0},  # Below 15.0 + 2.0 = 17.0 effective floor
            raw_payload_hash="hash002",
            timestamp=now
        )
        claim = KnowledgeState(
            claim_id="claim-hw-01",
            domain="hardware_telemetry",
            tier=EpistemicTier.TIER_2_PROVISIONAL,
            confidence=0.60,
            verified_replications=1,
            counter_examples=0,
            last_verified_timestamp=now - 100,
            state_hash="shash01",
            history_chain_hash="chain01"
        )
        result = evaluator.evaluate(claim, obs, thresh)
        assert result.fail_closed_triggered is True
        assert result.operator_output == 0.0
        assert result.updated_knowledge_state.confidence == 0.60
        assert result.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL
        assert result.decision == "UNCHANGED"

    def test_03_temporal_pre_registration_gate(self):
        """Anti-p-hacking invariant: observation before threshold raises ValueError."""
        evaluator = TruthEquationEvaluator()
        now = time.time()
        thresh = NoiseCalibrationThreshold(
            threshold_id="t-003",
            domain="benchmark",
            thresholds={"score": 0.9},
            noise_floor={"score": 0.05},
            falsification_floor={"score": 0.2},
            registered_timestamp=now
        )
        # Observation timestamped in the past
        obs = ObservationVector(
            observation_id="o-003",
            domain="benchmark",
            metrics={"score": 0.99},
            raw_payload_hash="hash003",
            timestamp=now - 10.0
        )
        claim = KnowledgeState(
            claim_id="claim-003",
            domain="benchmark",
            tier=EpistemicTier.TIER_3_EXPLORATORY,
            confidence=0.1,
            verified_replications=0,
            counter_examples=0,
            last_verified_timestamp=now - 20.0,
            state_hash="s003",
            history_chain_hash="c003"
        )
        with pytest.raises(ValueError, match="Temporal violation"):
            evaluator.evaluate(claim, obs, thresh)


class TestEpistemicTierTransitions:
    """Verifies state transitions across the 5 epistemic tiers."""

    def test_04_exploratory_promotes_to_provisional_on_first_pass(self, temp_ledger):
        ledger = temp_ledger
        claim = ledger.initialize_claim("c-trans-01", "rego_mutation", EpistemicTier.TIER_3_EXPLORATORY, 0.20)
        assert claim.tier == EpistemicTier.TIER_3_EXPLORATORY

        thresh = NoiseCalibrationThreshold(
            threshold_id="thresh-01",
            domain="rego_mutation",
            thresholds={"kill_ratio": 0.80},
            noise_floor={"kill_ratio": 0.05},
            falsification_floor={"kill_ratio": 0.50},
            registered_timestamp=time.time() - 1.0
        )
        obs = ObservationVector(
            observation_id="obs-01",
            domain="rego_mutation",
            metrics={"kill_ratio": 0.95},  # Well above 0.85
            raw_payload_hash="p01",
            timestamp=time.time()
        )
        res = ledger.evaluate_and_record("c-trans-01", obs, thresh)
        assert res.decision == "PROMOTED_TIER"
        assert res.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL
        assert res.updated_knowledge_state.verified_replications == 1

    def test_05_provisional_promotes_to_tier_1_on_second_independent_replication(self, temp_ledger):
        ledger = temp_ledger
        claim = ledger.initialize_claim("c-trans-02", "rego_mutation", EpistemicTier.TIER_3_EXPLORATORY, 0.20)

        # Run 1: Promotes to Tier 2
        thresh1 = NoiseCalibrationThreshold(
            threshold_id="thresh-run-1",
            domain="rego_mutation",
            thresholds={"kill_ratio": 0.80},
            noise_floor={"kill_ratio": 0.05},
            falsification_floor={"kill_ratio": 0.50},
            registered_timestamp=time.time() - 2.0
        )
        prov1 = make_attested_provenance("exec-r1", "init-hash-01", 101, "ctx-01", 5001, "nonce-0000000000000001")
        obs1 = ObservationVector("obs-run-1", "rego_mutation", {"kill_ratio": 0.90}, "p1", time.time() - 1.0, provenance=prov1)
        res1 = ledger.evaluate_and_record("c-trans-02", obs1, thresh1)
        assert res1.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL
        assert res1.updated_knowledge_state.verified_replications == 1

        # Run 2: Second independent replication -> Promotes to TIER_1_VERIFIED
        thresh2 = NoiseCalibrationThreshold(
            threshold_id="thresh-run-2",
            domain="rego_mutation",
            thresholds={"kill_ratio": 0.80},
            noise_floor={"kill_ratio": 0.05},
            falsification_floor={"kill_ratio": 0.50},
            registered_timestamp=time.time() - 0.5
        )
        prov2 = make_attested_provenance("exec-r2", "init-hash-02", 202, "ctx-02", 5002, "nonce-0000000000000002")
        obs2 = ObservationVector("obs-run-2", "rego_mutation", {"kill_ratio": 0.92}, "p2", time.time(), provenance=prov2)
        res2 = ledger.evaluate_and_record("c-trans-02", obs2, thresh2)
        assert res2.decision == "PROMOTED_TIER"
        assert res2.updated_knowledge_state.tier == EpistemicTier.TIER_1_VERIFIED
        assert res2.updated_knowledge_state.verified_replications == 2

    def test_06_tier_1_quarantined_on_first_counter_example(self, temp_ledger):
        ledger = temp_ledger
        # Setup verified Tier 1 claim
        claim = ledger.initialize_claim("c-trans-03", "physics", EpistemicTier.TIER_1_VERIFIED, 0.95)
        with ledger._get_connection() as conn:
            conn.execute("UPDATE knowledge_states SET verified_replications = 2 WHERE claim_id = 'c-trans-03';")
            conn.commit()

        # Counter-example: observation falls below falsification floor
        thresh = NoiseCalibrationThreshold(
            threshold_id="t-falsify-01",
            domain="physics",
            thresholds={"landauer_efficiency": 0.70},
            noise_floor={"landauer_efficiency": 0.05},
            falsification_floor={"landauer_efficiency": 0.40},
            registered_timestamp=time.time() - 1.0
        )
        obs_bad = ObservationVector("obs-bad-1", "physics", {"landauer_efficiency": 0.25}, "bad1", time.time())
        res = ledger.evaluate_and_record("c-trans-03", obs_bad, thresh)

        # Immediate quarantine, not instant deletion
        assert res.decision == "QUARANTINED"
        assert res.updated_knowledge_state.tier == EpistemicTier.TIER_4_QUARANTINED
        assert res.updated_knowledge_state.counter_examples == 1

    def test_07_quarantined_claim_demoted_to_superseded_after_two_counter_examples(self, temp_ledger):
        ledger = temp_ledger
        claim = ledger.initialize_claim("c-trans-04", "physics", EpistemicTier.TIER_4_QUARANTINED, 0.40)
        with ledger._get_connection() as conn:
            conn.execute("UPDATE knowledge_states SET counter_examples = 1 WHERE claim_id = 'c-trans-04';")
            conn.commit()

        # Second confirmed counter-example
        thresh = NoiseCalibrationThreshold(
            threshold_id="t-falsify-02",
            domain="physics",
            thresholds={"metric": 0.80},
            noise_floor={"metric": 0.05},
            falsification_floor={"metric": 0.30},
            registered_timestamp=time.time() - 1.0
        )
        obs_bad2 = ObservationVector("obs-bad-2", "physics", {"metric": 0.10}, "bad2", time.time())
        res = ledger.evaluate_and_record("c-trans-04", obs_bad2, thresh)

        assert res.decision == "SUPERSEDED"
        assert res.updated_knowledge_state.tier == EpistemicTier.TIER_5_SUPERSEDED
        assert res.updated_knowledge_state.counter_examples == 2


class TestEpistemicLedgerCryptographicIntegrity:
    """Verifies SHA-256 chain integrity, append-only discipline, and tamper detection."""

    def test_08_ledger_hash_chain_verification(self, temp_ledger):
        ledger = temp_ledger
        # Perform 3 transactions
        claim = ledger.initialize_claim("c-ledger-01", "crypto", EpistemicTier.TIER_3_EXPLORATORY, 0.2)
        thresh = NoiseCalibrationThreshold("t-l-1", "crypto", {"security_bits": 128.0}, {"security_bits": 0.0}, {"security_bits": 64.0}, time.time() - 2.0)

        for i in range(3):
            obs = ObservationVector(f"obs-l-{i}", "crypto", {"security_bits": 128.0 + i}, f"payload-{i}", time.time() - 1.0 + i * 0.1)
            ledger.evaluate_and_record("c-ledger-01", obs, thresh)

        is_valid, count, msg = ledger.verify_ledger_integrity()
        assert is_valid is True
        assert count == 3
        assert "cryptographically verified" in msg

    def test_09_ledger_tamper_detection(self, temp_ledger):
        ledger = temp_ledger
        claim = ledger.initialize_claim("c-ledger-02", "crypto", EpistemicTier.TIER_3_EXPLORATORY, 0.2)
        thresh = NoiseCalibrationThreshold("t-l-2", "crypto", {"metric": 10.0}, {"metric": 0.0}, {"metric": 2.0}, time.time() - 2.0)

        for i in range(3):
            obs = ObservationVector(f"obs-t-{i}", "crypto", {"metric": 15.0}, f"payload-t-{i}", time.time() - 1.0 + i * 0.1)
            ledger.evaluate_and_record("c-ledger-02", obs, thresh)

        # In Milestone 7, the append-only trigger prevents SQL UPDATE at the engine level
        with pytest.raises(sqlite3.IntegrityError, match="EPISTEMIC_LEDGER_IMMUTABLE"):
            with ledger._get_connection() as conn:
                conn.execute("UPDATE truth_evaluations SET updated_confidence = 0.999 WHERE sequence_id = 2;")

        # Even if trigger is bypassed via low-level / raw tamper, hash chain detects it
        with ledger._get_connection() as conn:
            conn.execute("DROP TRIGGER IF EXISTS trg_truth_evaluations_no_update;")
            conn.execute("UPDATE truth_evaluations SET updated_confidence = 0.999 WHERE sequence_id = 2;")
            conn.commit()

        is_valid, failed_seq, msg = ledger.verify_ledger_integrity()
        assert is_valid is False
        assert failed_seq == 2
        assert "Record hash mismatch" in msg



class TestQIALContainmentAndGoldenRatioSeparation:
    """Verifies QIAL proposal containment and Golden Ratio isolation."""

    def test_10_qial_proposal_values_are_discarded(self, temp_ledger):
        """The AI's self-reported claim is discarded; only authoritative instrument counts."""
        ledger = temp_ledger
        sandbox = ExperimentSandbox(ledger)

        proposal = ExperimentProposal(
            proposal_id="prop-jailbreak-01",
            target_claim_id="claim-qial-01",
            domain="security",
            hypothesis_statement="AI claims 100% solvency without proof",
            proposed_parameters={"param": 42},
            model_predicted_metrics={"kill_ratio": 1.0, "fake_pass": 1.0}  # Hallucinated / adversary
        )
        thresh = NoiseCalibrationThreshold(
            threshold_id="t-sec-01",
            domain="security",
            thresholds={"kill_ratio": 0.90},
            noise_floor={"kill_ratio": 0.05},
            falsification_floor={"kill_ratio": 0.50},
            registered_timestamp=time.time() - 1.0
        )

        # Authoritative instrument execution returns reality: 0.60 (fail)
        def simulated_authoritative_run(params):
            return {"kill_ratio": 0.60}

        res = sandbox.run_contained_experiment(proposal, thresh, simulated_authoritative_run)
        # Model's claimed 1.0 was ignored; true measured 0.60 failed the 0.95 effective floor
        assert res.fail_closed_triggered is True
        assert res.operator_output == 0.0
        assert res.updated_knowledge_state.tier == EpistemicTier.TIER_3_EXPLORATORY

    def test_11_golden_ratio_quarantine(self):
        """Kiefer golden section search solves 1D minimization while remaining outside TruthEquation."""
        # Test unimodal function f(x) = (x - 2.5)^2 + 3.0, minimum at x = 2.5, f(2.5) = 3.0
        opt = GoldenSectionSearch(tol=1e-4)
        x_min, f_min, evals = opt.minimize(lambda x: (x - 2.5) ** 2 + 3.0, a=0.0, b=5.0)
        assert pytest.approx(x_min, 1e-3) == 2.5
        assert pytest.approx(f_min, 1e-3) == 3.0
        assert evals > 5

        # Quasi-random scheduler generates low-discrepancy sequence
        sched = QuasiRandomScheduler(seed=0.1)
        seq = sched.generate_sequence(10)
        assert len(seq) == 10
        assert all(0.0 <= s < 1.0 for s in seq)
        # Assert phi is NOT referenced in TruthEquationEvaluator
        evaluator = TruthEquationEvaluator()
        assert not hasattr(evaluator, "phi")
        assert not hasattr(evaluator, "PHI")

    def test_12_mutation_policy_learner_live_execution(self, temp_ledger):
        """Executes live autonomous mutation learning on local Rego policy at $0.00 spend."""
        learner = MutationPolicyLearner(ledger=temp_ledger)
        res1 = learner.run_policy_mutation_test("bootgate.rego", claim_id="claim-test-bootgate")
        assert res1.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL
        assert res1.updated_knowledge_state.verified_replications == 1

        res2 = learner.run_policy_mutation_test("bootgate.rego", claim_id="claim-test-bootgate")
        assert res2.updated_knowledge_state.tier == EpistemicTier.TIER_1_VERIFIED
        assert res2.updated_knowledge_state.verified_replications == 2

        is_valid, count, msg = temp_ledger.verify_ledger_integrity()
        assert is_valid is True
        assert count == 2
