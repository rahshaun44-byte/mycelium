-- ═════════════════════════════════════════════════════════════════════
--   QUANTUM FLEX: M5.1 PERSISTENT LEARNING MEMORY SCHEMA
-- ═════════════════════════════════════════════════════════════════════
-- Implements cumulative experimental memory for autonomous intelligence:
--   1. What it attempted (Hypothesis, Problem, Baseline)
--   2. What worked (Passed invariants, Improvements, Solutions)
--   3. What failed (Failure modes, Violations, Error traces)
--   4. Why it failed (Root cause analysis, Epistemic category)
--   5. What it changed (Parameter/code/solver deltas)
--   6. Whether improvement survived independent testing (Witness/QETA)
--   7. Intelligence metrics (Accuracy, Retention, Generalization, Efficiency)
--   8. Authority separation (Policy proposals quarantined from core)
--   9. Quantum experimental advantage (Classical baseline vs Real QPU)
-- ═════════════════════════════════════════════════════════════════════

PRAGMA foreign_keys = ON;

-- 1. Learning Episodes: The primary experimental attempt record
CREATE TABLE IF NOT EXISTS learning_episodes (
    episode_id TEXT PRIMARY KEY,
    timestamp_utc TEXT NOT NULL,
    domain TEXT NOT NULL,
    task_id TEXT NOT NULL,
    hypothesis TEXT NOT NULL,
    objective TEXT NOT NULL,
    baseline_state JSON NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('ATTEMPTED', 'SUCCESS', 'FAILED', 'REGRESSED', 'INCONCLUSIVE')),
    record_hash TEXT NOT NULL,
    previous_record_hash TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_episodes_domain ON learning_episodes(domain);
CREATE INDEX IF NOT EXISTS idx_episodes_status ON learning_episodes(status);
CREATE INDEX IF NOT EXISTS idx_episodes_task ON learning_episodes(task_id);

