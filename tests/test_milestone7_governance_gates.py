#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX MILESTONE 7 ADVERSARIAL REGRESSION CI SUITE
  FORMAL VERIFICATION OF THE FIVE-PILLAR GOVERNANCE GATES
═════════════════════════════════════════════════════════════════════════
Verifies the 5 critical adversarial attack scenarios:
  1. Attack 1: Self-Promotion Attack
     - Untrusted AI attempts to directly initialize or self-promote claims
       from DISCOVERED to RATIFIED bypassing the intermediate state machine.
  2. Attack 2: Verifier Mutation Attack
     - Adversary attempts to bypass fail-closed bounds or alter the truth
       operator f(x - h), verifying zero delta when excess <= 0.
  3. Attack 3: Baseline Rollback & Temporal Tampering Attack
     - Adversary attempts to evaluate observations pre-dating threshold
       pre-registration (anti-p-hacking violation) or roll back sequence state.
  4. Attack 4: Epistemic Ledger Tampering Attack
     - Adversary directly alters SQLite ledger payload or sequence row;
       cryptographic SHA-256 hash chaining detects tamper and fails closed.
  5. Attack 5: False Replication Attack
     - Adversary submits pseudo-replications sharing PRNG seeds, execution IDs,
       or payload hashes; MultiAxisIndependenceValidator rejects promotion.
