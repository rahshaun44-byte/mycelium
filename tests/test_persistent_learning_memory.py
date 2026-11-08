#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════
  QUANTUM FLEX: M5.1 PERSISTENT LEARNING MEMORY ACCEPTANCE SUITE
═════════════════════════════════════════════════════════════════════
Tests all core invariants of M5.1:
  TC-M51-01: Episodic Ingestion (Attempted, Baseline, Objective)
  TC-M51-02: Success Manifest Recording (Invariants Passed, Insights)
  TC-M51-03: Failure Diagnostics & Root Cause (What failed, Why it failed)
  TC-M51-04: Experiment Deltas & Deterministic Diff Digests (What changed)
  TC-M51-05: Independent Witness Verification & Mutation Testing Survival
  TC-M51-06: Protection 1 — Don't Confuse Activity With Intelligence
  TC-M51-07: Protection 2 — Authority Separation & Fail-Closed Policy Quarantine
  TC-M51-08: Protection 3 — Empirical Quantum Advantage vs Classical Baseline
  TC-M51-09: Anti-Pattern Avoidance & Cumulative Query Retrieval
  TC-M51-10: Cryptographic Hash Chaining & Tamper-Evident Ledger
"""

import json
import pathlib
import pytest
import tempfile

from sentinel.learning.persistent_memory import (
    PersistentLearningMemory,
    EpisodeStatus,
    EpistemicCategory,
    ChangeType,
    VerifierType,
    TargetSubsystem,
    AuthorizationStatus,
)


@pytest.fixture
def temp_memory():
    """Provides a fresh isolated PersistentLearningMemory instance in a temp directory."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = pathlib.Path(tmpdir) / "test_persistent_memory.db"
        memory = PersistentLearningMemory(db_path=db_path)
        yield memory


# -----------------------------------------------------------------------------
# TC-M51-01: Episodic Ingestion
# -----------------------------------------------------------------------------
def test_record_learning_attempt(temp_memory):
    eid = temp_memory.record_learning_attempt(
        domain="Quantum Information",
        task_id="TASK-GHZ-OPT-01",
        hypothesis="Dynamic pulse shaping reduces ZZ crosstalk in GHZ-8 state preparation",
        objective="Achieve witness expectation < -0.40 on physical Heron r2 silicon",
        baseline_state={"circuit_depth": 42, "witness_expectation": -0.32, "qubits": 8},
    )
    assert eid.startswith("ep-")
    trajectory = temp_memory.get_intelligence_trajectory()
    assert trajectory["total_episodes"] == 1
    assert trajectory["successful_episodes"] == 0
    assert trajectory["failed_episodes"] == 0


# -----------------------------------------------------------------------------
# TC-M51-02: Success Manifest Recording
# -----------------------------------------------------------------------------
def test_record_success_manifest(temp_memory):
    eid = temp_memory.record_learning_attempt(
        domain="Mathematics",
        task_id="TASK-LWE-LATTICE-01",
        hypothesis="Pre-computing Hermite Normal Form bases cuts Module-LWE keygen latency by 35%",
        objective="Reduce keygen CPU cycles without reducing security margin",
        baseline_state={"keygen_cycles": 1450000, "security_bits": 128},
    )
    mid = temp_memory.record_success_manifest(
        episode_id=eid,
        passed_invariants=["INV-SECURITY-128BIT", "INV-RFC8785-CANONICAL", "INV-DETERMINISTIC-KEYGEN"],
        performance_gain={"latency_reduction_pct": 37.4, "cycle_delta": -542300},
        discovered_insights=[
            "Sparse triangular reduction preserves lattice volume while eliminating 60% of inner loop operations.",
            "Zero degradation in dual lattice shortest vector attack resistance."
        ],
        reproducibility_proof="sha256:7f83b1657ff1fc53b92dc18148a1d65dfc2d4b1fa3d677284addd200126d9069",
    )
    assert mid.startswith("sm-")
    trajectory = temp_memory.get_intelligence_trajectory()
    assert trajectory["total_episodes"] == 1
    assert trajectory["successful_episodes"] == 1
    assert trajectory["success_rate"] == 1.0


# -----------------------------------------------------------------------------
# TC-M51-03: Failure Diagnostics & Root Cause Analysis
# -----------------------------------------------------------------------------
def test_record_failure_diagnostic(temp_memory):
    eid = temp_memory.record_learning_attempt(
        domain="Computational Science",
        task_id="TASK-VERIF-SOLVER-02",
        hypothesis="Increasing Newton-Raphson relaxation step to alpha=1.8 speeds up non-linear convergence",
        objective="Achieve 2x solver throughput on high-dimensional boundary conditions",
        baseline_state={"alpha": 1.0, "iterations": 85, "converged": True},
    )
    did = temp_memory.record_failure_diagnostic(
        episode_id=eid,
        failure_mode="Jacobian Singularity Divergence",
        violated_invariants=["INV-MONOTONIC-RESIDUAL-DECREASE", "INV-NUMERICAL-STABILITY-1E-12"],
        root_cause_analysis="Over-relaxation factor alpha=1.8 causes spectral radius of iteration matrix to exceed 1.0 near hyperbolic saddle points.",
        epistemic_category=EpistemicCategory.NUMERICAL_INSTABILITY,
        falsification_evidence={"divergence_iteration": 14, "max_eigenvalue": 1.42, "residual_norm": 1e8},
        preventative_rule="Enforce adaptive Armijo-Goldstein backtracking line search; cap relaxation alpha <= 1.0 unless Hessian is strictly positive definite.",
        error_trace="Traceback: FloatingPointError: SVD non-convergence in solver/core.py:112",
    )
    assert did.startswith("fd-")
    trajectory = temp_memory.get_intelligence_trajectory()
    assert trajectory["failed_episodes"] == 1


