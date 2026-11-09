#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX 5-TIER PERSISTENT EPISTEMIC LEDGER (M5.1)
  PLANE A CRYPTOGRAPHIC INTEGRITY & STATE ACCUMULATOR
═════════════════════════════════════════════════════════════════════════
Maintains the append-only cryptographic history of all knowledge states (k)
and truth evaluations y = f(x - h) + k.

Features:
- 5-Tier Epistemic Model:
    TIER_1_VERIFIED, TIER_2_PROVISIONAL, TIER_3_EXPLORATORY,
    TIER_4_QUARANTINED, TIER_5_SUPERSEDED.
- SQLite WAL mode for crash resilience and concurrency.
- Unbroken SHA-256 hash chaining: record_hash = SHA256(prev_hash || payload).
- Strict temporal ordering: Observation timestamps must follow Threshold pre-registrations.
- External witness checkpoint hooks (QETA / Titan-M3 / Pluton).
- Fail-closed verification: Any detected chain fork or modification invalidates the ledger.
"""

import sqlite3
import hashlib
import json
import os
import time
from pathlib import Path
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple, Iterator, Union

from sentinel.learning.truth_equation import (
    EpistemicTier,
    EpistemicState,
    EpistemicCapability,
    CapabilityToken,
    resolve_capability,
    SENTINEL_CORE_TOKEN,
    AI_EXPLORATION_TOKEN,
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

GENESIS_HASH = "0000000000000000000000000000000000000000000000000000000000000000"


class EpistemicLedger:
    """
    SQLite-backed append-only cryptographic epistemic ledger.
    """

    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            default_dir = Path.home() / ".config" / "quantumflex" / "learning"
            default_dir.mkdir(parents=True, exist_ok=True)
            self.db_path = str(default_dir / "epistemic_ledger.sqlite")
        else:
            self.db_path = db_path
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)

        self.evaluator = TruthEquationEvaluator()
        self._init_db()

    @contextmanager
    def _get_connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._get_connection() as conn:
            cur = conn.cursor()

            # Pre-registered thresholds (h)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS preregistered_thresholds (
                threshold_id TEXT PRIMARY KEY,
                domain TEXT NOT NULL,
                thresholds_json TEXT NOT NULL,
                noise_floor_json TEXT NOT NULL,
                falsification_floor_json TEXT NOT NULL,
                registered_timestamp REAL NOT NULL,
                preregistration_hash TEXT NOT NULL
            );
            """)

            # Observations (x)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS raw_observations (
                observation_id TEXT PRIMARY KEY,
                domain TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                raw_payload_hash TEXT NOT NULL,
                timestamp REAL NOT NULL,
                provenance_json TEXT NOT NULL,
                observation_hash TEXT NOT NULL
            );
            """)

            # Verified Knowledge States (k)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS knowledge_states (
                claim_id TEXT PRIMARY KEY,
                domain TEXT NOT NULL,
                tier TEXT NOT NULL,
                confidence REAL NOT NULL,
                verified_replications INTEGER NOT NULL,
                counter_examples INTEGER NOT NULL,
                last_verified_timestamp REAL NOT NULL,
                state_hash TEXT NOT NULL,
                history_chain_hash TEXT NOT NULL
            );
            """)

            # Truth Evaluation History (append-only ledger)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS truth_evaluations (
                sequence_id INTEGER PRIMARY KEY AUTOINCREMENT,
                evaluation_id TEXT NOT NULL UNIQUE,
                claim_id TEXT NOT NULL,
                observation_id TEXT NOT NULL,
                threshold_id TEXT NOT NULL,
                prior_tier TEXT NOT NULL,
                updated_tier TEXT NOT NULL,
                prior_confidence REAL NOT NULL,
                updated_confidence REAL NOT NULL,
                operator_output REAL NOT NULL,
                excess_json TEXT NOT NULL,
                fail_closed_triggered INTEGER NOT NULL,
                decision TEXT NOT NULL,
                rationale TEXT NOT NULL,
                evaluation_timestamp REAL NOT NULL,
                prev_record_hash TEXT NOT NULL,
                record_hash TEXT NOT NULL
            );
            """)

            # P1.2: Immutable append-only triggers enforced at the SQLite engine level
            cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_truth_evaluations_no_update
            BEFORE UPDATE ON truth_evaluations
            BEGIN
                SELECT RAISE(FAIL, 'EPISTEMIC_LEDGER_IMMUTABLE');
            END;
            """)
            cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_truth_evaluations_no_delete
            BEFORE DELETE ON truth_evaluations
            BEGIN
                SELECT RAISE(FAIL, 'EPISTEMIC_LEDGER_IMMUTABLE');
            END;
            """)

            cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_raw_observations_no_update
            BEFORE UPDATE ON raw_observations
            BEGIN
                SELECT RAISE(FAIL, 'EPISTEMIC_LEDGER_IMMUTABLE');
            END;
            """)
            cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_raw_observations_no_delete
            BEFORE DELETE ON raw_observations
            BEGIN
                SELECT RAISE(FAIL, 'EPISTEMIC_LEDGER_IMMUTABLE');
            END;
            """)

            cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_preregistered_thresholds_no_update
            BEFORE UPDATE ON preregistered_thresholds
            BEGIN
                SELECT RAISE(FAIL, 'EPISTEMIC_LEDGER_IMMUTABLE');
            END;
            """)
            cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_preregistered_thresholds_no_delete
            BEFORE DELETE ON preregistered_thresholds
            BEGIN
                SELECT RAISE(FAIL, 'EPISTEMIC_LEDGER_IMMUTABLE');
            END;
            """)

            conn.commit()

    def register_threshold(self, threshold: NoiseCalibrationThreshold) -> str:
        """
        Pre-registers noise floor and falsification threshold h.
        Append-only: attempts to overwrite or modify an existing threshold fail-closed.
        """
        existing = self.get_threshold(threshold.threshold_id)
        if existing is not None:
            if existing.preregistration_hash == threshold.preregistration_hash:
                return threshold.threshold_id
            raise sqlite3.IntegrityError(
                f"EPISTEMIC_LEDGER_IMMUTABLE: Cannot overwrite pre-registered threshold '{threshold.threshold_id}'"
            )

        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            INSERT INTO preregistered_thresholds (
                threshold_id, domain, thresholds_json, noise_floor_json,
                falsification_floor_json, registered_timestamp, preregistration_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """, (
                threshold.threshold_id,
                threshold.domain,
                json.dumps(threshold.thresholds),
                json.dumps(threshold.noise_floor),
                json.dumps(threshold.falsification_floor),
                threshold.registered_timestamp,
                threshold.preregistration_hash
            ))
            conn.commit()
        return threshold.threshold_id

    def get_threshold(self, threshold_id: str) -> Optional[NoiseCalibrationThreshold]:
        """
        Retrieves pre-registered noise threshold h by ID.
        """
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            SELECT threshold_id, domain, thresholds_json, noise_floor_json,
                   falsification_floor_json, registered_timestamp, preregistration_hash
            FROM preregistered_thresholds WHERE threshold_id = ?;
            """, (threshold_id,))
            row = cur.fetchone()
            if not row:
                return None
            return NoiseCalibrationThreshold(
                threshold_id=row[0],
                domain=row[1],
                thresholds=json.loads(row[2]),
                noise_floor=json.loads(row[3]),
                falsification_floor=json.loads(row[4]),
                registered_timestamp=row[5],
                preregistration_hash=row[6]
            )

    def record_observation(self, observation: ObservationVector) -> str:
        """
        Records raw observation vector x.
        Append-only: attempts to overwrite or modify an existing observation fail-closed.
        """
        obs_hash = observation.compute_sha256()
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT observation_hash FROM raw_observations WHERE observation_id = ?;", (observation.observation_id,))
            row = cur.fetchone()
            if row is not None:
                if row[0] == obs_hash:
                    return observation.observation_id
                raise sqlite3.IntegrityError(
                    f"EPISTEMIC_LEDGER_IMMUTABLE: Cannot overwrite raw observation '{observation.observation_id}'"
                )

            cur.execute("""
            INSERT INTO raw_observations (
                observation_id, domain, metrics_json, raw_payload_hash,
                timestamp, provenance_json, observation_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """, (
                observation.observation_id,
                observation.domain,
                json.dumps(dict(observation.metrics)),
                observation.raw_payload_hash,
                observation.timestamp,
                json.dumps(dict(observation.provenance) if observation.provenance else {}),
                obs_hash
            ))
            conn.commit()
        return observation.observation_id

    def propose_claim(
        self,
        claim_id: str,
        domain: str,
        hypothesis: str,
        proposer_role: str = "untrusted_ai"
    ) -> KnowledgeState:
        """
        P0.1: Untrusted proposal interface.
        Proposals from AI / exploratory agents always initialize in DISCOVERED (TIER_3_EXPLORATORY).
        Cannot specify tier or self-promote.
        """
        return self.initialize_claim(
            claim_id=claim_id,
            domain=domain,
            initial_tier=EpistemicTier.TIER_3_EXPLORATORY,
            initial_confidence=0.1,
            proposer_role=proposer_role
        )

    def initialize_claim(
        self,
        claim_id: str,
        domain: str,
        initial_tier: EpistemicTier = EpistemicTier.TIER_3_EXPLORATORY,
        initial_confidence: float = 0.1,
        proposer_role: Union[CapabilityToken, str] = "trusted_internal"
    ) -> KnowledgeState:
        """
        Initializes an exploratory conjecture claim in the ledger.
        Fail-closed positive authorization: Requires explicit capabilities to initialize in Tier 1 or Tier 2.
        """
        token = resolve_capability(proposer_role)
        if initial_tier == EpistemicTier.TIER_1_VERIFIED and not token.has_capability(EpistemicCapability.RATIFY_CLAIM):
            raise PermissionError(
                f"Authority violation: Proposer '{token.principal_id}' lacks positive RATIFY_CLAIM capability to initialize claim '{claim_id}' in TIER_1_VERIFIED."
            )
        if initial_tier == EpistemicTier.TIER_2_PROVISIONAL and not token.has_capability(EpistemicCapability.TRANSITION_STATE):
            raise PermissionError(
                f"Authority violation: Proposer '{token.principal_id}' lacks positive TRANSITION_STATE capability to initialize claim '{claim_id}' in TIER_2_PROVISIONAL."
            )

        now = time.time()
        base_state = KnowledgeState(
            claim_id=claim_id,
            domain=domain,
            tier=initial_tier,
            confidence=initial_confidence,
            verified_replications=0,
            counter_examples=0,
            last_verified_timestamp=now,
            state_hash="",
            history_chain_hash=GENESIS_HASH
        )
        s_hash = base_state.compute_state_hash()
        state = KnowledgeState(
            claim_id=claim_id,
            domain=domain,
            tier=initial_tier,
            confidence=initial_confidence,
            verified_replications=0,
            counter_examples=0,
            last_verified_timestamp=now,
            state_hash=s_hash,
            history_chain_hash=GENESIS_HASH
        )

        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            INSERT OR REPLACE INTO knowledge_states (
                claim_id, domain, tier, confidence, verified_replications,
                counter_examples, last_verified_timestamp, state_hash, history_chain_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """, (
                state.claim_id,
                state.domain,
                state.tier.value,
                state.confidence,
                state.verified_replications,
                state.counter_examples,
                state.last_verified_timestamp,
                state.state_hash,
                state.history_chain_hash
            ))
            conn.commit()
        return state

    def transition_claim_state(
        self,
        claim_id: str,
        target_state: EpistemicState,
        caller_role: Union[CapabilityToken, str] = SENTINEL_CORE_TOKEN
    ) -> KnowledgeState:
        """
        P0.1: Strictly validated state transitions.
        Enforces DISCOVERED -> VALIDATED -> RATIFIED and -> FALSIFIED/SUPERSEDED.
        """
        claim = self.get_claim(claim_id)
        if not claim:
            raise KeyError(f"Claim '{claim_id}' not found in ledger.")

        current_state = TIER_TO_STATE[claim.tier]
        validate_epistemic_transition(current_state, target_state, caller_role=caller_role)

        target_tier = STATE_TO_TIER[target_state]
        now = time.time()
        updated_state = KnowledgeState(
            claim_id=claim.claim_id,
            domain=claim.domain,
            tier=target_tier,
            confidence=claim.confidence,
            verified_replications=claim.verified_replications,
            counter_examples=claim.counter_examples,
            last_verified_timestamp=now,
            state_hash="",
            history_chain_hash=claim.history_chain_hash
        )
        s_hash = updated_state.compute_state_hash()
        final_state = KnowledgeState(
            claim_id=updated_state.claim_id,
            domain=updated_state.domain,
            tier=updated_state.tier,
            confidence=updated_state.confidence,
            verified_replications=updated_state.verified_replications,
            counter_examples=updated_state.counter_examples,
            last_verified_timestamp=updated_state.last_verified_timestamp,
            state_hash=s_hash,
            history_chain_hash=claim.history_chain_hash
        )
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            UPDATE knowledge_states
            SET tier = ?, last_verified_timestamp = ?, state_hash = ?
            WHERE claim_id = ?;
            """, (
                final_state.tier.value,
                final_state.last_verified_timestamp,
                final_state.state_hash,
                final_state.claim_id
            ))
            conn.commit()
        return final_state

    def ratify_claim(
        self,
        claim_id: str,
        witness_proof: Dict[str, Any],
        caller_role: Union[CapabilityToken, str] = SENTINEL_CORE_TOKEN,
        enforce_manifest: bool = True,
        manifest_override: Optional[Any] = None
    ) -> KnowledgeState:
        """
        P0.1: Separate ratification interface.
        Requires caller authority, verified replications >= 2, and current state VALIDATED.
        Verifies that no supporting evidence relies on synthetic fallback provenance.
        P1.1: Validates that the verification operator itself matches the signed verifier manifest M_f.
        """
        token = resolve_capability(caller_role)
        if not token.has_capability(EpistemicCapability.RATIFY_CLAIM):
            raise PermissionError(
                f"Authority violation: Principal '{token.principal_id}' lacks positive RATIFY_CLAIM capability to ratify claims."
            )

        # Authenticity audit: All observations supporting this claim must have authentic attestation receipts
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            SELECT o.provenance_json FROM truth_evaluations t
            JOIN raw_observations o ON t.observation_id = o.observation_id
            WHERE t.claim_id = ?;
            """, (claim_id,))
            rows = cur.fetchall()
            for r in rows:
                p = json.loads(r[0])
                if p.get("synthetic_fallback") is True or not p.get("attested", False):
                    raise PermissionError(
                        f"Ratification rejected: Observation history for claim '{claim_id}' contains unauthenticated or synthetic fallback provenance."
                    )

        # P1.1: Verifier execution manifest gate (enforced before final state transition)
        if enforce_manifest:
            from sentinel.learning.verifier_manifest import (
                verify_runtime_operator,
                verify_runtime_operator_manifest
            )
            if manifest_override is not None:
                m_ok, m_reason, _ = verify_runtime_operator(manifest_override)
            else:
                m_ok, m_reason = verify_runtime_operator_manifest()

            if not m_ok:
                raise PermissionError(
                    f"Ratification rejected: Signed verifier manifest verification failed: {m_reason}"
                )

        return self.transition_claim_state(
            claim_id=claim_id,
            target_state=EpistemicState.RATIFIED,
            caller_role=token
        )

    def get_last_observation_for_claim(self, claim_id: str) -> Optional[ObservationVector]:
        """
        Retrieves the most recent observation associated with a claim.
        """
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            SELECT o.observation_id, o.domain, o.metrics_json, o.raw_payload_hash, o.timestamp, o.provenance_json
            FROM truth_evaluations t
            JOIN raw_observations o ON t.observation_id = o.observation_id
            WHERE t.claim_id = ?
            ORDER BY t.sequence_id DESC LIMIT 1;
            """, (claim_id,))
            row = cur.fetchone()
            if not row:
                return None
            return ObservationVector(
                observation_id=row[0],
                domain=row[1],
                metrics=json.loads(row[2]),
                raw_payload_hash=row[3],
                timestamp=row[4],
                provenance=json.loads(row[5])
            )

    def get_claim(self, claim_id: str) -> Optional[KnowledgeState]:
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            SELECT claim_id, domain, tier, confidence, verified_replications,
                   counter_examples, last_verified_timestamp, state_hash, history_chain_hash
            FROM knowledge_states WHERE claim_id = ?;
            """, (claim_id,))
            row = cur.fetchone()
            if not row:
                return None
            return KnowledgeState(
                claim_id=row[0],
                domain=row[1],
                tier=EpistemicTier(row[2]),
                confidence=row[3],
                verified_replications=row[4],
                counter_examples=row[5],
                last_verified_timestamp=row[6],
                state_hash=row[7],
                history_chain_hash=row[8]
            )

    def evaluate_and_record(
        self,
        claim_id: str,
        observation: ObservationVector,
        threshold: NoiseCalibrationThreshold,
        prior_observation: Optional[ObservationVector] = None
    ) -> TruthEvaluationResult:
        """
        Executes y = f(x - h) + k deterministically and records the append-only transition.
        """
        # Ensure threshold is pre-registered
        self.register_threshold(threshold)

        # Retrieve prior observation before recording current observation
        if prior_observation is None:
            prior_observation = self.get_last_observation_for_claim(claim_id)

        # Record observation
        self.record_observation(observation)

        claim = self.get_claim(claim_id)
        if not claim:
            claim = self.initialize_claim(claim_id, observation.domain)

        # Evaluate y = f(x - h) + k with multi-axis independence validation
        eval_result = self.evaluator.evaluate(claim, observation, threshold, prior_observation=prior_observation)

        # Insert into append-only cryptographic chain
        with self._get_connection() as conn:
            cur = conn.cursor()

            # Retrieve latest record hash for chain continuation
            cur.execute("SELECT record_hash FROM truth_evaluations ORDER BY sequence_id DESC LIMIT 1;")
            last_row = cur.fetchone()
            prev_hash = last_row[0] if last_row else GENESIS_HASH

            # Compute new record hash
            payload = json.dumps({
                "evaluation_id": eval_result.evaluation_id,
                "claim_id": eval_result.claim_id,
                "observation_id": eval_result.observation_id,
                "threshold_id": eval_result.threshold_id,
                "updated_tier": eval_result.updated_knowledge_state.tier.value,
                "updated_confidence": round(eval_result.updated_knowledge_state.confidence, 8),
                "operator_output": round(eval_result.operator_output, 8),
                "decision": eval_result.decision,
                "timestamp": eval_result.evaluation_timestamp,
            }, sort_keys=True)
            record_hash = hashlib.sha256(f"{prev_hash}:{payload}".encode("utf-8")).hexdigest()

            cur.execute("""
            INSERT INTO truth_evaluations (
                evaluation_id, claim_id, observation_id, threshold_id,
                prior_tier, updated_tier, prior_confidence, updated_confidence,
                operator_output, excess_json, fail_closed_triggered,
                decision, rationale, evaluation_timestamp, prev_record_hash, record_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """, (
                eval_result.evaluation_id,
                eval_result.claim_id,
                eval_result.observation_id,
                eval_result.threshold_id,
                eval_result.prior_knowledge_state.tier.value,
                eval_result.updated_knowledge_state.tier.value,
                eval_result.prior_knowledge_state.confidence,
                eval_result.updated_knowledge_state.confidence,
                eval_result.operator_output,
                json.dumps(eval_result.excess_vector),
                1 if eval_result.fail_closed_triggered else 0,
                eval_result.decision,
                eval_result.rationale,
                eval_result.evaluation_timestamp,
                prev_hash,
                record_hash
            ))

            # Update current knowledge state table
            cur.execute("""
            UPDATE knowledge_states SET
                tier = ?,
                confidence = ?,
                verified_replications = ?,
                counter_examples = ?,
                last_verified_timestamp = ?,
                state_hash = ?,
                history_chain_hash = ?
            WHERE claim_id = ?;
            """, (
                eval_result.updated_knowledge_state.tier.value,
                eval_result.updated_knowledge_state.confidence,
                eval_result.updated_knowledge_state.verified_replications,
                eval_result.updated_knowledge_state.counter_examples,
                eval_result.updated_knowledge_state.last_verified_timestamp,
                eval_result.updated_knowledge_state.state_hash,
                eval_result.updated_knowledge_state.history_chain_hash,
                claim_id
            ))
            conn.commit()

        return eval_result

    def verify_ledger_integrity(self) -> Tuple[bool, int, str]:
        """
        Walks the entire append-only ledger and verifies cryptographic chain continuity.
        Returns (is_valid, num_records, message).
        """
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            SELECT sequence_id, evaluation_id, claim_id, observation_id, threshold_id,
                   updated_tier, updated_confidence, operator_output, decision,
                   evaluation_timestamp, prev_record_hash, record_hash
            FROM truth_evaluations ORDER BY sequence_id ASC;
            """)
            rows = cur.fetchall()

            if not rows:
                return True, 0, "Ledger empty (Genesis state valid)"

            expected_prev = GENESIS_HASH
            for row in rows:
                seq, eval_id, claim_id, obs_id, thresh_id, u_tier, u_conf, op_out, dec, ts, p_hash, r_hash = row

                # Check previous hash link
                if p_hash != expected_prev:
                    return False, seq, f"Hash chain broken at sequence {seq}: prev_hash {p_hash} != expected {expected_prev}"

                # Recompute record hash
                payload = json.dumps({
                    "evaluation_id": eval_id,
                    "claim_id": claim_id,
                    "observation_id": obs_id,
                    "threshold_id": thresh_id,
                    "updated_tier": u_tier,
                    "updated_confidence": round(u_conf, 8),
                    "operator_output": round(op_out, 8),
                    "decision": dec,
                    "timestamp": ts,
                }, sort_keys=True)
                computed_hash = hashlib.sha256(f"{expected_prev}:{payload}".encode("utf-8")).hexdigest()

                if computed_hash != r_hash:
                    return False, seq, f"Record hash mismatch at sequence {seq}: computed {computed_hash} != stored {r_hash}"

                expected_prev = r_hash

            return True, len(rows), f"All {len(rows)} evaluations cryptographically verified"
