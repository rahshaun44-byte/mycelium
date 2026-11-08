#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX AUTONOMOUS MUTATION LEARNER (M5.3 / PROVING GROUND 1)
  CONTINUOUS POLICY ASSURANCE VIA y = f(x - h) + k
═════════════════════════════════════════════════════════════════════════
Connects the QIAL-contained experiment loop to the AST mutation engine
and Rego policy ratchet. Evaluates whether policy test assertions kill
mutants without regressions, governing state transitions strictly through
the Equation of Truth.

Zero Cloud Spend: $0.00 (All runs execute locally on Yoga 7).
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sentinel.learning.truth_equation import (
    EpistemicTier,
    ObservationVector,
    NoiseCalibrationThreshold,
    KnowledgeState,
    TruthEvaluationResult
)
from sentinel.learning.epistemic_ledger import EpistemicLedger
from sentinel.learning.experiment_engine import ExperimentProposal, ExperimentSandbox

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_PATH = REPO_ROOT / "scripts" / "ast_mutation_engine.py"
BASELINE_PATH = REPO_ROOT / "sentinel" / "policies" / "mutation_baseline.json"
POLICY_DIR = REPO_ROOT / "sentinel" / "policies"


class MutationPolicyLearner:
    """
    Autonomous learner for Rego policy mutation hardening.
    """

    def __init__(self, ledger: Optional[EpistemicLedger] = None):
        self.ledger = ledger or EpistemicLedger()
        self.sandbox = ExperimentSandbox(self.ledger, REPO_ROOT)

    def load_baseline(self) -> Dict[str, Any]:
        if not BASELINE_PATH.exists():
            return {}
        with open(BASELINE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)

    def run_policy_mutation_test(
        self,
        policy_name: str,
        claim_id: Optional[str] = None
    ) -> TruthEvaluationResult:
        """
        Executes an end-to-end learning step for a specific policy:
        1. Queries current baseline to build pre-registered threshold h.
        2. QIAL generates an experiment proposal.
        3. Executes AST mutation engine inside sandbox to get authentic metrics x.
        4. Evaluates y = f(x - h) + k and updates EpistemicLedger.
        """
        baselines = self.load_baseline()
        policy_entry = baselines.get(policy_name, {})
        max_survived = policy_entry.get("max_survived", 0)

        cid = claim_id or f"claim-policy-mutation-{policy_name}"

        # 1. Pre-registered noise and falsification threshold h
        threshold = NoiseCalibrationThreshold(
            threshold_id=f"thresh-mut-{policy_name}-{int(time.time() * 1000)}",
            domain="policy_mutation",
            thresholds={
                "kill_ratio": 0.85,             # Must kill at least 85% of non-equivalent mutants
            },
            noise_floor={
                "kill_ratio": 0.02,             # 2% variance margin
            },
            falsification_floor={
                "kill_ratio": 0.50,             # Below 50% kill is an outright falsification
            },
            constraints_max={
                "execution_faults": 0.0,        # Zero execution faults allowed (ceiling constraint)
            },
            registered_timestamp=time.time() - 0.1
        )

        # 2. QIAL candidate proposal
        proposal = ExperimentProposal(
            proposal_id=f"prop-mut-{policy_name}-{int(time.time() * 1000)}",
            target_claim_id=cid,
            domain="policy_mutation",
            hypothesis_statement=f"Policy {policy_name} test suite kills >= 85% of mutants with zero execution faults.",
            proposed_parameters={"policy_name": policy_name, "max_survived": max_survived},
            model_predicted_metrics={"kill_ratio": 1.0, "execution_faults": 0.0}  # Will be discarded!
        )

        # 3. Execution handler measuring authentic telemetry
        def execute_mutation_run(params: Dict[str, Any]) -> Dict[str, float]:
            target_policy = params["policy_name"]
            policy_file = POLICY_DIR / target_policy
            
            if not policy_file.exists():
                return {"kill_ratio": 0.0, "execution_faults": 1.0, "survived": 999.0}

            with tempfile.TemporaryDirectory() as td:
                out_path = Path(td) / "report.json"
                cmd = [
                    sys.executable,
                    str(ENGINE_PATH),
                    str(policy_file),
                    "--json-out",
                    str(out_path)
                ]
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    cwd=str(REPO_ROOT)
                )

                if not out_path.exists():
                    return {"kill_ratio": 0.0, "execution_faults": 1.0, "survived": 999.0}

                with open(out_path, "r", encoding="utf-8") as f:
                    output_data = json.load(f)

                stats = output_data.get("stats", {})
                killed = stats.get("killed", 0)
                survived = stats.get("survived", 0)
                faults = 1.0 if output_data.get("status") == "FAULT" else 0.0
                total = killed + survived

                kill_ratio = (killed / total) if total > 0 else 0.0

                return {
                    "kill_ratio": float(kill_ratio),
                    "execution_faults": float(faults),
                    "survived": float(survived),
                    "killed": float(killed)
                }

        # 4. Sandboxed execution & truth evaluation
        result = self.sandbox.run_contained_experiment(
            proposal=proposal,
            threshold=threshold,
            execution_handler=execute_mutation_run
        )

        return result
