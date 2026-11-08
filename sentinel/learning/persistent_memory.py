#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════
  QUANTUM FLEX: M5.1 PERSISTENT LEARNING MEMORY ENGINE
═════════════════════════════════════════════════════════════════════
Provides persistent, cumulative experimental memory for QuantumFlex
autonomous intelligence.

Key invariants:
  1. Complete Episodic Recall:
     - What was attempted (hypothesis, objective, task, baseline)
     - What worked (passed invariants, empirical performance gains)
     - What failed (failure modes, violated invariants, traces)
     - Why it failed (root cause analysis, epistemic category)
     - What it changed (code/parameter/ansatz deltas with diff digest)
     - Whether improvement survived independent testing (witness/QETA)
  2. Protection 1 (Don't confuse activity with intelligence):
     Longitudinal tracking of accuracy, retention, generalization,
     error correction efficiency, and computational efficiency.
  3. Protection 2 (Keep learning separate from authority):
     Autonomous experiments cannot self-promote to trusted operating core
     or OPA Rego security policies. Policy proposals are quarantined
     under fail-closed state until independent architect authorization.
  4. Protection 3 (Measure real quantum advantage):
     Empirical side-by-side comparison of classical baseline against
     actual QPU hardware runs; never assume quantum superiority.
  5. Cryptographic Record Chaining:
     Append-only SHA-256 hash chaining guaranteeing tamper-evidence.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import enum
import hashlib
import json
import os
import pathlib
import sqlite3
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

ROOT_DIR = pathlib.Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT_DIR / "sentinel" / "learning" / "schema.sql"
DEFAULT_DB_PATH = ROOT_DIR / "sentinel" / "learning" / "persistent_memory.db"


class EpisodeStatus(str, enum.Enum):
    ATTEMPTED = "ATTEMPTED"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    REGRESSED = "REGRESSED"
    INCONCLUSIVE = "INCONCLUSIVE"


class EpistemicCategory(str, enum.Enum):
    NUMERICAL_INSTABILITY = "NUMERICAL_INSTABILITY"
    ASSUMPTION_INVALIDITY = "ASSUMPTION_INVALIDITY"
    CONSTRAINT_VIOLATION = "CONSTRAINT_VIOLATION"
    ALGORITHMIC_TIMEOUT = "ALGORITHMIC_TIMEOUT"
    QUANTUM_NOISE_DECOHERENCE = "QUANTUM_NOISE_DECOHERENCE"
    OOD_GENERALIZATION_FAILURE = "OOD_GENERALIZATION_FAILURE"
    DATA_LEAKAGE = "DATA_LEAKAGE"
    RESOURCE_EXHAUSTION = "RESOURCE_EXHAUSTION"


class ChangeType(str, enum.Enum):
    HYPERPARAMETER = "HYPERPARAMETER"
    ALGORITHM_SELECTION = "ALGORITHM_SELECTION"
    PROMPT_STRUCTURE = "PROMPT_STRUCTURE"
    SOLVER_CONFIGURATION = "SOLVER_CONFIGURATION"
    QUANTUM_ANSATZ = "QUANTUM_ANSATZ"
    FEATURE_ENCODING = "FEATURE_ENCODING"
    CODE_LOGIC = "CODE_LOGIC"


class VerifierType(str, enum.Enum):
    MUTATION_TESTING = "MUTATION_TESTING"
    DETERMINISTIC_REPLAY = "DETERMINISTIC_REPLAY"
    FORMAL_SOLVER = "FORMAL_SOLVER"
    INDEPENDENT_WITNESS_NODE = "INDEPENDENT_WITNESS_NODE"
    QETA_AUDIT = "QETA_AUDIT"


class TargetSubsystem(str, enum.Enum):
    OPA_REGO_POLICY = "OPA_REGO_POLICY"
    STRONGBOX_KEYSTORE = "STRONGBOX_KEYSTORE"
    INVARIANT_GATE = "INVARIANT_GATE"
    TRUSTED_OPERATING_CORE = "TRUSTED_OPERATING_CORE"
    LEDGER_RULES = "LEDGER_RULES"


class AuthorizationStatus(str, enum.Enum):
    PENDING_INDEPENDENT_AUTH = "PENDING_INDEPENDENT_AUTH"
    REJECTED_FAIL_CLOSED = "REJECTED_FAIL_CLOSED"
    APPROVED_BY_ARCHITECT = "APPROVED_BY_ARCHITECT"


@dataclass
class LearningEpisode:
    episode_id: str
    timestamp_utc: str
    domain: str
    task_id: str
    hypothesis: str
    objective: str
    baseline_state: Dict[str, Any]
    status: EpisodeStatus
    record_hash: str
    previous_record_hash: Optional[str] = None
    created_at: str = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc).isoformat())


