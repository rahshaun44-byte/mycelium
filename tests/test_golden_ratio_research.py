#!/usr/bin/env python3
"""
Unit and integration tests for the Golden Ratio Research Engine (GRTA / Milestone 7A).
Verifies the testable mathematical role of phi under the Equation of Truth:
  y = f(x - h) + k
  f_phi(z) = f(z; phi)
"""

import math
import os
import sys
import tempfile
from pathlib import Path
import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sentinel.learning.truth_equation import EpistemicTier
from sentinel.learning.epistemic_ledger import EpistemicLedger
from sentinel.science.golden_ratio_research import (
    GoldenRatioResearchEngine,
    PhiComparisonRecord,
    ResponseOperatorType,
    phi_nonlinear_operator,
    standard_sigmoid_operator,
    linear_piecewise_operator,
    PHI,
)


@pytest.fixture
def grta_fixture():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = str(Path(tmpdir) / "test_grta_ledger.sqlite")
        ledger = EpistemicLedger(db_path=db_path)
        engine = GoldenRatioResearchEngine(ledger=ledger)
        yield {
            "ledger": ledger,
            "engine": engine,
            "tmpdir": tmpdir,
        }


class TestGoldenRatioTruthArchitecture:
    """Tests the scientific evaluation of phi as an explicit mathematical component."""

    def test_01_fail_closed_boundary_at_zero(self):
        """f_phi(z) = 0 strictly whenever z <= 0 (x - h <= 0)."""
        assert phi_nonlinear_operator(-5.0) == 0.0
        assert phi_nonlinear_operator(-0.001) == 0.0
        assert phi_nonlinear_operator(0.0) == 0.0

        # Positive evaluation strictly above zero
        pos = phi_nonlinear_operator(0.5)
        assert pos > 0.0
        # Check asymptotic behavior: for large z, f_phi(z) -> z
        large = phi_nonlinear_operator(100.0)
        assert abs(large - 100.0) < 1e-6

    def test_02_phi_competing_hypothesis_set_generation(self, grta_fixture):
        """Pre-registers a balanced competing set with H_phi, H_comp, and H_null."""
        engine = grta_fixture["engine"]
        hyp_set = engine.generate_phi_competing_set(
            domain="loss_landscape_curvature",
            problem_description="Does phi-sigmoid provide optimal gradient gating?",
            target_metric="gradient_snr",
            noise_floor_val=0.15
        )

        assert hyp_set.question.domain == "loss_landscape_curvature"
        assert "phi" in hyp_set.primary_hypothesis.formal_statement.lower()
        assert len(hyp_set.competing_hypotheses) >= 1
        assert hyp_set.null_hypothesis is not None
        assert hyp_set.target_threshold.noise_floor["gradient_snr"] == 0.15

    def test_03_controlled_operator_head_to_head_comparison(self, grta_fixture):
        """Executes a controlled comparison between phi and non-phi baselines under identical residuals."""
        engine = grta_fixture["engine"]
        hyp_set = engine.generate_phi_competing_set(
            domain="signal_filtering",
            problem_description="Test phi vs standard sigmoid on noisy telemetry",
            target_metric="snr_retention",
            noise_floor_val=0.10
        )

        record = engine.execute_controlled_operator_comparison(
            hypothesis_set=hyp_set,
            sample_size=150,
            noise_level=0.12,
            seed=42
        )

        assert isinstance(record, PhiComparisonRecord)
        assert record.phi_operator_type == ResponseOperatorType.PHI_NONLINEAR.value
        assert record.competing_operator_type == ResponseOperatorType.STANDARD_SIGMOID.value
        assert record.phi_mean_score >= 0.0
        assert record.competing_mean_score >= 0.0
        assert isinstance(record.statistically_significant, bool)

    def test_04_controlled_learning_asymmetry_experiment(self, grta_fixture):
        """Evaluates beta = phi * alpha against baseline beta = 3.333 * alpha."""
        engine = grta_fixture["engine"]
        results = engine.evaluate_learning_asymmetry_hypothesis(
            alpha=0.15,
            test_cycles=100,
            seed=123
        )

        assert results["alpha"] == 0.15
        assert abs(results["beta_phi"] - (PHI * 0.15)) < 1e-4
        assert results["beta_baseline"] == 0.50
        assert results["beta_baseline_ratio"] > results["beta_phi_ratio"]
        assert "recommendation" in results

    def test_05_ledger_submission_and_epistemic_gating(self, grta_fixture):
        """Verifies that phi discoveries enter the 5-tier ledger under proper epistemic gating."""
        engine = grta_fixture["engine"]
        hyp_set = engine.generate_phi_competing_set(
            domain="quantum_circuit_compression",
            problem_description="Phi-ratio bracketing for QAOA beta angles",
            target_metric="compression_ratio",
            noise_floor_val=0.10
        )

        record = engine.execute_controlled_operator_comparison(
            hypothesis_set=hyp_set,
            sample_size=100,
            noise_level=0.10,
            seed=999
        )

        state = engine.submit_comparison_to_epistemic_ledger(record)
        assert state.claim_id.startswith("claim-grta-")
        assert state.domain == "golden_ratio_research"
        assert state.tier in [EpistemicTier.TIER_2_PROVISIONAL, EpistemicTier.TIER_4_QUARANTINED]
        # Never promoted directly to Tier 1 without independent replication
        assert state.tier != EpistemicTier.TIER_1_VERIFIED
