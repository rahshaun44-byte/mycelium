#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX CONTINUOUS INTELLIGENCE & TRUTH ENGINE (QFCLE)
  PLANE A DETERMINISTIC TRUTH EQUATION: y = f(x - h) + k
═════════════════════════════════════════════════════════════════════════
Formally grounds the fundamental invariant:
    y = f(x - h) + k

Where:
  x: Raw experimental observation vector (untrusted measurements, model outputs, metrics).
  h: Pre-registered noise floor, calibration offset, and falsification threshold.
  f: Bounded fail-closed verification operator. If (x - h) <= 0, f(x - h) = 0.
  k: Baseline verified knowledge state (K_t).
  y: Updated verified knowledge state (K_{t+1}).

Piecewise-linear special case:
  K_{t+1} = K_t + alpha * max(0, x_t - h_t^+) - beta * max(0, h_t^- - x_t)

Five-Pillar Separation of Powers:
  1. Sentinel: Enforces policy admission.
  2. AI (in QIAL): Generates hypotheses and explores (zero execution authority).
  3. Evidence System (this module): Computes y = f(x - h) + k deterministically.
  4. Persistent Memory: Epistemic ledger (5 tiers) stores verified state.
  5. Hardware Trust: Pluton TPM 2.0 + Titan-M3 StrongBox + QETA prevent rollback.

Invariant:
  Golden Ratio (phi = (1 + sqrt(5)) / 2) is strictly quarantined as an
  experimental optimization hypothesis (Kiefer golden section search),
  and is NEVER incorporated into the core truth equation.