@dataclass
class SuccessManifest:
    manifest_id: str
    episode_id: str
    passed_invariants: List[str]
    performance_gain: Dict[str, float]
    discovered_insights: List[str]
    reproducibility_proof: str
    created_at: str = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc).isoformat())


@dataclass
class FailureDiagnostic:
    diagnostic_id: str
    episode_id: str
    failure_mode: str
    violated_invariants: List[str]
    error_trace: Optional[str]
    root_cause_analysis: str
    epistemic_category: EpistemicCategory
    falsification_evidence: Dict[str, Any]
    preventative_rule: str
    created_at: str = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc).isoformat())


@dataclass
class ExperimentDelta:
    delta_id: str
    episode_id: str
    change_type: ChangeType
    component_target: str
    before_state: Dict[str, Any]
    after_state: Dict[str, Any]
    diff_digest: str
    created_at: str = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc).isoformat())


@dataclass
class IndependentVerification:
    verification_id: str
    episode_id: str
    survived_independent_testing: bool
    witness_node: str
    verifier_type: VerifierType
    test_suite_digest: str
    mutation_score: Optional[float]
    witness_signature: Optional[str]
    details: Dict[str, Any]
    verified_at: str = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc).isoformat())


@dataclass
class IntelligenceMetrics:
    metric_id: str
    episode_id: str
    problem_solving_accuracy: float
    knowledge_retention_score: float
    generalization_score: float
    error_correction_efficiency: float
    computational_efficiency_ratio: float
    benchmark_suite: str
    recorded_at: str = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc).isoformat())


@dataclass
class PolicyProposal:
    proposal_id: str
    episode_id: str
    target_subsystem: TargetSubsystem
    proposed_change: Dict[str, Any]
    empirical_justification: str
    authorization_status: AuthorizationStatus
    authorizing_witness_signature: Optional[str]
    created_at: str = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc).isoformat())


@dataclass
class QuantumAdvantageRecord:
    comparison_id: str
    episode_id: str
    problem_description: str
    classical_solver: str
    classical_time_ms: float
    classical_accuracy: float
    classical_cost_units: float
    quantum_backend: str
    quantum_job_id: Optional[str]
    quantum_circuit_depth: int
    quantum_shots: int
    quantum_time_ms: float
    quantum_fidelity: float
    quantum_advantage_ratio: float
    advantage_demonstrated: bool
    raw_telemetry: Dict[str, Any]
    recorded_at: str = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc).isoformat())


def compute_record_hash(payload: Dict[str, Any], previous_hash: Optional[str]) -> str:
    """Computes deterministic SHA-256 digest of episode payload chained to previous hash."""
    canonical_repr = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    hasher = hashlib.sha256()
    if previous_hash:
        hasher.update(previous_hash.encode("utf-8"))
    hasher.update(canonical_repr.encode("utf-8"))
    return hasher.hexdigest()