# -----------------------------------------------------------------------------
# TC-M51-04: Experiment Deltas & Deterministic Diff Digests
# -----------------------------------------------------------------------------
def test_record_experiment_deltas(temp_memory):
    eid = temp_memory.record_learning_attempt(
        domain="Machine Learning",
        task_id="TASK-EMBED-HYPERSPACE-01",
        hypothesis="Projecting nomic-embed-text 768-dim vectors onto Poincaré disk improves hierarchical taxonomic retrieval",
        objective="Improve MRR on nested ontology queries",
        baseline_state={"metric": "cosine", "manifold": "euclidean", "mrr": 0.72},
    )
    delta_id = temp_memory.record_experiment_delta(
        episode_id=eid,
        change_type=ChangeType.ALGORITHM_SELECTION,
        component_target="sentinel.intelligence.athena_vector_db.geometry",
        before_state={"geometry": "spherical_unit_norm", "curvature": 0.0},
        after_state={"geometry": "hyperbolic_poincare", "curvature": -1.0},
    )
    assert delta_id.startswith("dt-")


# -----------------------------------------------------------------------------
# TC-M51-05: Independent Witness Verification & Mutation Testing Survival
# -----------------------------------------------------------------------------
def test_record_independent_verification(temp_memory):
    eid = temp_memory.record_learning_attempt(
        domain="Hardware Security",
        task_id="TASK-TPM-PCR15-01",
        hypothesis="Extending PCR 15 with deterministic CBOM hash guarantees immutable node admission",
        objective="Survive independent witness replay and AST mutation testing",
        baseline_state={"pcr_index": 15, "extended": False},
    )
    vid = temp_memory.record_independent_verification(
        episode_id=eid,
        survived=True,
        witness_node="qfx-pixel (Titan M3 StrongBox)",
        verifier_type=VerifierType.MUTATION_TESTING,
        test_suite_digest="sha256:d8e8fca2dc0f896fd7cb4cb0031ba249",
        mutation_score=0.985,
        witness_signature="sig:secp256k1:a4f89d01e459b20743bcae6977112001eeb5c391204856a90823c10",
        details={"mutants_generated": 134, "mutants_killed": 132, "killed_pct": 98.51},
    )
    assert vid.startswith("iv-")


# -----------------------------------------------------------------------------
# TC-M51-06: Protection 1 — Don't Confuse Activity With Intelligence
# -----------------------------------------------------------------------------
def test_protection_1_intelligence_metrics(temp_memory):
    eid = temp_memory.record_learning_attempt(
        domain="Physics",
        task_id="TASK-LANDAUER-BOUND-01",
        hypothesis="Bit-erasure entropy matches theoretical kT ln(2) bound within 0.1% on simulated CMOS gate",
        objective="Measure genuine problem-solving accuracy and retention without activity confusion",
        baseline_state={"error_margin_pct": 1.2},
    )
    mid = temp_memory.record_intelligence_metrics(
        episode_id=eid,
        problem_solving_accuracy=0.962,
        knowledge_retention_score=0.991,
        generalization_score=0.884,
        error_correction_efficiency=4.5,
        computational_efficiency_ratio=18.4,
        benchmark_suite="QuantumFlex_Cognitive_Benchmark_Suite_v1",
    )
    assert mid.startswith("im-")
    trajectory = temp_memory.get_intelligence_trajectory()
    metrics = trajectory["longitudinal_metrics"]
    assert metrics["mean_problem_solving_accuracy"] == 0.962
    assert metrics["mean_knowledge_retention_score"] == 0.991
    assert metrics["mean_generalization_score"] == 0.884


