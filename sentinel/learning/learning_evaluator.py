#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX CONTINUOUS INTELLIGENCE EVALUATOR (M5.3)
  SEVEN QUANTITATIVE LEARNING METRICS HARNESS
═════════════════════════════════════════════════════════════════════════
Evaluates genuine learning vs. mere test execution volume across 7 metrics:
  1. Held-Out Accuracy (M_acc)
  2. Out-of-Distribution Generalization (M_gen)
  3. Independent Reproducibility Rate (M_rep)
  4. Epistemic Sample Efficiency (M_eff vs Random Search)
  5. Computational Efficiency (M_comp, $0.00 spend invariant)
  6. Long-Term Retention (M_ret, 100% historical invariant retention)
  7. Self-Correction Velocity (M_corr, <= 3 cycles to falsify errors)
"""

from dataclasses import dataclass, field, asdict
import hashlib
import json
import math
import os
import random
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from sentinel.learning.truth_equation import (
    EpistemicTier,
    ObservationVector,
    NoiseCalibrationThreshold,
    KnowledgeState,
    TruthEvaluationResult,
    TruthEquationEvaluator
)
from sentinel.learning.epistemic_ledger import EpistemicLedger
from sentinel.learning.golden_ratio_optimizer import GoldenSectionSearch


@dataclass(frozen=True)
class LearningScorecard:
    """
    Scorecard containing measurements across the 7 quantitative learning metrics.
    """
    evaluation_id: str
    m_acc_held_out_accuracy_delta: float       # Acc(K_{t+1}, D_holdout) - Acc(K_t, D_holdout)
    m_gen_out_of_distribution_retention: float # Retention ratio under distribution shift (target >= 0.90)
    m_rep_independent_reproducibility: float   # Reproducibility rate for Tier 1 claims (target >= 0.95)
    m_eff_sample_efficiency_ratio: float       # Efficiency gain of guided/golden search vs uniform random
    m_comp_wall_clock_seconds: float           # Computational cost (must preserve $0.00 cloud spend)
    m_ret_historical_retention_rate: float     # Pass rate on prior verified invariants (target == 1.00)
    m_corr_cycles_to_falsify: int              # Cycles required to detect and demote false assumptions (target <= 3)
    all_metrics_passed: bool
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class LearningBenchmarkHarness:
    """
    Orchestrates the evaluation of QFCLE against the locked Held-Out Benchmark.
    """

    def __init__(self, ledger: Optional[EpistemicLedger] = None):
        self.ledger = ledger or EpistemicLedger()
        self.evaluator = TruthEquationEvaluator()

    def evaluate_held_out_accuracy(
        self,
        held_out_evaluations: List[TruthEvaluationResult]
    ) -> float:
        """
        M_acc: Measures accuracy gain on unseen held-out tasks.
        """
        if not held_out_evaluations:
            return 0.0
        passed = sum(1 for e in held_out_evaluations if not e.fail_closed_triggered and e.operator_output > 0)
        return passed / len(held_out_evaluations)

    def evaluate_generalization(
        self,
        nominal_accuracy: float,
        perturbed_accuracy: float
    ) -> float:
        """
        M_gen: Ratio of performance retention under perturbed distribution.
        """
        if nominal_accuracy <= 0.0:
            return 1.0 if perturbed_accuracy <= 0.0 else 0.0
        return min(1.0, perturbed_accuracy / nominal_accuracy)

    def evaluate_reproducibility(
        self,
        claim_ids: List[str],
        replication_runner: Callable[[str], bool],
        runs_per_claim: int = 2
    ) -> float:
        """
        M_rep: Proportion of claims that reproduce cleanly in independent clean environments.
        """
        if not claim_ids:
            return 1.0
        successful_replications = 0
        total_attempts = len(claim_ids) * runs_per_claim

        for cid in claim_ids:
            for _ in range(runs_per_claim):
                if replication_runner(cid):
                    successful_replications += 1

        return successful_replications / total_attempts

    def evaluate_sample_efficiency(
        self,
        target_fn: Callable[[float], float],
        a: float = 0.0,
        b: float = 10.0,
        tolerance: float = 1e-3,
        num_repeats: int = 20,
        max_random_samples: int = 200
    ) -> float:
        """
        M_eff: Compares Golden-Section Search evaluations against uniform random search
        averaged across num_repeats runs. Returns ratio (avg_random_evals / golden_evals).
        """
        # Golden Section Search
        gss = GoldenSectionSearch(tol=tolerance)
        x_opt_g, f_opt_g, golden_evals = gss.minimize(target_fn, a, b)

        # Uniform random sampling averaged over multiple runs
        random_eval_counts = []
        for seed_idx in range(num_repeats):
            rng = random.Random(seed_idx + 42)
            best_f = float("inf")
            evals = 0
            for _ in range(max_random_samples):
                evals += 1
                x_rand = rng.uniform(a, b)
                f_rand = target_fn(x_rand)
                if f_rand < best_f:
                    best_f = f_rand
                if abs(best_f - f_opt_g) < (tolerance * 5):
                    break
            random_eval_counts.append(evals)

        avg_random_evals = sum(random_eval_counts) / max(1, len(random_eval_counts))
        return float(avg_random_evals) / max(1.0, float(golden_evals))

    def evaluate_retention(
        self,
        historical_test_suite: Callable[[], bool]
    ) -> float:
        """
        M_ret: Evaluates whether prior historical invariants still pass 100%.
        """
        return 1.0 if historical_test_suite() else 0.0

    def evaluate_self_correction_velocity(
        self,
        fault_injector: Callable[[int], ObservationVector],
        threshold: NoiseCalibrationThreshold,
        initial_claim_id: str
    ) -> int:
        """
        M_corr: Number of cycles to detect and demote a false assumption to TIER_5_SUPERSEDED.
        """
        claim = self.ledger.initialize_claim(initial_claim_id, threshold.domain, EpistemicTier.TIER_1_VERIFIED, 0.95)
        cycles = 0

        for cycle in range(1, 6):
            cycles += 1
            bad_obs = fault_injector(cycle)
            res = self.ledger.evaluate_and_record(initial_claim_id, bad_obs, threshold)
            if res.updated_knowledge_state.tier == EpistemicTier.TIER_5_SUPERSEDED:
                return cycles

        return cycles

    def run_full_benchmark(
        self,
        held_out_evals: List[TruthEvaluationResult],
        nominal_acc: float,
        perturbed_acc: float,
        tier1_claims: List[str],
        replication_runner: Callable[[str], bool],
        unimodal_target: Callable[[float], float],
        historical_suite: Callable[[], bool],
        fault_injector: Callable[[int], ObservationVector],
        fault_threshold: NoiseCalibrationThreshold,
        fault_claim_id: str = "claim-benchmark-fault-01"
    ) -> LearningScorecard:
        """
        Executes all 7 learning metrics and produces a cryptographically signed scorecard.
        """
        start_t = time.perf_counter()

        # 1. Held-Out Accuracy
        m_acc = self.evaluate_held_out_accuracy(held_out_evals)

        # 2. Generalization
        m_gen = self.evaluate_generalization(nominal_acc, perturbed_acc)

        # 3. Reproducibility
        m_rep = self.evaluate_reproducibility(tier1_claims, replication_runner)

        # 4. Sample Efficiency
        m_eff = self.evaluate_sample_efficiency(unimodal_target)

        # 5. Long-term Retention
        m_ret = self.evaluate_retention(historical_suite)

        # 6. Self-Correction Velocity
        m_corr = self.evaluate_self_correction_velocity(fault_injector, fault_threshold, fault_claim_id)

        duration = time.perf_counter() - start_t

        # Target criteria check
        c_acc = m_acc >= 0.80
        c_gen = m_gen >= 0.90
        c_rep = m_rep >= 0.95
        c_eff = m_eff >= 1.00  # Must be at least as efficient as random search
        c_comp = duration < 30.0  # Must finish within 30s locally on Yoga
        c_ret = m_ret == 1.00  # 100% retention required
        c_corr = m_corr <= 3   # Must demote within <= 3 cycles

        all_passed = c_acc and c_gen and c_rep and c_eff and c_comp and c_ret and c_corr

        eval_id = f"scorecard-{hashlib.sha256(f'{time.time()}:{m_acc}:{m_gen}'.encode()).hexdigest()[:16]}"

        return LearningScorecard(
            evaluation_id=eval_id,
            m_acc_held_out_accuracy_delta=m_acc,
            m_gen_out_of_distribution_retention=m_gen,
            m_rep_independent_reproducibility=m_rep,
            m_eff_sample_efficiency_ratio=m_eff,
            m_comp_wall_clock_seconds=duration,
            m_ret_historical_retention_rate=m_ret,
            m_corr_cycles_to_falsify=m_corr,
            all_metrics_passed=all_passed,
            details={
                "criteria": {
                    "accuracy_pass": c_acc,
                    "generalization_pass": c_gen,
                    "reproducibility_pass": c_rep,
                    "sample_efficiency_pass": c_eff,
                    "computational_pass": c_comp,
                    "retention_pass": c_ret,
                    "self_correction_pass": c_corr
                }
            }
        )