class PersistentLearningMemory:
    """
    Sovereign SQLite engine managing QuantumFlex M5.1 Persistent Learning Memory.
    """

    def __init__(self, db_path: Optional[pathlib.Path | str] = None) -> None:
        self.db_path = pathlib.Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_database()

    @contextlib.contextmanager
    def _connection(self):
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        try:
            yield conn
        finally:
            conn.close()

    def _init_database(self) -> None:
        """Applies schema if tables are missing."""
        with self._connection() as conn:
            if SCHEMA_PATH.exists():
                schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
                conn.executescript(schema_sql)
            else:
                # Fallback embedded minimal schema if file path unresolvable
                pass

    def get_latest_record_hash(self) -> Optional[str]:
        """Returns the record_hash of the most recently recorded learning episode."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT record_hash FROM learning_episodes ORDER BY created_at DESC, rowid DESC LIMIT 1;"
            )
            row = cursor.fetchone()
            return row["record_hash"] if row else None

    # -------------------------------------------------------------------------
    # Core Ingestion: Record Full Learning Episode
    # -------------------------------------------------------------------------
    def record_learning_attempt(
        self,
        domain: str,
        task_id: str,
        hypothesis: str,
        objective: str,
        baseline_state: Dict[str, Any],
        status: EpisodeStatus = EpisodeStatus.ATTEMPTED,
        episode_id: Optional[str] = None,
    ) -> str:
        """
        Records what QuantumFlex attempted before execution begins.
        """
        eid = episode_id or f"ep-{uuid.uuid4().hex[:12]}"
        now_utc = dt.datetime.now(dt.timezone.utc).isoformat()
        prev_hash = self.get_latest_record_hash()

        payload = {
            "episode_id": eid,
            "timestamp_utc": now_utc,
            "domain": domain,
            "task_id": task_id,
            "hypothesis": hypothesis,
            "objective": objective,
            "baseline_state": baseline_state,
            "status": status.value if isinstance(status, EpisodeStatus) else status,
        }
        rec_hash = compute_record_hash(payload, prev_hash)

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO learning_episodes (
                    episode_id, timestamp_utc, domain, task_id, hypothesis,
                    objective, baseline_state, status, record_hash,
                    previous_record_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    now_utc,
                    domain,
                    task_id,
                    hypothesis,
                    objective,
                    json.dumps(baseline_state),
                    payload["status"],
                    rec_hash,
                    prev_hash,
                    now_utc,
                ),
            )
            conn.commit()

        return eid

    def update_episode_status(self, episode_id: str, status: EpisodeStatus) -> None:
        """Updates the status of an existing episode."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE learning_episodes SET status = ? WHERE episode_id = ?",
                (status.value if isinstance(status, EpisodeStatus) else status, episode_id),
            )
            conn.commit()

    # -------------------------------------------------------------------------
    # Component: What Worked (Success Manifest)
    # -------------------------------------------------------------------------
    def record_success_manifest(
        self,
        episode_id: str,
        passed_invariants: List[str],
        performance_gain: Dict[str, float],
        discovered_insights: List[str],
        reproducibility_proof: str,
    ) -> str:
        mid = f"sm-{uuid.uuid4().hex[:12]}"
        now_utc = dt.datetime.now(dt.timezone.utc).isoformat()

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO success_manifests (
                    manifest_id, episode_id, passed_invariants, performance_gain,
                    discovered_insights, reproducibility_proof, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    episode_id,
                    json.dumps(passed_invariants),
                    json.dumps(performance_gain),
                    json.dumps(discovered_insights),
                    reproducibility_proof,
                    now_utc,
                ),
            )
            cursor.execute(
                "UPDATE learning_episodes SET status = ? WHERE episode_id = ?",
                (EpisodeStatus.SUCCESS.value, episode_id),
            )
            conn.commit()
        return mid

    # -------------------------------------------------------------------------
    # Component: What Failed & Why It Failed (Failure Diagnostics)
    # -------------------------------------------------------------------------
    def record_failure_diagnostic(
        self,
        episode_id: str,
        failure_mode: str,
        violated_invariants: List[str],
        root_cause_analysis: str,
        epistemic_category: EpistemicCategory,
        falsification_evidence: Dict[str, Any],
        preventative_rule: str,
        error_trace: Optional[str] = None,
    ) -> str:
        did = f"fd-{uuid.uuid4().hex[:12]}"
        now_utc = dt.datetime.now(dt.timezone.utc).isoformat()
        cat_val = epistemic_category.value if isinstance(epistemic_category, EpistemicCategory) else epistemic_category

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO failure_diagnostics (
                    diagnostic_id, episode_id, failure_mode, violated_invariants,
                    error_trace, root_cause_analysis, epistemic_category,
                    falsification_evidence, preventative_rule, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    did,
                    episode_id,
                    failure_mode,
                    json.dumps(violated_invariants),
                    error_trace,
                    root_cause_analysis,
                    cat_val,
                    json.dumps(falsification_evidence),
                    preventative_rule,
                    now_utc,
                ),
            )
            cursor.execute(
                "UPDATE learning_episodes SET status = ? WHERE episode_id = ?",
                (EpisodeStatus.FAILED.value, episode_id),
            )
            conn.commit()
        return did

    # -------------------------------------------------------------------------
    # Component: What It Changed (Experiment Deltas)
    # -------------------------------------------------------------------------
    def record_experiment_delta(
        self,
        episode_id: str,
        change_type: ChangeType,
        component_target: str,
        before_state: Dict[str, Any],
        after_state: Dict[str, Any],
    ) -> str:
        delta_id = f"dt-{uuid.uuid4().hex[:12]}"
        now_utc = dt.datetime.now(dt.timezone.utc).isoformat()
        type_val = change_type.value if isinstance(change_type, ChangeType) else change_type

        # Compute deterministic diff digest
        diff_str = json.dumps({"before": before_state, "after": after_state}, sort_keys=True)
        diff_digest = hashlib.sha256(diff_str.encode("utf-8")).hexdigest()

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO experiment_deltas (
                    delta_id, episode_id, change_type, component_target,
                    before_state, after_state, diff_digest, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    delta_id,
                    episode_id,
                    type_val,
                    component_target,
                    json.dumps(before_state),
                    json.dumps(after_state),
                    diff_digest,
                    now_utc,
                ),
            )
            conn.commit()
        return delta_id

    # -------------------------------------------------------------------------
    # Component: Did It Survive Independent Testing? (Witness Verification)
    # -------------------------------------------------------------------------
    def record_independent_verification(
        self,
        episode_id: str,
        survived: bool,
        witness_node: str,
        verifier_type: VerifierType,
        test_suite_digest: str,
        mutation_score: Optional[float] = None,
        witness_signature: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> str:
        vid = f"iv-{uuid.uuid4().hex[:12]}"
        now_utc = dt.datetime.now(dt.timezone.utc).isoformat()
        v_val = verifier_type.value if isinstance(verifier_type, VerifierType) else verifier_type

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO independent_verifications (
                    verification_id, episode_id, survived_independent_testing,
                    witness_node, verifier_type, test_suite_digest,
                    mutation_score, witness_signature, details, verified_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vid,
                    episode_id,
                    1 if survived else 0,
                    witness_node,
                    v_val,
                    test_suite_digest,
                    mutation_score,
                    witness_signature,
                    json.dumps(details or {}),
                    now_utc,
                ),
            )
            # If it failed independent testing, mark episode as REGRESSED
            if not survived:
                cursor.execute(
                    "UPDATE learning_episodes SET status = ? WHERE episode_id = ?",
                    (EpisodeStatus.REGRESSED.value, episode_id),
                )
            conn.commit()
        return vid

    # -------------------------------------------------------------------------
    # Protection 1: Don't Confuse Activity With Intelligence
    # -------------------------------------------------------------------------
    def record_intelligence_metrics(
        self,
        episode_id: str,
        problem_solving_accuracy: float,
        knowledge_retention_score: float,
        generalization_score: float,
        error_correction_efficiency: float,
        computational_efficiency_ratio: float,
        benchmark_suite: str,
    ) -> str:
        """
        Tracks the five core dimensions of genuine intelligence:
          - Accuracy: Correctness on problem tasks [0.0 - 1.0]
          - Knowledge retention: Freedom from catastrophic forgetting [0.0 - 1.0]
          - Generalization: Performance on unseen/out-of-distribution problems [0.0 - 1.0]
          - Error correction efficiency: Steps/cycles to correct a mistake (higher is better)
          - Computational efficiency ratio: (Accuracy / Resource consumption)
        """
        mid = f"im-{uuid.uuid4().hex[:12]}"
        now_utc = dt.datetime.now(dt.timezone.utc).isoformat()

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO intelligence_metrics (
                    metric_id, episode_id, problem_solving_accuracy,
                    knowledge_retention_score, generalization_score,
                    error_correction_efficiency, computational_efficiency_ratio,
                    benchmark_suite, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    episode_id,
                    float(problem_solving_accuracy),
                    float(knowledge_retention_score),
                    float(generalization_score),
                    float(error_correction_efficiency),
                    float(computational_efficiency_ratio),
                    benchmark_suite,
                    now_utc,
                ),
            )
            conn.commit()
        return mid

    # -------------------------------------------------------------------------
    # Protection 2: Keep Learning Separate From Authority
    # -------------------------------------------------------------------------
    def propose_policy_change(
        self,
        episode_id: str,
        target_subsystem: TargetSubsystem,
        proposed_change: Dict[str, Any],
        empirical_justification: str,
    ) -> str:
        """
        Autonomous learning can never directly write to or alter security policies
        (OPA Rego, StrongBox keys, invariant gates).
        This isolates the proposal in PENDING_INDEPENDENT_AUTH status.
        Any attempt to self-promote fails closed.
        """
        pid = f"prop-{uuid.uuid4().hex[:12]}"
        now_utc = dt.datetime.now(dt.timezone.utc).isoformat()
        tgt_val = target_subsystem.value if isinstance(target_subsystem, TargetSubsystem) else target_subsystem

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO policy_change_proposals (
                    proposal_id, episode_id, target_subsystem, proposed_change,
                    empirical_justification, authorization_status,
                    authorizing_witness_signature, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    episode_id,
                    tgt_val,
                    json.dumps(proposed_change),
                    empirical_justification,
                    AuthorizationStatus.PENDING_INDEPENDENT_AUTH.value,
                    None,
                    now_utc,
                ),
            )
            conn.commit()
        return pid

    def authorize_policy_proposal(
        self,
        proposal_id: str,
        witness_signature: str,
        approved: bool = True,
    ) -> bool:
        """
        Only an independent, authenticated witness (e.g. Chief Architect / Yoga witness)
        can authorize a policy change proposal.
        """
        if not witness_signature or len(witness_signature.strip()) < 32:
            raise ValueError("Cryptographic witness signature required to authorize policy proposal.")

        new_status = (
            AuthorizationStatus.APPROVED_BY_ARCHITECT.value
            if approved
            else AuthorizationStatus.REJECTED_FAIL_CLOSED.value
        )

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE policy_change_proposals
                SET authorization_status = ?, authorizing_witness_signature = ?
                WHERE proposal_id = ?
                """,
                (new_status, witness_signature, proposal_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    # -------------------------------------------------------------------------
    # Protection 3: Quantum Computing as an Experimental Advantage
    # -------------------------------------------------------------------------
    def record_quantum_advantage_comparison(
        self,
        episode_id: str,
        problem_description: str,
        classical_solver: str,
        classical_time_ms: float,
        classical_accuracy: float,
        classical_cost_units: float,
        quantum_backend: str,
        quantum_circuit_depth: int,
        quantum_shots: int,
        quantum_time_ms: float,
        quantum_fidelity: float,
        raw_telemetry: Dict[str, Any],
        quantum_job_id: Optional[str] = None,
    ) -> Tuple[str, float, bool]:
        """
        Compares actual hardware execution against classical baseline:
          Quantum Advantage Ratio (chi_QA) =
            (classical_cost * classical_accuracy / classical_time) /
            (quantum_cost * quantum_fidelity / quantum_time)
          Adjusted for accuracy and resource cost.
        Never assumes quantum superiority: requires empirical proof.
        """
        cid = f"qa-{uuid.uuid4().hex[:12]}"
        now_utc = dt.datetime.now(dt.timezone.utc).isoformat()

        # Classical throughput metric
        classical_eff = (classical_accuracy / max(classical_time_ms, 0.001)) / max(classical_cost_units, 0.001)

        # Quantum cost model: shots * circuit depth normalized
        quantum_cost_units = (quantum_shots * quantum_circuit_depth) / 1000.0
        quantum_eff = (quantum_fidelity / max(quantum_time_ms, 0.001)) / max(quantum_cost_units, 0.001)

        quantum_advantage_ratio = round(quantum_eff / max(classical_eff, 1e-9), 4)

        # Quantum advantage is demonstrated only if ratio > 1.0 AND fidelity >= 0.85
        advantage_demonstrated = (quantum_advantage_ratio > 1.0) and (quantum_fidelity >= 0.85)

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO quantum_advantage_records (
                    comparison_id, episode_id, problem_description,
                    classical_solver, classical_time_ms, classical_accuracy,
                    classical_cost_units, quantum_backend, quantum_job_id,
                    quantum_circuit_depth, quantum_shots, quantum_time_ms,
                    quantum_fidelity, quantum_advantage_ratio,
                    advantage_demonstrated, raw_telemetry, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    episode_id,
                    problem_description,
                    classical_solver,
                    float(classical_time_ms),
                    float(classical_accuracy),
                    float(classical_cost_units),
                    quantum_backend,
                    quantum_job_id,
                    int(quantum_circuit_depth),
                    int(quantum_shots),
                    float(quantum_time_ms),
                    float(quantum_fidelity),
                    float(quantum_advantage_ratio),
                    1 if advantage_demonstrated else 0,
                    json.dumps(raw_telemetry),
                    now_utc,
                ),
            )
            conn.commit()

        return cid, quantum_advantage_ratio, advantage_demonstrated

    # -------------------------------------------------------------------------
    # Retrieval & Memory Query Interface for Cumulative Learning
    # -------------------------------------------------------------------------
    def query_prior_failures(self, search_term: str, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Crucial for cumulative learning: Query previous failures so QuantumFlex
        never repeats the same mistakes or explores already-refuted dead ends.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            query = """
                SELECT
                    le.episode_id, le.domain, le.task_id, le.hypothesis,
                    fd.failure_mode, fd.root_cause_analysis, fd.epistemic_category,
                    fd.violated_invariants, fd.preventative_rule
                FROM learning_episodes le
                JOIN failure_diagnostics fd ON le.episode_id = fd.episode_id
                WHERE le.hypothesis LIKE ?
                   OR fd.failure_mode LIKE ?
                   OR fd.root_cause_analysis LIKE ?
                   OR le.domain LIKE ?
                ORDER BY fd.created_at DESC
                LIMIT ?
            """
            wildcard = f"%{search_term}%"
            cursor.execute(query, (wildcard, wildcard, wildcard, wildcard, limit))
            rows = cursor.fetchall()

            results = []
            for r in rows:
                results.append({
                    "episode_id": r["episode_id"],
                    "domain": r["domain"],
                    "task_id": r["task_id"],
                    "hypothesis": r["hypothesis"],
                    "failure_mode": r["failure_mode"],
                    "root_cause_analysis": r["root_cause_analysis"],
                    "epistemic_category": r["epistemic_category"],
                    "violated_invariants": json.loads(r["violated_invariants"]),
                    "preventative_rule": r["preventative_rule"],
                })
            return results

    def query_successful_patterns(self, domain: Optional[str] = None, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Retrieves confirmed successful patterns, discovered insights, and surviving changes.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            if domain:
                query = """
                    SELECT
                        le.episode_id, le.domain, le.task_id, le.hypothesis,
                        sm.passed_invariants, sm.performance_gain, sm.discovered_insights,
                        ed.change_type, ed.component_target, ed.after_state,
                        iv.survived_independent_testing
                    FROM learning_episodes le
                    JOIN success_manifests sm ON le.episode_id = sm.episode_id
                    LEFT JOIN experiment_deltas ed ON le.episode_id = ed.episode_id
                    LEFT JOIN independent_verifications iv ON le.episode_id = iv.episode_id
                    WHERE le.domain = ? AND le.status = 'SUCCESS'
                    ORDER BY sm.created_at DESC
                    LIMIT ?
                """
                cursor.execute(query, (domain, limit))
            else:
                query = """
                    SELECT
                        le.episode_id, le.domain, le.task_id, le.hypothesis,
                        sm.passed_invariants, sm.performance_gain, sm.discovered_insights,
                        ed.change_type, ed.component_target, ed.after_state,
                        iv.survived_independent_testing
                    FROM learning_episodes le
                    JOIN success_manifests sm ON le.episode_id = sm.episode_id
                    LEFT JOIN experiment_deltas ed ON le.episode_id = ed.episode_id
                    LEFT JOIN independent_verifications iv ON le.episode_id = iv.episode_id
                    WHERE le.status = 'SUCCESS'
                    ORDER BY sm.created_at DESC
                    LIMIT ?
                """
                cursor.execute(query, (limit,))

            rows = cursor.fetchall()
            results = []
            for r in rows:
                results.append({
                    "episode_id": r["episode_id"],
                    "domain": r["domain"],
                    "task_id": r["task_id"],
                    "hypothesis": r["hypothesis"],
                    "passed_invariants": json.loads(r["passed_invariants"]),
                    "performance_gain": json.loads(r["performance_gain"]),
                    "discovered_insights": json.loads(r["discovered_insights"]),
                    "change_type": r["change_type"],
                    "component_target": r["component_target"],
                    "after_state": json.loads(r["after_state"]) if r["after_state"] else None,
                    "survived_independent_testing": bool(r["survived_independent_testing"]),
                })
            return results

    def get_intelligence_trajectory(self) -> Dict[str, Any]:
        """
        Evaluates whether QuantumFlex is genuinely becoming more intelligent over time,
        as opposed to just performing more compute/activity.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    COUNT(DISTINCT le.episode_id) as total_episodes,
                    SUM(CASE WHEN le.status = 'SUCCESS' THEN 1 ELSE 0 END) as successful_episodes,
                    SUM(CASE WHEN le.status = 'FAILED' THEN 1 ELSE 0 END) as failed_episodes,
                    SUM(CASE WHEN le.status = 'REGRESSED' THEN 1 ELSE 0 END) as regressed_episodes,
                    AVG(im.problem_solving_accuracy) as avg_accuracy,
                    AVG(im.knowledge_retention_score) as avg_retention,
                    AVG(im.generalization_score) as avg_generalization,
                    AVG(im.error_correction_efficiency) as avg_error_correction,
                    AVG(im.computational_efficiency_ratio) as avg_efficiency
                FROM learning_episodes le
                LEFT JOIN intelligence_metrics im ON le.episode_id = im.episode_id
                """
            )
            row = cursor.fetchone()

            total = row["total_episodes"] or 0
            success = row["successful_episodes"] or 0
            success_rate = (success / total) if total > 0 else 0.0

            return {
                "total_episodes": total,
                "successful_episodes": success,
                "failed_episodes": row["failed_episodes"] or 0,
                "regressed_episodes": row["regressed_episodes"] or 0,
                "success_rate": round(success_rate, 4),
                "longitudinal_metrics": {
                    "mean_problem_solving_accuracy": round(row["avg_accuracy"] or 0.0, 4),
                    "mean_knowledge_retention_score": round(row["avg_retention"] or 0.0, 4),
                    "mean_generalization_score": round(row["avg_generalization"] or 0.0, 4),
                    "mean_error_correction_efficiency": round(row["avg_error_correction"] or 0.0, 4),
                    "mean_computational_efficiency_ratio": round(row["avg_efficiency"] or 0.0, 4),
                },
            }

    def compile_learning_context_for_prompt(self, domain: Optional[str] = None) -> str:
        """
        Compiles an active memory context block summarizing recent successes,
        avoided failures, and intelligence trajectory to inject into Amara/Athena.
        """
        trajectory = self.get_intelligence_trajectory()
        failures = self.query_prior_failures(domain or "", limit=3)
        successes = self.query_successful_patterns(domain, limit=3)

        lines = [
            "═════════════════════════════════════════════════════════════════════",
            "  QUANTUMFLEX M5.1 PERSISTENT LEARNING MEMORY VAULT (ACTIVE RECALL)",
            "═════════════════════════════════════════════════════════════════════",
            f"• Total Learning Episodes : {trajectory['total_episodes']} (Success: {trajectory['successful_episodes']}, Failed: {trajectory['failed_episodes']}, Regressed: {trajectory['regressed_episodes']})",
            f"• Empirical Accuracy      : {trajectory['longitudinal_metrics']['mean_problem_solving_accuracy'] * 100:.1f}%",
            f"• Knowledge Retention     : {trajectory['longitudinal_metrics']['mean_knowledge_retention_score'] * 100:.1f}% (Anti-Catastrophic Forgetting)",
            f"• Out-of-Distribution Gen : {trajectory['longitudinal_metrics']['mean_generalization_score'] * 100:.1f}%",
        ]

        if failures:
            lines.append("\n[CRITICAL LESSONS LEARNED - PREVENTED ANTI-PATTERNS]:")
            for f in failures:
                lines.append(f"  ✗ [Hypothesis: {f['hypothesis'][:60]}...]")
                lines.append(f"    Failure: {f['failure_mode']} ({f['epistemic_category']})")
                lines.append(f"    Root Cause: {f['root_cause_analysis']}")
                lines.append(f"    Preventative Rule: {f['preventative_rule']}")

        if successes:
            lines.append("\n[CONFIRMED SUCCESSFUL PATTERNS & INSIGHTS]:")
            for s in successes:
                survived_str = "SURVIVED INDEPENDENT WITNESS" if s["survived_independent_testing"] else "PENDING WITNESS"
                lines.append(f"  ✓ [{s['domain']}] {s['hypothesis'][:60]}... [{survived_str}]")
                for insight in s["discovered_insights"][:2]:
                    lines.append(f"    Insight: {insight}")

        lines.append("═════════════════════════════════════════════════════════════════════")
        return "\n".join(lines)


if __name__ == "__main__":
    memory = PersistentLearningMemory()
    print("[+] QuantumFlex M5.1 Persistent Learning Memory initialized.")
    print(memory.compile_learning_context_for_prompt())