"""

from dataclasses import dataclass, field, asdict
from enum import Enum
import hashlib
import json
import time
from typing import Any, Dict, List, Optional, Tuple, Callable


class EpistemicTier(str, Enum):
    """
    Five-tier epistemic classification for all knowledge items.
    """
    TIER_1_VERIFIED = "TIER_1_VERIFIED"         # Empirically / mathematically proven, N >= 2 replications, hardware witnessed
    TIER_2_PROVISIONAL = "TIER_2_PROVISIONAL"   # Verified x - h > 0, awaiting independent replication
    TIER_3_EXPLORATORY = "TIER_3_EXPLORATORY"   # Conjectured in QIAL, unverified
    TIER_4_QUARANTINED = "TIER_4_QUARANTINED"   # Anomaly / counter-example observed (x - h <= 0), under forensic review
    TIER_5_SUPERSEDED = "TIER_5_SUPERSEDED"     # Disproved by N >= 2 confirmed counter-examples or formal refutation


@dataclass(frozen=True)
class ObservationVector:
    """
    x: Raw observation vector from experiment, model execution, or hardware telemetry.
    """
    observation_id: str
    domain: str
    metrics: Dict[str, float]
    raw_payload_hash: str
    timestamp: float = field(default_factory=time.time)
    provenance: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def compute_sha256(self) -> str:
        serialized = json.dumps({
            "observation_id": self.observation_id,
            "domain": self.domain,
            "metrics": {k: round(v, 8) for k, v in sorted(self.metrics.items())},
            "raw_payload_hash": self.raw_payload_hash,
            "timestamp": self.timestamp,
        }, sort_keys=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class NoiseCalibrationThreshold:
    """
    h: Pre-registered noise floor, calibration offset, and falsification threshold.
    MUST be registered prior to observing x to prevent post-hoc boundary shifts (p-hacking).
    """
    threshold_id: str
    domain: str
    thresholds: Dict[str, float]               # Required minimum bar for objective metrics (higher is better)
    noise_floor: Dict[str, float]              # Ambient instrumental / statistical noise
    falsification_floor: Dict[str, float]      # Point below which claim is actively falsified
    registered_timestamp: float = field(default_factory=time.time)
    constraints_max: Dict[str, float] = field(default_factory=dict)  # Upper-bound ceiling constraints (lower is better, e.g. faults <= 0)
    preregistration_hash: str = ""

    def __post_init__(self):
        if not self.preregistration_hash:
            computed = self.compute_registration_hash()
            object.__setattr__(self, "preregistration_hash", computed)

    def compute_registration_hash(self) -> str:
        serialized = json.dumps({
            "threshold_id": self.threshold_id,
            "domain": self.domain,
            "thresholds": {k: round(v, 8) for k, v in sorted(self.thresholds.items())},
            "noise_floor": {k: round(v, 8) for k, v in sorted(self.noise_floor.items())},
            "falsification_floor": {k: round(v, 8) for k, v in sorted(self.falsification_floor.items())},
            "constraints_max": {k: round(v, 8) for k, v in sorted(self.constraints_max.items())},
            "registered_timestamp": self.registered_timestamp,
        }, sort_keys=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class KnowledgeState:
    """
    k: Current verified knowledge baseline (K_t).
    """
    claim_id: str
    domain: str
    tier: EpistemicTier
    confidence: float                          # [0.0, 1.0]
    verified_replications: int                 # Count of independent replications
    counter_examples: int                      # Count of reproducible counter-examples
    last_verified_timestamp: float
    state_hash: str = ""
    history_chain_hash: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["tier"] = self.tier.value
        return d

    def compute_state_hash(self) -> str:
        serialized = json.dumps({
            "claim_id": self.claim_id,
            "domain": self.domain,
            "tier": self.tier.value,
            "confidence": round(self.confidence, 8),
            "verified_replications": self.verified_replications,
            "counter_examples": self.counter_examples,
            "last_verified_timestamp": self.last_verified_timestamp,
            "history_chain_hash": self.history_chain_hash,
        }, sort_keys=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class TruthEvaluationResult:
    """
    y: Result of evaluating y = f(x - h) + k.
    """
    evaluation_id: str
    claim_id: str
    observation_id: str
    threshold_id: str
    prior_knowledge_state: KnowledgeState       # k = K_t
    updated_knowledge_state: KnowledgeState     # y = K_{t+1}
    excess_vector: Dict[str, float]            # (x - h)
    operator_output: float                     # f(x - h)
    fail_closed_triggered: bool                # True if (x - h) <= 0
    decision: str                              # "ACCEPTED_REPLICATION", "PROMOTED_TIER", "QUARANTINED", "SUPERSEDED", "UNCHANGED"
    rationale: str
    evaluation_timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "evaluation_id": self.evaluation_id,
            "claim_id": self.claim_id,
            "observation_id": self.observation_id,
            "threshold_id": self.threshold_id,
            "prior_knowledge_state": self.prior_knowledge_state.to_dict(),
            "updated_knowledge_state": self.updated_knowledge_state.to_dict(),
            "excess_vector": self.excess_vector,
            "operator_output": self.operator_output,
            "fail_closed_triggered": self.fail_closed_triggered,
            "decision": self.decision,
            "rationale": self.rationale,
            "evaluation_timestamp": self.evaluation_timestamp,
        }


class TruthEquationEvaluator:
    """
    Deterministic Plane A evaluator for y = f(x - h) + k.
    
    Invariants:
    1. If x - h <= 0 for any mandatory criterion, f(x - h) = 0.
    2. Promotion to TIER_1 requires N >= 2 independent verified replications.
    3. Counter-example (x - falsification_floor < 0) immediately moves claim to TIER_4 (QUARANTINED).
    4. Demotion of TIER_1 to TIER_5 (SUPERSEDED) requires >= 2 independent reproducible counter-examples
       to protect against single-event physical glitches.
    5. Golden Ratio (phi) is strictly prohibited from participating in this evaluation.
    """

    DEFAULT_ALPHA = 0.15   # Epistemic learning rate for positive evidence
    DEFAULT_BETA = 0.50    # Penalization rate for negative evidence (asymmetric strictness)

    def __init__(
        self,
        alpha: float = DEFAULT_ALPHA,
        beta: float = DEFAULT_BETA,
        max_delta: float = 0.25
    ):
        self.alpha = float(alpha)
        self.beta = float(beta)
        self.max_delta = float(max_delta)

    def compute_excess(
        self,
        observation: ObservationVector,
        threshold: NoiseCalibrationThreshold
    ) -> Dict[str, float]:
        """
        Computes (x - h) across all pre-registered metrics.
        Positive values indicate margin above target + noise floor.
        """
        excess = {}
        for metric, target_floor in threshold.thresholds.items():
            obs_val = observation.metrics.get(metric, 0.0)
            noise = threshold.noise_floor.get(metric, 0.0)
            effective_floor = target_floor + noise
            excess[metric] = obs_val - effective_floor
        return excess

    def evaluate_operator(
        self,
        excess: Dict[str, float],
        falsified_keys: List[str],
        constraint_violations: List[str]
    ) -> Tuple[float, bool]:
        """
        Computes bounded operator f(x - h):
          If any mandatory metric fails or falsified_keys/constraint_violations is non-empty:
            returns (negative_penalty or 0.0, True)
          If all metrics exceed threshold (x - h > 0) and constraints pass:
            returns (min(max_delta, alpha * avg_excess), False)
        """
        if falsified_keys:
            # Severe failure below falsification floor
            penalty = -self.beta * max(1.0, len(falsified_keys))
            return penalty, True

        if constraint_violations:
            # Ceiling constraint exceeded (e.g. execution faults > 0)
            return 0.0, True

        # Check for fail-closed condition on objective metrics: all must exceed zero
        min_excess = min(excess.values()) if excess else -1.0
        if min_excess <= 0.0:
            # Fail-closed: did not clear noise/threshold floor
            return 0.0, True

        # Bounded positive gain
        avg_excess = sum(excess.values()) / max(1, len(excess))
        gain = min(self.max_delta, self.alpha * avg_excess)
        return gain, False

    def evaluate(
        self,
        claim: KnowledgeState,
        observation: ObservationVector,
        threshold: NoiseCalibrationThreshold,
        evaluation_id: Optional[str] = None
    ) -> TruthEvaluationResult:
        """
        Full evaluation of y = f(x - h) + k.
        """
        eval_id = evaluation_id or f"truth-eval-{hashlib.sha256(f'{claim.claim_id}:{observation.observation_id}:{time.time()}'.encode()).hexdigest()[:16]}"
        now = time.time()

        # Step 1: Pre-registration integrity check
        if observation.timestamp < threshold.registered_timestamp:
            raise ValueError(
                f"Temporal violation: Observation {observation.observation_id} timestamp "
                f"precedes threshold {threshold.threshold_id} registration! (Anti-p-hacking gate)"
            )

        # Step 2: Calculate innovation / excess (x - h)
        excess = self.compute_excess(observation, threshold)

        # Step 3: Check upper-bound ceiling constraints (e.g. execution_faults <= 0)
        constraint_violations = []
        for c_metric, max_val in threshold.constraints_max.items():
            obs_val = observation.metrics.get(c_metric, 0.0)
            if obs_val > max_val:
                constraint_violations.append(f"{c_metric}={obs_val} > {max_val}")

        # Step 4: Check for falsification violations (x < falsification_floor)
        falsified_keys = []
        for metric, f_floor in threshold.falsification_floor.items():
            obs_val = observation.metrics.get(metric, 0.0)
            if obs_val < f_floor:
                falsified_keys.append(metric)

        # Step 5: Evaluate bounded operator f(x - h)
        delta_k, fail_closed = self.evaluate_operator(excess, falsified_keys, constraint_violations)

        # Step 5: State transition logic
        prior_tier = claim.tier
        updated_replications = claim.verified_replications
        updated_counter_examples = claim.counter_examples
        decision = "UNCHANGED"
        rationale = ""

        if falsified_keys:
            # Active counter-example detected
            updated_counter_examples += 1
            new_conf = max(0.0, claim.confidence + delta_k)
            fail_closed = True

            if prior_tier == EpistemicTier.TIER_1_VERIFIED:
                # Quarantined immediately on first counter-example
                updated_tier = EpistemicTier.TIER_4_QUARANTINED
                decision = "QUARANTINED"
                rationale = (
                    f"Tier 1 claim encountered reproducible counter-example on metrics {falsified_keys}. "
                    f"Moved to TIER_4_QUARANTINED pending investigation."
                )
            elif prior_tier == EpistemicTier.TIER_4_QUARANTINED and updated_counter_examples >= 2:
                # Demote to superseded after N >= 2 independent counter-examples
                updated_tier = EpistemicTier.TIER_5_SUPERSEDED
                decision = "SUPERSEDED"
                rationale = (
                    f"Quarantined claim confirmed false by {updated_counter_examples} independent counter-examples. "
                    f"Permanently demoted to TIER_5_SUPERSEDED."
                )
            elif prior_tier in [EpistemicTier.TIER_2_PROVISIONAL, EpistemicTier.TIER_3_EXPLORATORY]:
                updated_tier = EpistemicTier.TIER_4_QUARANTINED
                decision = "QUARANTINED"
                rationale = f"Claim violated falsification floor on {falsified_keys}. Quarantined."
            else:
                updated_tier = prior_tier
                rationale = f"Counter-example noted. Tier remains {prior_tier.value}."

        elif fail_closed:
            # Observation failed to beat noise floor (x - h <= 0) or violated ceiling constraint
            delta_k = 0.0
            new_conf = claim.confidence
            updated_tier = prior_tier
            decision = "UNCHANGED"
            if constraint_violations:
                rationale = f"Fail-closed: ceiling constraint violated ({constraint_violations}). Baseline knowledge k untouched."
            else:
                rationale = (
                    f"Fail-closed: excess (x - h) <= 0 on one or more metrics ({excess}). "
                    f"Baseline knowledge k untouched."
                )

        else:
            # Positive verification (x - h > 0)
            updated_replications += 1
            new_conf = min(1.0, claim.confidence + delta_k)

            if prior_tier == EpistemicTier.TIER_3_EXPLORATORY:
                # Promoted from exploratory to provisional on first positive test
                updated_tier = EpistemicTier.TIER_2_PROVISIONAL
                decision = "PROMOTED_TIER"
                rationale = "Exploratory conjecture validated above noise floor. Promoted to TIER_2_PROVISIONAL."

            elif prior_tier == EpistemicTier.TIER_2_PROVISIONAL:
                if updated_replications >= 2:
                    # Promoted to Tier 1 on N >= 2 independent replications
                    updated_tier = EpistemicTier.TIER_1_VERIFIED
                    decision = "PROMOTED_TIER"
                    rationale = f"Provisional claim reached {updated_replications} independent replications. Promoted to TIER_1_VERIFIED."
                else:
                    updated_tier = EpistemicTier.TIER_2_PROVISIONAL
                    decision = "ACCEPTED_REPLICATION"
                    rationale = f"Replication {updated_replications} verified. Requires >= 2 for Tier 1."

            elif prior_tier == EpistemicTier.TIER_4_QUARANTINED:
                # Can be rehabilitated to Provisional if new clean verification passes
                updated_tier = EpistemicTier.TIER_2_PROVISIONAL
                decision = "REHABILITATED"
                rationale = "Quarantined claim verified above threshold in clean test. Rehabilitated to TIER_2_PROVISIONAL."

            else:
                updated_tier = prior_tier
                decision = "ACCEPTED_REPLICATION"
                rationale = f"Replication verified for {prior_tier.value}. Confidence reinforced."

        # Compute new state hash chaining from prior hash
        new_chain = hashlib.sha256(f"{claim.state_hash}:{observation.compute_sha256()}".encode()).hexdigest()
        updated_state = KnowledgeState(
            claim_id=claim.claim_id,
            domain=claim.domain,
            tier=updated_tier,
            confidence=new_conf,
            verified_replications=updated_replications,
            counter_examples=updated_counter_examples,
            last_verified_timestamp=now,
            state_hash="",
            history_chain_hash=new_chain
        )
        updated_state_hash = updated_state.compute_state_hash()
        updated_state = KnowledgeState(
            claim_id=updated_state.claim_id,
            domain=updated_state.domain,
            tier=updated_state.tier,
            confidence=updated_state.confidence,
            verified_replications=updated_state.verified_replications,
            counter_examples=updated_state.counter_examples,
            last_verified_timestamp=updated_state.last_verified_timestamp,
            state_hash=updated_state_hash,
            history_chain_hash=new_chain
        )

        return TruthEvaluationResult(
            evaluation_id=eval_id,
            claim_id=claim.claim_id,
            observation_id=observation.observation_id,
            threshold_id=threshold.threshold_id,
            prior_knowledge_state=claim,
            updated_knowledge_state=updated_state,
            excess_vector=excess,
            operator_output=delta_k,
            fail_closed_triggered=fail_closed,
            decision=decision,
            rationale=rationale,
            evaluation_timestamp=now
        )