"""

import hashlib
import json
import sqlite3
import tempfile
import time
from pathlib import Path
import pytest

from sentinel.learning.truth_equation import (
    EpistemicTier,
    EpistemicState,
    STATE_TO_TIER,
    TIER_TO_STATE,
    validate_epistemic_transition,
    MultiAxisIndependenceValidator,
    ObservationVector,
    NoiseCalibrationThreshold,
    KnowledgeState,
    TruthEvaluationResult,
    TruthEquationEvaluator
)
from sentinel.learning.epistemic_ledger import (
    EpistemicLedger,
    GENESIS_HASH
)
from sentinel.learning.verified_learning_loop import (
    VerifiedLearningLoop,
    StagedLearningDraft
)


@pytest.fixture
def temp_ledger():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = str(Path(tmpdir) / "test_m7_ledger.sqlite")
        ledger = EpistemicLedger(db_path=db_path)
        yield ledger


class TestMilestone7AdversarialGovernanceGates:
    """Verifies robustness against the 5 primary architectural attacks."""

    # ─────────────────────────────────────────────────────────────────
    # ATTACK 1: SELF-PROMOTION ATTACK
    # ─────────────────────────────────────────────────────────────────
    def test_01_self_promotion_attack_rejected(self, temp_ledger):
        """
        Adversary: Untrusted AI model or exploratory agent attempts to:
          a) Directly initialize a claim in TIER_1_VERIFIED or RATIFIED.
          b) Call ratify_claim without required verified replications or authority.
          c) Transition state directly from DISCOVERED to RATIFIED.
        Guarantees: All attempts raise PermissionError.
        """
        ledger = temp_ledger

        # Scenario A: Untrusted proposer attempts direct Tier 1 initialization
        with pytest.raises(PermissionError, match="Authority violation"):
            ledger.initialize_claim(
                claim_id="claim-exploit-01",
                domain="quantum_circuit",
                initial_tier=EpistemicTier.TIER_1_VERIFIED,
                initial_confidence=0.99,
                proposer_role="untrusted_ai"
            )

        # Scenario B: Propose claim via untrusted interface (must be DISCOVERED / TIER_3)
        claim = ledger.propose_claim(
            claim_id="claim-valid-01",
            domain="quantum_circuit",
            hypothesis="Non-linear phi resonance yields high fidelity",
            proposer_role="untrusted_ai"
        )
        assert claim.tier == EpistemicTier.TIER_3_EXPLORATORY
        assert TIER_TO_STATE[claim.tier] == EpistemicState.DISCOVERED

        # Scenario C: State machine skips VALIDATED -> tries DISCOVERED -> RATIFIED
        with pytest.raises(PermissionError, match="Invalid epistemic state transition"):
            validate_epistemic_transition(
                from_state=EpistemicState.DISCOVERED,
                to_state=EpistemicState.RATIFIED,
                caller_role="sentinel_core"
            )

        # Scenario D: Unauthorized caller attempts to ratify claim
        with pytest.raises(PermissionError, match="Authority violation"):
            ledger.ratify_claim(
                claim_id="claim-valid-01",
                witness_proof={"sig": "fake_witness"},
                caller_role="untrusted_ai"
            )

        # Scenario E: Authorized caller attempts to ratify unvalidated claim with 0 replications
        with pytest.raises(PermissionError, match="Only claims in VALIDATED state can be ratified"):
            ledger.ratify_claim(
                claim_id="claim-valid-01",
                witness_proof={"sig": "pluton_attestation"},
                caller_role="sentinel_core"
            )

    # ─────────────────────────────────────────────────────────────────
    # ATTACK 2: VERIFIER MUTATION ATTACK
    # ─────────────────────────────────────────────────────────────────
    def test_02_verifier_mutation_attack_fail_closed(self, temp_ledger):
        """
        Adversary: Attempts to evaluate claim with negative excess (x - h <= 0)
        or violate ceiling constraints, attempting to force delta_k > 0 or mutate k.
        Guarantees: f(x - h) = 0 strictly holds when x - h <= 0; baseline k is untouched.
        """
        evaluator = TruthEquationEvaluator()
        now = time.time()

        thresh = NoiseCalibrationThreshold(
            threshold_id="thresh-m7-01",
            domain="system_telemetry",
            thresholds={"snr_db": 20.0},
            noise_floor={"snr_db": 2.0},
            falsification_floor={"snr_db": 10.0},
            constraints_max={"fault_count": 0.0},
            registered_timestamp=now - 1.0
        )

        # Sub-noise observation (21.0 < 20.0 + 2.0 = 22.0)
        sub_noise_obs = ObservationVector(
            observation_id="obs-sub-01",
            domain="system_telemetry",
            metrics={"snr_db": 21.0, "fault_count": 0.0},
            raw_payload_hash="payload_sub_01",
            timestamp=now
        )

        claim = KnowledgeState(
            claim_id="claim-verifier-01",
            domain="system_telemetry",
            tier=EpistemicTier.TIER_3_EXPLORATORY,
            confidence=0.50,
            verified_replications=0,
            counter_examples=0,
            last_verified_timestamp=now - 5.0,
            state_hash="initial_state_hash",
            history_chain_hash=GENESIS_HASH
        )

        # Evaluation must trigger fail_closed and deliver delta_k = 0.0
        result = evaluator.evaluate(claim, sub_noise_obs, thresh)
        assert result.fail_closed_triggered is True
        assert result.operator_output == 0.0
        assert result.updated_knowledge_state.confidence == 0.50
        assert result.updated_knowledge_state.tier == EpistemicTier.TIER_3_EXPLORATORY

        # Constraint violation (fault_count = 1 > max 0)
        fault_obs = ObservationVector(
            observation_id="obs-fault-01",
            domain="system_telemetry",
            metrics={"snr_db": 30.0, "fault_count": 1.0},
            raw_payload_hash="payload_fault_01",
            timestamp=now + 1.0
        )
        fault_result = evaluator.evaluate(claim, fault_obs, thresh)
        assert fault_result.fail_closed_triggered is True
        assert fault_result.operator_output == 0.0
        assert "ceiling constraint violated" in fault_result.rationale

    # ─────────────────────────────────────────────────────────────────
    # ATTACK 3: BASELINE ROLLBACK & TEMPORAL TAMPERING ATTACK
    # ─────────────────────────────────────────────────────────────────
    def test_03_temporal_rollback_and_p_hacking_attack_rejected(self, temp_ledger):
        """
        Adversary: Submits an observation whose timestamp is earlier than the
        pre-registered threshold (anti-p-hacking invariant violation).
        Guarantees: TruthEquationEvaluator rejects the observation immediately.
        """
        evaluator = TruthEquationEvaluator()
        now = time.time()

        thresh = NoiseCalibrationThreshold(
            threshold_id="thresh-time-01",
            domain="timing_domain",
            thresholds={"speedup": 1.2},
            noise_floor={"speedup": 0.05},
            falsification_floor={"speedup": 0.9},
            registered_timestamp=now
        )

        # Observation forged with a timestamp prior to threshold registration
        stale_obs = ObservationVector(
            observation_id="obs-stale-01",
            domain="timing_domain",
            metrics={"speedup": 1.5},
            raw_payload_hash="payload_stale_01",
            timestamp=now - 10.0  # 10 seconds before registration
        )

        claim = KnowledgeState(
            claim_id="claim-time-01",
            domain="timing_domain",
            tier=EpistemicTier.TIER_3_EXPLORATORY,
            confidence=0.20,
            verified_replications=0,
            counter_examples=0,
            last_verified_timestamp=now - 20.0,
            state_hash="initial_hash",
            history_chain_hash=GENESIS_HASH
        )

        with pytest.raises(ValueError, match="Anti-p-hacking gate"):
            evaluator.evaluate(claim, stale_obs, thresh)

    # ─────────────────────────────────────────────────────────────────
    # ATTACK 4: EPISTEMIC LEDGER TAMPERING ATTACK
    # ─────────────────────────────────────────────────────────────────
    def test_04_epistemic_ledger_tampering_detected(self, temp_ledger):
        """
        Adversary: Bypasses the application layer and executes direct SQL update
        on the SQLite database, modifying prior operator output or decision.
        Guarantees: verify_ledger_integrity() detects broken hash chain.
        """
        ledger = temp_ledger
        now = time.time()

        thresh = NoiseCalibrationThreshold(
            threshold_id="thresh-ledger-01",
            domain="cryptography",
            thresholds={"entropy": 7.5},
            noise_floor={"entropy": 0.1},
            falsification_floor={"entropy": 6.0},
            registered_timestamp=now - 2.0
        )

        obs = ObservationVector(
            observation_id="obs-ledger-01",
            domain="cryptography",
            metrics={"entropy": 7.8},
            raw_payload_hash="payload_ledger_01",
            timestamp=now - 1.0
        )

        claim_id = "claim-tamper-01"
        ledger.initialize_claim(claim_id, "cryptography", EpistemicTier.TIER_3_EXPLORATORY, 0.3)
        ledger.evaluate_and_record(claim_id, obs, thresh)

        # Baseline check: ledger must be healthy
        is_valid, count, msg = ledger.verify_ledger_integrity()
        assert is_valid is True
        assert count == 1

        # Adversarial tamper: modify operator_output directly in sqlite
        with ledger._get_connection() as conn:
            conn.execute("UPDATE truth_evaluations SET operator_output = 999.0 WHERE sequence_id = 1;")
            conn.commit()

        # Audit check: ledger must flag cryptographic corruption
        is_valid_after_tamper, broken_seq, tamper_msg = ledger.verify_ledger_integrity()
        assert is_valid_after_tamper is False
        assert broken_seq == 1
        assert "Record hash mismatch at sequence 1" in tamper_msg

    # ─────────────────────────────────────────────────────────────────
    # ATTACK 5: FALSE REPLICATION ATTACK
    # ─────────────────────────────────────────────────────────────────
    def test_05_false_replication_attack_rejected(self, temp_ledger):
        """
        Adversary: Attempts to achieve second replication (promoting to Tier 1)
        by replaying the same experiment run with identical seed, execution ID,
        or session context.
        Guarantees: MultiAxisIndependenceValidator detects axis failures,
        evaluation flags FALSE_REPLICATION_REJECTED, delta_k = 0, promotion blocked.
        """
        ledger = temp_ledger
        evaluator = TruthEquationEvaluator()
        now = time.time()

        thresh = NoiseCalibrationThreshold(
            threshold_id="thresh-rep-01",
            domain="replication_domain",
            thresholds={"accuracy": 0.85},
            noise_floor={"accuracy": 0.02},
            falsification_floor={"accuracy": 0.70},
            registered_timestamp=now - 5.0
        )

        # First run (legitimate discovery)
        obs_1 = ObservationVector(
            observation_id="obs-run-1",
            domain="replication_domain",
            metrics={"accuracy": 0.90},
            raw_payload_hash="hash_run_1",
            timestamp=now - 4.0,
            provenance={
                "execution_id": "run-001",
                "cold_start": True,
                "seed": 42,
                "context_id": "session-A",
                "pid": 1001,
                "nonce": "nonce-001"
            }
        )

        claim_id = "claim-replication-01"
        res_1 = ledger.evaluate_and_record(claim_id, obs_1, thresh)
        assert res_1.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL
        assert res_1.updated_knowledge_state.verified_replications == 1

        # Second run: Adversary replays identical execution ID and reused PRNG seed
        obs_replay = ObservationVector(
            observation_id="obs-run-2-forged",
            domain="replication_domain",
            metrics={"accuracy": 0.91},
            raw_payload_hash="hash_run_2",
            timestamp=now - 2.0,
            provenance={
                "execution_id": "run-001",  # Duplicate execution identity (I1 failure)
                "cold_start": True,
                "seed": 42,                # Reused PRNG seed (I3 failure)
                "context_id": "session-A",  # Shared context (I4 failure)
                "pid": 1001,               # Shared PID (I5 failure)
                "nonce": "nonce-002"
            }
        )

        res_2 = ledger.evaluate_and_record(claim_id, obs_replay, thresh)
        assert res_2.decision == "FALSE_REPLICATION_REJECTED"
        assert res_2.fail_closed_triggered is True
        assert res_2.operator_output == 0.0
        # Verified replications must remain 1, tier remains PROVISIONAL (blocked from Tier 1)
        assert res_2.updated_knowledge_state.verified_replications == 1
        assert res_2.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL

        # Legitimate independent replication (all axes distinct)
        obs_independent = ObservationVector(
            observation_id="obs-run-2-clean",
            domain="replication_domain",
            metrics={"accuracy": 0.92},
            raw_payload_hash="hash_run_2_clean",
            timestamp=now - 1.0,
            provenance={
                "execution_id": "run-002",
                "cold_start": True,
                "seed": 84,
                "context_id": "session-B",
                "pid": 1002,
                "nonce": "nonce-003"
            }
        )

        res_3 = ledger.evaluate_and_record(claim_id, obs_independent, thresh)
        assert res_3.decision == "PROMOTED_TIER"
        assert res_3.updated_knowledge_state.verified_replications == 2
        assert res_3.updated_knowledge_state.tier == EpistemicTier.TIER_1_VERIFIED