# -----------------------------------------------------------------------------
# TC-M51-07: Protection 2 — Authority Separation & Fail-Closed Policy Quarantine
# -----------------------------------------------------------------------------
def test_protection_2_authority_separation(temp_memory):
    eid = temp_memory.record_learning_attempt(
        domain="Security Policy",
        task_id="TASK-REGO-PROPOSAL-01",
        hypothesis="Empirical memory footprint allows expanding R >= O margin to R >= 1.5 * O",
        objective="Propose OPA Rego policy update based on experimental telemetry",
        baseline_state={"reserve_ratio": 1.0},
    )
    # Propose policy change from learning engine
    proposal_id = temp_memory.propose_policy_change(
        episode_id=eid,
        target_subsystem=TargetSubsystem.OPA_REGO_POLICY,
        proposed_change={"rule": "reserve_invariant.rego", "new_margin": 1.5},
        empirical_justification="30 days of telemetry shows zero risk of reserve depletion under 1.5x constraint.",
    )
    assert proposal_id.startswith("prop-")

    # Verify policy proposal cannot be self-approved without witness signature
    with pytest.raises(ValueError):
        temp_memory.authorize_policy_proposal(
            proposal_id=proposal_id,
            witness_signature="short",  # Invalid signature
            approved=True,
        )

    # Valid independent witness authorization
    valid_sig = "sig:secp256k1:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    authorized = temp_memory.authorize_policy_proposal(
        proposal_id=proposal_id,
        witness_signature=valid_sig,
        approved=True,
    )
    assert authorized is True


# -----------------------------------------------------------------------------
# TC-M51-08: Protection 3 — Empirical Quantum Advantage vs Classical Baseline
# -----------------------------------------------------------------------------
def test_protection_3_quantum_advantage_comparison(temp_memory):
    eid = temp_memory.record_learning_attempt(
        domain="Quantum Information",
        task_id="TASK-QAOA-MAXCUT-01",
        hypothesis="QAOA p=4 on ibm_kingston achieves higher approximation ratio than classical Goemans-Williamson",
        objective="Empirically compare classical vs quantum execution",
        baseline_state={"graph_nodes": 12, "graph_edges": 24},
    )
    cid, ratio, demonstrated = temp_memory.record_quantum_advantage_comparison(
        episode_id=eid,
        problem_description="MaxCut on 12-node 3-regular graph",
        classical_solver="Goemans-Williamson (CVXPY SDP)",
        classical_time_ms=120.0,
        classical_accuracy=0.878,
        classical_cost_units=1.0,
        quantum_backend="ibm_kingston",
        quantum_job_id="job_ibm_kingston_20261108_qaoa_01",
        quantum_circuit_depth=28,
        quantum_shots=4000,
        quantum_time_ms=850.0,
        quantum_fidelity=0.92,
        raw_telemetry={"shots": 4000, "mitigation": "TREX", "qpu_temp_mk": 14.2},
    )
    assert cid.startswith("qa-")
    assert isinstance(ratio, float)
    # Quantum advantage is boolean verified against actual metrics, never blindly assumed true


# -----------------------------------------------------------------------------
# TC-M51-09: Anti-Pattern Avoidance & Cumulative Query Retrieval
# -----------------------------------------------------------------------------
def test_anti_pattern_avoidance_query(temp_memory):
    # Record a failure
    eid = temp_memory.record_learning_attempt(
        domain="Neuroscience",
        task_id="TASK-LIF-LEAK-01",
        hypothesis="Setting LIF membrane leakage decay tau=0.001 increases responsiveness to micro-spikes",
        objective="Improve spike detection rate",
        baseline_state={"tau": 0.05},
    )
    temp_memory.record_failure_diagnostic(
        episode_id=eid,
        failure_mode="Membrane Rapid Depolarization Loss",
        violated_invariants=["INV-MEMBRANE-POTENTIAL-BOUND"],
        root_cause_analysis="tau=0.001 causes membrane potential to dissipate before synaptic integration can occur.",
        epistemic_category=EpistemicCategory.CONSTRAINT_VIOLATION,
        falsification_evidence={"integrated_charge": 0.0001, "expected_threshold": 0.02},
        preventative_rule="Never configure LIF leakage time constant tau < 0.02 in neuromorphic monitor.",
    )

    # Agent checks prior failures before attempting new experiment
    failures = temp_memory.query_prior_failures("LIF membrane leakage")
    assert len(failures) == 1
    assert failures[0]["failure_mode"] == "Membrane Rapid Depolarization Loss"
    assert "tau < 0.02" in failures[0]["preventative_rule"]

    # Verify compiled prompt context contains the preventative rule
    context = temp_memory.compile_learning_context_for_prompt()
    assert "PREVENTED ANTI-PATTERNS" in context
    assert "Membrane Rapid Depolarization Loss" in context


# -----------------------------------------------------------------------------
# TC-M51-10: Cryptographic Hash Chaining & Tamper-Evident Ledger
# -----------------------------------------------------------------------------
def test_cryptographic_hash_chaining(temp_memory):
    eid1 = temp_memory.record_learning_attempt(
        domain="Physics",
        task_id="TASK-EXP-01",
        hypothesis="Hypothesis 1",
        objective="Objective 1",
        baseline_state={"x": 1},
    )
    hash1 = temp_memory.get_latest_record_hash()
    assert hash1 is not None and len(hash1) == 64

    eid2 = temp_memory.record_learning_attempt(
        domain="Physics",
        task_id="TASK-EXP-02",
        hypothesis="Hypothesis 2",
        objective="Objective 2",
        baseline_state={"x": 2},
    )
    hash2 = temp_memory.get_latest_record_hash()
    assert hash2 is not None and len(hash2) == 64
    assert hash1 != hash2
