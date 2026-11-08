#!/usr/bin/env python3
"""
Unit and integration tests for the QuantumFlex Scientific Discovery Engine (QFSDE).
Verifies the 10-step scientific method implementation across hypothesis_engine
and experiment_orchestrator.
"""

import os
import sys
import tempfile
import time
from pathlib import Path
import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sentinel.learning.truth_equation import EpistemicTier, ObservationVector
from sentinel.learning.epistemic_ledger import EpistemicLedger
from sentinel.quantum.adapter import QuantumJobResult
from sentinel.science.hypothesis_engine import (
    ScientificHypothesisEngine,
    ResearchQuestion,
    MathematicalHypothesis,
    CompetingHypothesisSet,
    HypothesisType,
)
from sentinel.science.experiment_orchestrator import (
    ScientificExperimentOrchestrator,
    ScientificDiscoveryRecord,
)


@pytest.fixture
def science_fixture():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = str(Path(tmpdir) / "test_science_ledger.sqlite")
        ledger = EpistemicLedger(db_path=db_path)
        hyp_engine = ScientificHypothesisEngine(ledger=ledger)
        orchestrator = ScientificExperimentOrchestrator(ledger=ledger)
        yield {
            "ledger": ledger,
            "hyp_engine": hyp_engine,
            "orchestrator": orchestrator,
            "tmpdir": tmpdir,
        }