-- 2. Success Manifest: What worked and validated improvements
CREATE TABLE IF NOT EXISTS success_manifests (
    manifest_id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    passed_invariants JSON NOT NULL,
    performance_gain JSON NOT NULL,
    discovered_insights JSON NOT NULL,
    reproducibility_proof TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (episode_id) REFERENCES learning_episodes(episode_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_success_episode ON success_manifests(episode_id);

-- 3. Failure Diagnostics: What failed and why it failed
CREATE TABLE IF NOT EXISTS failure_diagnostics (
    diagnostic_id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    failure_mode TEXT NOT NULL,
    violated_invariants JSON NOT NULL,
    error_trace TEXT,
    root_cause_analysis TEXT NOT NULL,
    epistemic_category TEXT NOT NULL CHECK(epistemic_category IN (
        'NUMERICAL_INSTABILITY',
        'ASSUMPTION_INVALIDITY',
        'CONSTRAINT_VIOLATION',
        'ALGORITHMIC_TIMEOUT',
        'QUANTUM_NOISE_DECOHERENCE',
        'OOD_GENERALIZATION_FAILURE',
        'DATA_LEAKAGE',
        'RESOURCE_EXHAUSTION'
    )),
    falsification_evidence JSON NOT NULL,
    preventative_rule TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (episode_id) REFERENCES learning_episodes(episode_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_failure_episode ON failure_diagnostics(episode_id);
CREATE INDEX IF NOT EXISTS idx_failure_category ON failure_diagnostics(epistemic_category);

-- 4. Experiment Deltas: What it changed between iterations
CREATE TABLE IF NOT EXISTS experiment_deltas (
    delta_id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    change_type TEXT NOT NULL CHECK(change_type IN (
        'HYPERPARAMETER',
        'ALGORITHM_SELECTION',
        'PROMPT_STRUCTURE',
        'SOLVER_CONFIGURATION',
        'QUANTUM_ANSATZ',
        'FEATURE_ENCODING',
        'CODE_LOGIC'
    )),
    component_target TEXT NOT NULL,
    before_state JSON NOT NULL,
    after_state JSON NOT NULL,
    diff_digest TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (episode_id) REFERENCES learning_episodes(episode_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_deltas_episode ON experiment_deltas(episode_id);

-- 5. Independent Verification: Did the improvement survive independent testing?
CREATE TABLE IF NOT EXISTS independent_verifications (
    verification_id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    survived_independent_testing INTEGER NOT NULL CHECK(survived_independent_testing IN (0, 1)),
    witness_node TEXT NOT NULL,
    verifier_type TEXT NOT NULL CHECK(verifier_type IN (
        'MUTATION_TESTING',
        'DETERMINISTIC_REPLAY',
        'FORMAL_SOLVER',
        'INDEPENDENT_WITNESS_NODE',
        'QETA_AUDIT'
    )),
    test_suite_digest TEXT NOT NULL,
    mutation_score REAL,
    witness_signature TEXT,
    details JSON NOT NULL,
    verified_at TEXT NOT NULL,
    FOREIGN KEY (episode_id) REFERENCES learning_episodes(episode_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_indep_verif_episode ON independent_verifications(episode_id);
CREATE INDEX IF NOT EXISTS idx_indep_verif_survived ON independent_verifications(survived_independent_testing);

-- 6. Intelligence Metrics: Protection 1 (Don't confuse activity with intelligence)
CREATE TABLE IF NOT EXISTS intelligence_metrics (
    metric_id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    problem_solving_accuracy REAL NOT NULL,
    knowledge_retention_score REAL NOT NULL,
    generalization_score REAL NOT NULL,
    error_correction_efficiency REAL NOT NULL,
    computational_efficiency_ratio REAL NOT NULL,
    benchmark_suite TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (episode_id) REFERENCES learning_episodes(episode_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_intel_metrics_episode ON intelligence_metrics(episode_id);

-- 7. Policy Proposals: Protection 2 (Keep learning separate from authority)
CREATE TABLE IF NOT EXISTS policy_change_proposals (
    proposal_id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    target_subsystem TEXT NOT NULL CHECK(target_subsystem IN (
        'OPA_REGO_POLICY',
        'STRONGBOX_KEYSTORE',
        'INVARIANT_GATE',
        'TRUSTED_OPERATING_CORE',
        'LEDGER_RULES'
    )),
    proposed_change JSON NOT NULL,
    empirical_justification TEXT NOT NULL,
    authorization_status TEXT NOT NULL CHECK(authorization_status IN (
        'PENDING_INDEPENDENT_AUTH',
        'REJECTED_FAIL_CLOSED',
        'APPROVED_BY_ARCHITECT'
    )),
    authorizing_witness_signature TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (episode_id) REFERENCES learning_episodes(episode_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_policy_proposals_status ON policy_change_proposals(authorization_status);

-- 8. Quantum Advantage Baselines: Protection 3 (Measure real quantum advantage)
CREATE TABLE IF NOT EXISTS quantum_advantage_records (
    comparison_id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    problem_description TEXT NOT NULL,
    classical_solver TEXT NOT NULL,
    classical_time_ms REAL NOT NULL,
    classical_accuracy REAL NOT NULL,
    classical_cost_units REAL NOT NULL,
    quantum_backend TEXT NOT NULL,
    quantum_job_id TEXT,
    quantum_circuit_depth INTEGER NOT NULL,
    quantum_shots INTEGER NOT NULL,
    quantum_time_ms REAL NOT NULL,
    quantum_fidelity REAL NOT NULL,
    quantum_advantage_ratio REAL NOT NULL,
    advantage_demonstrated INTEGER NOT NULL CHECK(advantage_demonstrated IN (0, 1)),
    raw_telemetry JSON NOT NULL,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (episode_id) REFERENCES learning_episodes(episode_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_qa_episode ON quantum_advantage_records(episode_id);
CREATE INDEX IF NOT EXISTS idx_qa_demonstrated ON quantum_advantage_records(advantage_demonstrated);
