#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX QUANTUM RESEARCH ADAPTER TEST SUITE (M5.5)
  VERIFIES 4-STAGE SCREENING GATE & IBM HERON PROVENANCE INTEGRATION
═════════════════════════════════════════════════════════════════════════
Tests:
  TC-Q55-01: Local Aer Simulator Pre-Flight & Clifford Verification ($0.00 Spend)
  TC-Q55-02: Uncalibrated IBM Run db8nsvob Fails Closed Under y = f(x - h) + k
  TC-Q55-03: Certified IBM Run dbl33e56 Passes Gate & Promotes Epistemic Tier
  TC-Q55-04: 4-Stage Classical-to-Quantum Experimental Funnel Enforcement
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

try:
    from qiskit import QuantumCircuit
    from tools.preflight_quantum_circuit import build_canonical_benchmark_circuit
    QISKIT_AVAILABLE = True
except ImportError:
    QISKIT_AVAILABLE = False
    QuantumCircuit = None
    build_canonical_benchmark_circuit = None

from sentinel.learning.truth_equation import EpistemicTier
from sentinel.learning.epistemic_ledger import EpistemicLedger
from sentinel.quantum.adapter import (
    LocalAerSimulatorAdapter,
    IBMHeronProvenanceAdapter,
    FourStageQuantumEvaluator,
    QuantumJobResult
)


@pytest.fixture
def quantum_evaluator():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = str(Path(tmpdir) / "test_quantum_ledger.sqlite")
        ledger = EpistemicLedger(db_path=db_path)
        evaluator = FourStageQuantumEvaluator(ledger=ledger)
        yield evaluator


@pytest.mark.skipif(not QISKIT_AVAILABLE, reason="qiskit not installed in active environment")
def test_01_local_aer_simulator_preflight(quantum_evaluator):
    """Stage 1 & 2: Local Aer simulator runs locally with 0 cloud spend."""
    adapter = quantum_evaluator.sim_adapter
    qc = build_canonical_benchmark_circuit("bell_2q")
    res = adapter.run_circuit(qc, shots=1024)

    assert res.backend_name == "local_aer_qasm"
    assert res.fidelity >= 0.95
    assert res.ucb95_bound < 0.0
    assert res.calibrated is True
    assert res.stage_passed == 2


@pytest.mark.skipif(not QISKIT_AVAILABLE, reason="qiskit not installed in active environment")
def test_02_uncalibrated_ibm_run_fails_closed(quantum_evaluator):
    """
    Historical run db8nsvob (UCB95 > 0, uncalibrated) fails the 4-stage gate fail-closed:
    f(x - h) = 0.0, zero entropy credit, knowledge baseline k untouched.
    """
    adapter = quantum_evaluator.qpu_adapter
    uncalibrated_job = adapter.get_historical_job("db8nsvob3g5c73egl760")

    eval_result = quantum_evaluator.evaluate_quantum_job(
        job_result=uncalibrated_job,
        claim_id="claim-quantum-ghz-db8nsvob"
    )

    # Must fail-closed due to ceiling constraint violation (uncalibrated_fault = 1.0 > 0.0)
    # and UCB95 > 0 (entanglement_margin < 0)
    assert eval_result.fail_closed_triggered is True
    assert eval_result.operator_output <= 0.0
    assert "Fail-closed" in eval_result.rationale or "violated" in eval_result.rationale
    assert eval_result.updated_knowledge_state.tier in [EpistemicTier.TIER_3_EXPLORATORY, EpistemicTier.TIER_4_QUARANTINED]


@pytest.mark.skipif(not QISKIT_AVAILABLE, reason="qiskit not installed in active environment")
def test_03_certified_ibm_run_passes_and_promotes(quantum_evaluator):
    """
    Historical run dbl33e56 (UCB95 < 0, 93.55% fidelity) clears the 4-stage gate:
    promotes exploratory claim to TIER_2_PROVISIONAL.
    """
    adapter = quantum_evaluator.qpu_adapter
    calibrated_job = adapter.get_historical_job("dbl33e56p51s73cnltvg")

    eval_result = quantum_evaluator.evaluate_quantum_job(
        job_result=calibrated_job,
        claim_id="claim-quantum-ghz-certified"
    )

    assert eval_result.fail_closed_triggered is False
    assert eval_result.operator_output > 0.0
    assert eval_result.decision == "PROMOTED_TIER"
    assert eval_result.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL
    assert eval_result.updated_knowledge_state.verified_replications == 1


@pytest.mark.skipif(not QISKIT_AVAILABLE, reason="qiskit not installed in active environment")
def test_04_four_stage_pipeline_dual_replication_promotion(quantum_evaluator):
    """
    Two independent verified QPU runs promote a quantum claim to TIER_1_VERIFIED.
    """
    adapter = quantum_evaluator.qpu_adapter
    claim_id = "claim-ghz-tripartite-hardware"

    # Run 1
    job1 = adapter.get_historical_job("dbl33e56p51s73cnltvg")
    res1 = quantum_evaluator.evaluate_quantum_job(job1, claim_id)
    assert res1.updated_knowledge_state.tier == EpistemicTier.TIER_2_PROVISIONAL
    assert res1.updated_knowledge_state.verified_replications == 1

    # Respect Axis I6 temporal refractory window (>= 1ms)
    time.sleep(0.002)

    # Run 2: Second verified independent run
    job2 = adapter.get_historical_job("dbm3499kbkrc73conhl0")
    res2 = quantum_evaluator.evaluate_quantum_job(job2, claim_id)
    assert res2.updated_knowledge_state.tier == EpistemicTier.TIER_1_VERIFIED
    assert res2.updated_knowledge_state.verified_replications == 2

    # Verify cryptographic integrity of ledger
    is_valid, count, msg = quantum_evaluator.ledger.verify_ledger_integrity()
    assert is_valid is True
    assert count == 2