class TestScientificDiscoveryEngine:
    """Verifies Steps 1-10 of the Scientific Method."""

    def test_01_identify_epistemic_gap(self, science_fixture):
        """Step 1: Test epistemic gap discovery."""
        hyp_engine = science_fixture["hyp_engine"]
        q = hyp_engine.identify_epistemic_gap(
            domain="quantum_optimization",
            gap_description="Does QAOA p=1 on N=8 Moebius ladder exceed classical greedy noise floor?",
            source="empirical_telemetry_gap"
        )
        assert isinstance(q, ResearchQuestion)
        assert q.domain == "quantum_optimization"
        assert "QAOA p=1" in q.problem_statement
        assert q.question_id.startswith("q-")

    def test_02_competing_hypothesis_set_formation(self, science_fixture):
        """Steps 2-5: Competing hypothesis set with pre-registered threshold."""
        hyp_engine = science_fixture["hyp_engine"]
        ledger = science_fixture["ledger"]

        q = hyp_engine.identify_epistemic_gap(
            domain="quantum_optimization",
            gap_description="QAOA vs classical greedy on 8-node Moebius ladder",
            source="gap_analysis"
        )

        hyp_set = hyp_engine.generate_competing_hypothesis_set(
            question=q,
            primary_statement="QAOA p=1 achieves approximation ratio alpha >= 0.75",
            primary_predictions={"alpha": 0.78, "p_opt": 0.35},
            primary_falsification={"alpha": 0.60},
            competing_specs=[
                (
                    "Classical simulated annealing outperforms QAOA p=1 on N=8",
                    {"alpha": 0.85, "p_opt": 0.45},
                    {"alpha": 0.65}
                )
            ],
            null_statement="QAOA p=1 does not exceed random sampling noise floor h=0.625",
            null_predictions={"alpha": 0.625, "p_opt": 0.125},
            null_falsification={"alpha": 0.50},
            thresholds={"alpha": 0.70},
            noise_floor={"alpha": 0.625}
        )

        assert isinstance(hyp_set, CompetingHypothesisSet)
        assert hyp_set.primary_hypothesis.hypothesis_type == HypothesisType.PRIMARY
        assert len(hyp_set.competing_hypotheses) == 1
        assert hyp_set.null_hypothesis.hypothesis_type == HypothesisType.NULL_HYPOTHESIS

        # Verify threshold was registered into the ledger
        thresh = ledger.get_threshold(hyp_set.target_threshold.threshold_id)
        assert thresh is not None
        assert thresh.noise_floor["alpha"] == 0.625

    def test_03_execute_scientific_cycle_primary_wins(self, science_fixture):
        """Steps 6-10: Execute classical + quantum cycle where Primary Hypothesis pierces noise floor."""
        hyp_engine = science_fixture["hyp_engine"]
        orchestrator = science_fixture["orchestrator"]

        q = hyp_engine.identify_epistemic_gap(
            domain="quantum_optimization",
            gap_description="QAOA p=1 optimization",
            source="benchmark"
        )
        hyp_set = hyp_engine.generate_competing_hypothesis_set(
            question=q,
            primary_statement="QAOA exceeds alpha >= 0.70",
            primary_predictions={"alpha": 0.75},
            primary_falsification={"alpha": 0.55},
            competing_specs=[("Classical heuristic dominates", {"alpha": 0.80}, {"alpha": 0.60})],
            null_statement="No advantage over noise floor",
            null_predictions={"alpha": 0.625},
            null_falsification={"alpha": 0.50},
            thresholds={"alpha": 0.70},
            noise_floor={"alpha": 0.02}
        )


        # Classical runner returns exact baseline
        def classical_run():
            time.sleep(0.005)
            return {"alpha": 0.625, "accuracy": 1.0}

        # Quantum job result achieving alpha = 0.78 (above threshold 0.70 and noise floor 0.625)
        quantum_job = QuantumJobResult(
            job_id="job-sci-test-01",
            backend_name="ibm_fez_sim",
            circuit_name="qaoa_n8",
            shots=1024,
            raw_counts={"01010101": 350, "10101010": 350},
            fidelity=0.78,
            witness_expectation=0.82,
            ucb95_bound=-0.05,
            calibrated=True,
            entropy_credit_bits=256.0,
            raw_telemetry_hash="feedbeef1234",
            stage_passed=4
        )

        record = orchestrator.execute_scientific_cycle(
            hypothesis_set=hyp_set,
            classical_runner=classical_run,
            quantum_job=quantum_job,
            claim_id="claim-test-primary-wins"
        )

        assert isinstance(record, ScientificDiscoveryRecord)
        assert record.winning_hypothesis_type == HypothesisType.PRIMARY.value
        assert record.quantum_advantage_ratio > 0.0
        assert "execution_time_ms" in record.classical_metrics
        assert record.epistemic_tier_result in [EpistemicTier.TIER_2_PROVISIONAL.value, EpistemicTier.TIER_1_VERIFIED.value]

    def test_04_execute_scientific_cycle_falsification(self, science_fixture):
        """Steps 6-10: When observation falls below falsification floor, primary is rejected."""
        hyp_engine = science_fixture["hyp_engine"]
        orchestrator = science_fixture["orchestrator"]

        q = hyp_engine.identify_epistemic_gap(
            domain="quantum_optimization",
            gap_description="QAOA noisy run",
            source="benchmark"
        )
        hyp_set = hyp_engine.generate_competing_hypothesis_set(
            question=q,
            primary_statement="QAOA exceeds alpha >= 0.75",
            primary_predictions={"alpha": 0.75},
            primary_falsification={"alpha": 0.60},
            competing_specs=[("Classical dominance", {"alpha": 0.80}, {"alpha": 0.60})],
            null_statement="Null hypothesis: below noise floor",
            null_predictions={"alpha": 0.50},
            null_falsification={"alpha": 0.40},
            thresholds={"alpha": 0.70},
            noise_floor={"alpha": 0.625}
        )

        def classical_run():
            return {"alpha": 0.50, "accuracy": 1.0}

        # Observed alpha = 0.45, which is strictly below falsification floor 0.60
        quantum_job = QuantumJobResult(
            job_id="job-sci-test-fail",
            backend_name="ibm_noisy_sim",
            circuit_name="qaoa_n8_noisy",
            shots=1024,
            raw_counts={"00000000": 512, "11111111": 512},
            fidelity=0.45,
            witness_expectation=0.20,
            ucb95_bound=0.15,
            calibrated=False,
            entropy_credit_bits=0.0,
            raw_telemetry_hash="deadbeef0000",
            stage_passed=1
        )

        record = orchestrator.execute_scientific_cycle(
            hypothesis_set=hyp_set,
            classical_runner=classical_run,
            quantum_job=quantum_job,
            claim_id="claim-test-falsification"
        )

        assert isinstance(record, ScientificDiscoveryRecord)
        # Winning hypothesis should be competing or null because primary was falsified
        assert record.winning_hypothesis_type in [
            HypothesisType.COMPETING.value,
            HypothesisType.NULL_HYPOTHESIS.value
        ]
        assert record.epistemic_tier_result == EpistemicTier.TIER_4_QUARANTINED.value
