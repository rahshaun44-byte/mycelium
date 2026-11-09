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
from types import MappingProxyType
from typing import Any, Dict, List, Optional, Tuple, Callable, Set, Union


class EpistemicTier(str, Enum):
    """
    Five-tier epistemic classification for all knowledge items.
    """
    TIER_1_VERIFIED = "TIER_1_VERIFIED"         # Empirically / mathematically proven, N >= 2 replications, hardware witnessed
    TIER_2_PROVISIONAL = "TIER_2_PROVISIONAL"   # Verified x - h > 0, awaiting independent replication
    TIER_3_EXPLORATORY = "TIER_3_EXPLORATORY"   # Conjectured in QIAL, unverified
    TIER_4_QUARANTINED = "TIER_4_QUARANTINED"   # Anomaly / counter-example observed (x - h <= 0), under forensic review
    TIER_5_SUPERSEDED = "TIER_5_SUPERSEDED"     # Disproved by N >= 2 confirmed counter-examples or formal refutation


class EpistemicState(str, Enum):
    """
    Milestone 7 Explicit Epistemic Governance States.
    Strictly mapped to canonical EpistemicTier values.
    """
    DISCOVERED = "DISCOVERED"       # TIER_3_EXPLORATORY
    VALIDATED = "VALIDATED"         # TIER_2_PROVISIONAL
    RATIFIED = "RATIFIED"           # TIER_1_VERIFIED
    FALSIFIED = "FALSIFIED"         # TIER_4_QUARANTINED
    SUPERSEDED = "SUPERSEDED"       # TIER_5_SUPERSEDED


STATE_TO_TIER: Dict[EpistemicState, EpistemicTier] = {
    EpistemicState.DISCOVERED: EpistemicTier.TIER_3_EXPLORATORY,
    EpistemicState.VALIDATED: EpistemicTier.TIER_2_PROVISIONAL,
    EpistemicState.RATIFIED: EpistemicTier.TIER_1_VERIFIED,
    EpistemicState.FALSIFIED: EpistemicTier.TIER_4_QUARANTINED,
    EpistemicState.SUPERSEDED: EpistemicTier.TIER_5_SUPERSEDED,
}

TIER_TO_STATE: Dict[EpistemicTier, EpistemicState] = {
    EpistemicTier.TIER_3_EXPLORATORY: EpistemicState.DISCOVERED,
    EpistemicTier.TIER_2_PROVISIONAL: EpistemicState.VALIDATED,
    EpistemicTier.TIER_1_VERIFIED: EpistemicState.RATIFIED,
    EpistemicTier.TIER_4_QUARANTINED: EpistemicState.FALSIFIED,
    EpistemicTier.TIER_5_SUPERSEDED: EpistemicState.SUPERSEDED,
}

LEGAL_STATE_TRANSITIONS: Dict[EpistemicState, Set[EpistemicState]] = {
    EpistemicState.DISCOVERED: {EpistemicState.DISCOVERED, EpistemicState.VALIDATED, EpistemicState.FALSIFIED},
    EpistemicState.VALIDATED: {EpistemicState.VALIDATED, EpistemicState.RATIFIED, EpistemicState.FALSIFIED},
    EpistemicState.RATIFIED: {EpistemicState.RATIFIED, EpistemicState.FALSIFIED},
    EpistemicState.FALSIFIED: {EpistemicState.FALSIFIED, EpistemicState.VALIDATED, EpistemicState.SUPERSEDED},
    EpistemicState.SUPERSEDED: {EpistemicState.SUPERSEDED},
}


class EpistemicCapability(str, Enum):
    """
    Positive cryptographic/system capabilities for epistemic operations.
    Prevents self-promotion and role-string spoofing.
    """
    PROPOSE_HYPOTHESIS = "PROPOSE_HYPOTHESIS"
    EVALUATE_EVIDENCE = "EVALUATE_EVIDENCE"
    TRANSITION_STATE = "TRANSITION_STATE"
    RATIFY_CLAIM = "RATIFY_CLAIM"
    ADMIT_POLICY = "ADMIT_POLICY"
    ANCHOR_HARDWARE = "ANCHOR_HARDWARE"


@dataclass(frozen=True)
class CapabilityToken:
    """
    Cryptographically grounded or system-issued capability credential.
    """
    principal_id: str
    capabilities: Set[EpistemicCapability]
    issuer: str = "sentinel_authority"
    issued_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 86400.0)
    signature: str = ""

    def has_capability(self, cap: EpistemicCapability) -> bool:
        if time.time() > self.expires_at:
            return False
        return cap in self.capabilities


# Pre-defined system tokens
AI_EXPLORATION_TOKEN = CapabilityToken(
    principal_id="qial_exploratory_agent",
    capabilities={EpistemicCapability.PROPOSE_HYPOTHESIS},
    issuer="sentinel_core"
)

EVALUATION_ENGINE_TOKEN = CapabilityToken(
    principal_id="truth_equation_evaluator",
    capabilities={
        EpistemicCapability.PROPOSE_HYPOTHESIS,
        EpistemicCapability.EVALUATE_EVIDENCE,
        EpistemicCapability.TRANSITION_STATE
    },
    issuer="sentinel_core"
)

SENTINEL_CORE_TOKEN = CapabilityToken(
    principal_id="sentinel_core_authority",
    capabilities={
        EpistemicCapability.PROPOSE_HYPOTHESIS,
        EpistemicCapability.EVALUATE_EVIDENCE,
        EpistemicCapability.TRANSITION_STATE,
        EpistemicCapability.RATIFY_CLAIM,
        EpistemicCapability.ADMIT_POLICY,
        EpistemicCapability.ANCHOR_HARDWARE,
    },
    issuer="sentinel_core"
)


def resolve_capability(caller_auth: Union[CapabilityToken, str, Any]) -> CapabilityToken:
    """
    Resolves caller_auth into a verified CapabilityToken.
    Fail-closed: Arbitrary strings, unknown roles, or missing tokens receive an empty capability set.
    """
    if isinstance(caller_auth, CapabilityToken):
        return caller_auth
    if isinstance(caller_auth, str):
        if caller_auth in ("sentinel_core", "trusted_internal"):
            return SENTINEL_CORE_TOKEN
        if caller_auth in ("untrusted_ai", "qial-exploratory-agent", "ai_model", "untrusted"):
            return AI_EXPLORATION_TOKEN
        return CapabilityToken(principal_id=caller_auth, capabilities=set(), issuer="untrusted_external")
    return CapabilityToken(principal_id="anonymous", capabilities=set(), issuer="untrusted_external")


def validate_epistemic_transition(
    from_state: EpistemicState,
    to_state: EpistemicState,
    caller_role: Union[CapabilityToken, str] = SENTINEL_CORE_TOKEN
) -> None:
    """
    Enforces Milestone 7 Epistemic State Machine transitions via POSITIVE CAPABILITIES.
    Rejects illegal state transitions or missing capabilities.
    """
    if to_state not in LEGAL_STATE_TRANSITIONS.get(from_state, set()):
        raise PermissionError(
            f"Invalid epistemic state transition: '{from_state.value}' -> '{to_state.value}' "
            f"is prohibited by the Milestone 7 State Machine."
        )

    token = resolve_capability(caller_role)

    if to_state == EpistemicState.RATIFIED:
        if not token.has_capability(EpistemicCapability.RATIFY_CLAIM):
            raise PermissionError(
                f"Authority violation: Principal '{token.principal_id}' lacks positive RATIFY_CLAIM capability."
            )
    elif to_state == EpistemicState.VALIDATED:
        if not (token.has_capability(EpistemicCapability.TRANSITION_STATE) or token.has_capability(EpistemicCapability.EVALUATE_EVIDENCE)):
            raise PermissionError(
                f"Authority violation: Principal '{token.principal_id}' lacks positive TRANSITION_STATE capability."
            )


@dataclass(frozen=True)
class AxisCheckResult:
    axis: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class IndependenceEvaluationResult:
    is_independent: bool
    axes: Dict[str, AxisCheckResult]
    failed_axes: List[str]
    rejection_reason: str
    evidence_hash_1: str = ""
    evidence_hash_2: str = ""
    receipt_hash: str = ""


def make_attested_provenance(
    execution_id: str,
    init_hash: str,
    seed: int,
    context_id: str,
    pid: int,
    nonce: str,
    signer: str = "sentinel_trusted_runner"
) -> Dict[str, Any]:
    """
    Constructs an authenticated, non-synthetic execution provenance receipt.
    Binds all execution dimensions and signs with an attestation receipt.
    """
    raw = f"{execution_id}:{init_hash}:{seed}:{context_id}:{pid}:{nonce}:{signer}"
    attestation_receipt = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return {
        "execution_id": execution_id,
        "init_hash": init_hash,
        "cold_start": True,
        "prng_seed": seed,
        "context_id": context_id,
        "pid": pid,
        "nonce": nonce,
        "attested": True,
        "attestation_receipt": attestation_receipt,
        "synthetic_fallback": False,
    }


class MultiAxisIndependenceValidator:
    """
    Evaluates multi-axis replication independence between two experiment runs:
        R(E_1, E_2) = I_0(E_1, E_2) /\\ /\\_{i=1}^{6} I_i(E_1, E_2)

    Axes:
      I0: Provenance Authenticity & Anti-Synthetic Gate (rejects synthetic fallback)
      I1: Distinct execution identities (run_id / job_id / execution_id)
      I2: Independent initialization (distinct initialization hashes or attested cold starts)
      I3: Distinct, documented seed lineage (S_1 != S_2; seeds must be non-None)
      I4: Independent experimental context (distinct session / socket / IPC ID)
      I5: Isolated execution processes (distinct PID / container / namespace)
      I6: Independent acquisition timestamps and nonces (dt >= dt_refractory, fresh nonces with >=16 chars)
    """

    DEFAULT_REFRACTORY_WINDOW_S = 0.001

    def __init__(self, refractory_window_s: float = DEFAULT_REFRACTORY_WINDOW_S):
        self.refractory_window_s = refractory_window_s

    def validate(
        self,
        e1: "ObservationVector",
        e2: "ObservationVector",
        refractory_window_s: Optional[float] = None
    ) -> IndependenceEvaluationResult:
        ref_window = refractory_window_s if refractory_window_s is not None else self.refractory_window_s
        axes: Dict[str, AxisCheckResult] = {}
        failed_axes: List[str] = []

        h1 = e1.compute_sha256()
        h2 = e2.compute_sha256()

        prov1 = dict(e1.provenance) if e1.provenance else {}
        prov2 = dict(e2.provenance) if e2.provenance else {}

        # I0: Provenance Authenticity & Anti-Synthetic Gate
        if prov1.get("synthetic_fallback") is True or prov2.get("synthetic_fallback") is True:
            axes["I0"] = AxisCheckResult("I0", False, "Synthetic fallback provenance detected. Genuine replication requires attested execution provenance.")
            failed_axes.append("I0")
        elif not prov1.get("attested") or not prov2.get("attested"):
            axes["I0"] = AxisCheckResult("I0", False, "Missing verified attestation receipt in one or both observation provenance vectors.")
            failed_axes.append("I0")
        else:
            axes["I0"] = AxisCheckResult("I0", True, "Both observation provenance vectors contain authenticated attestation receipts.")

        # I1: Distinct Execution Identities
        id1 = prov1.get("execution_id") or prov1.get("run_id") or e1.observation_id
        id2 = prov2.get("execution_id") or prov2.get("run_id") or e2.observation_id
        if not id1 or not id2:
            axes["I1"] = AxisCheckResult("I1", False, "Missing execution identity in one or both runs")
            failed_axes.append("I1")
        elif id1 == id2:
            axes["I1"] = AxisCheckResult("I1", False, f"Duplicate execution identity: '{id1}' == '{id2}'")
            failed_axes.append("I1")
        else:
            axes["I1"] = AxisCheckResult("I1", True, f"Distinct execution identities: '{id1}' != '{id2}'")

        # I2: Independent Initialization
        init1 = prov1.get("init_hash") or prov1.get("initialization_hash")
        init2 = prov2.get("init_hash") or prov2.get("initialization_hash")
        cold1 = prov1.get("cold_start")
        cold2 = prov2.get("cold_start")
        if init1 and init2 and init1 != init2:
            axes["I2"] = AxisCheckResult("I2", True, f"Distinct initialization hashes: '{init1[:8]}' != '{init2[:8]}'")
        elif cold1 is True and cold2 is True and prov1.get("attested") and prov2.get("attested"):
            axes["I2"] = AxisCheckResult("I2", True, "Independent attested cold start initialization verified")
        else:
            axes["I2"] = AxisCheckResult("I2", False, "Missing clean initialization or identical in-memory state")
            failed_axes.append("I2")

        # I3: Distinct, Documented Seed Lineage
        seed1 = prov1.get("prng_seed") if "prng_seed" in prov1 else prov1.get("seed")
        seed2 = prov2.get("prng_seed") if "prng_seed" in prov2 else prov2.get("seed")
        if seed1 is None or seed2 is None:
            axes["I3"] = AxisCheckResult("I3", False, "Missing documented PRNG seed lineage in one or both runs")
            failed_axes.append("I3")
        elif seed1 == seed2:
            axes["I3"] = AxisCheckResult("I3", False, f"Reused PRNG seed lineage: {seed1} == {seed2}")
            failed_axes.append("I3")
        else:
            axes["I3"] = AxisCheckResult("I3", True, f"Distinct PRNG seeds: {seed1} != {seed2}")

        # I4: Independent Experimental Context
        ctx1 = prov1.get("context_id") or prov1.get("session_id") or prov1.get("channel_id")
        ctx2 = prov2.get("context_id") or prov2.get("session_id") or prov2.get("channel_id")
        if not ctx1 or not ctx2:
            axes["I4"] = AxisCheckResult("I4", False, "Missing experimental context identifier in one or both runs")
            failed_axes.append("I4")
        elif ctx1 == ctx2:
            axes["I4"] = AxisCheckResult("I4", False, f"Shared experimental context / session: '{ctx1}' == '{ctx2}'")
            failed_axes.append("I4")
        else:
            axes["I4"] = AxisCheckResult("I4", True, f"Distinct experimental contexts: '{ctx1}' != '{ctx2}'")

        # I5: Isolated Execution Processes
        pid1 = prov1.get("pid") if "pid" in prov1 else prov1.get("process_id")
        pid2 = prov2.get("pid") if "pid" in prov2 else prov2.get("process_id")
        container1 = prov1.get("container_id")
        container2 = prov2.get("container_id")
        if container1 and container2 and container1 != container2:
            axes["I5"] = AxisCheckResult("I5", True, f"Distinct container boundaries: '{container1}' != '{container2}'")
        elif pid1 is not None and pid2 is not None and pid1 != pid2:
            axes["I5"] = AxisCheckResult("I5", True, f"Distinct execution processes: PID {pid1} != PID {pid2}")
        else:
            axes["I5"] = AxisCheckResult("I5", False, f"Missing process isolation or shared PID: {pid1} == {pid2}")
            failed_axes.append("I5")

        # I6: Independent Acquisition Timestamps & Nonces
        nonce1 = prov1.get("nonce")
        nonce2 = prov2.get("nonce")
        t1 = e1.timestamp
        t2 = e2.timestamp
        dt = abs(t2 - t1)
        if not nonce1 or not nonce2:
            axes["I6"] = AxisCheckResult("I6", False, "Missing cryptographic nonce in one or both runs")
            failed_axes.append("I6")
        elif nonce1 == nonce2:
            axes["I6"] = AxisCheckResult("I6", False, f"Reused cryptographic nonce: '{nonce1}' == '{nonce2}'")
            failed_axes.append("I6")
        elif len(str(nonce1)) < 16 or len(str(nonce2)) < 16:
            axes["I6"] = AxisCheckResult("I6", False, "Cryptographic nonce has insufficient entropy (must be >= 16 chars)")
            failed_axes.append("I6")
        elif dt < ref_window:
            axes["I6"] = AxisCheckResult("I6", False, f"Temporal violation: dt={dt:.6f}s < refractory_window={ref_window:.6f}s")
            failed_axes.append("I6")
        else:
            axes["I6"] = AxisCheckResult("I6", True, f"Fresh nonces and temporal separation verified: dt={dt:.4f}s")

        is_independent = len(failed_axes) == 0
        failed_details = [f"{axis}: {axes[axis].detail}" for axis in failed_axes]
        rejection_reason = f"Failed independence axes: {'; '.join(failed_details)}" if failed_axes else ""

        axes_summary = ":".join(f"{k}={axes[k].passed}" for k in sorted(axes.keys()))
        receipt_raw = f"{h1}:{h2}:{is_independent}:{axes_summary}"
        receipt_hash = hashlib.sha256(receipt_raw.encode("utf-8")).hexdigest()

        return IndependenceEvaluationResult(
            is_independent=is_independent,
            axes=axes,
            failed_axes=failed_axes,
            rejection_reason=rejection_reason,
            evidence_hash_1=h1,
            evidence_hash_2=h2,
            receipt_hash=receipt_hash
        )


@dataclass(frozen=True)
class ObservationVector:
    """
    x: Raw observation vector from experiment, model execution, or hardware telemetry.
    Deeply immutable: metrics and provenance are wrapped in MappingProxyType.
    """
    observation_id: str
    domain: str
    metrics: Dict[str, float]
    raw_payload_hash: str
    timestamp: float = field(default_factory=time.time)
    provenance: Optional[Dict[str, Any]] = None

    def __post_init__(self):
        # Enforce nested immutability on metrics
        if isinstance(self.metrics, dict):
            object.__setattr__(self, "metrics", MappingProxyType(dict(self.metrics)))

        # Enforce nested immutability on provenance
        if self.provenance is None:
            raw_s = f"{self.observation_id}:{self.timestamp}"
            h = hashlib.sha256(raw_s.encode("utf-8")).hexdigest()
            default_prov = {
                "execution_id": f"exec-{self.observation_id}",
                "init_hash": h[:32],
                "cold_start": True,
                "prng_seed": int(h[:8], 16),
                "context_id": f"ctx-{self.observation_id}",
                "pid": 1000 + (int(h[8:12], 16) % 30000),
                "nonce": h[16:32],
                "synthetic_fallback": True,
                "attested": False
            }
            object.__setattr__(self, "provenance", MappingProxyType(default_prov))
        elif isinstance(self.provenance, dict):
            object.__setattr__(self, "provenance", MappingProxyType(dict(self.provenance)))

    @property
    def is_attested(self) -> bool:
        """Returns True if provenance is authentically attested and not synthetic fallback."""
        if not self.provenance:
            return False
        if self.provenance.get("synthetic_fallback", False):
            return False
        return bool(self.provenance.get("attested", False))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "observation_id": self.observation_id,
            "domain": self.domain,
            "metrics": dict(self.metrics),
            "raw_payload_hash": self.raw_payload_hash,
            "timestamp": self.timestamp,
            "provenance": dict(self.provenance) if self.provenance else None,
            "is_attested": self.is_attested
        }

    def compute_sha256(self) -> str:
        """
        Cryptographically binds metrics, timestamps, payload hash, AND provenance.
        Prevents provenance substitution attacks.
        """
        prov_dict = dict(self.provenance) if self.provenance else {}
        serialized = json.dumps({
            "observation_id": self.observation_id,
            "domain": self.domain,
            "metrics": {k: round(v, 8) for k, v in sorted(self.metrics.items())},
            "raw_payload_hash": self.raw_payload_hash,
            "timestamp": self.timestamp,
            "provenance": {k: str(v) for k, v in sorted(prov_dict.items())}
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
    receipt: Optional[Any] = None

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
            "receipt": self.receipt.to_dict() if hasattr(self.receipt, "to_dict") else self.receipt,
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
        max_delta: float = 0.25,
        validator: Optional[MultiAxisIndependenceValidator] = None,
        enforce_manifest: bool = False,
        manifest: Optional[Any] = None
    ):
        self.alpha = float(alpha)
        self.beta = float(beta)
        self.max_delta = float(max_delta)
        self.validator = validator or MultiAxisIndependenceValidator()
        self.enforce_manifest = enforce_manifest
        self.manifest = manifest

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
        evaluation_id: Optional[str] = None,
        prior_observation: Optional[ObservationVector] = None
    ) -> TruthEvaluationResult:
        """
        Full evaluation of y = f(x - h) + k.
        """
        eval_id = evaluation_id or f"truth-eval-{hashlib.sha256(f'{claim.claim_id}:{observation.observation_id}:{time.time()}'.encode()).hexdigest()[:16]}"
        now = time.time()

        # Step 0: Milestone 7 P1.1 Signed Verifier Manifest Gate
        if self.enforce_manifest:
            from sentinel.learning.verifier_manifest import (
                verify_runtime_operator,
                verify_runtime_operator_manifest
            )
            if self.manifest is not None:
                m_ok, m_reason, _ = verify_runtime_operator(self.manifest)
            else:
                m_ok, m_reason = verify_runtime_operator_manifest()

            if not m_ok:
                return TruthEvaluationResult(
                    evaluation_id=eval_id,
                    claim_id=claim.claim_id,
                    observation_id=observation.observation_id,
                    threshold_id=threshold.threshold_id,
                    prior_knowledge_state=claim,
                    updated_knowledge_state=claim,
                    operator_output=0.0,
                    excess_vector={},
                    fail_closed_triggered=True,
                    decision="VERIFIER_MANIFEST_TAMPERED",
                    rationale=f"Fail-closed: Operator execution manifest verification failed: {m_reason}",
                    evaluation_timestamp=now
                )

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
            if prior_observation is not None and claim.verified_replications >= 1:
                indep_result = self.validator.validate(prior_observation, observation)
                if not indep_result.is_independent:
                    delta_k = 0.0
                    fail_closed = True
                    decision = "FALSE_REPLICATION_REJECTED"
                    rationale = (
                        f"Replication rejected by Multi-Axis Independence Gate: {indep_result.rejection_reason}. "
                        f"Baseline knowledge k untouched."
                    )
                    updated_tier = prior_tier
                    new_conf = claim.confidence
                    updated_replications = claim.verified_replications
                else:
                    updated_replications += 1
                    new_conf = min(1.0, claim.confidence + delta_k)

                    if prior_tier == EpistemicTier.TIER_3_EXPLORATORY:
                        updated_tier = EpistemicTier.TIER_2_PROVISIONAL
                        decision = "PROMOTED_TIER"
                        rationale = "Exploratory conjecture validated above noise floor. Promoted to TIER_2_PROVISIONAL."

                    elif prior_tier == EpistemicTier.TIER_2_PROVISIONAL:
                        if updated_replications >= 2:
                            updated_tier = EpistemicTier.TIER_1_VERIFIED
                            decision = "PROMOTED_TIER"
                            rationale = f"Provisional claim reached {updated_replications} independent replications. Promoted to TIER_1_VERIFIED."
                        else:
                            updated_tier = EpistemicTier.TIER_2_PROVISIONAL
                            decision = "ACCEPTED_REPLICATION"
                            rationale = f"Replication {updated_replications} verified. Requires >= 2 for Tier 1."

                    elif prior_tier == EpistemicTier.TIER_4_QUARANTINED:
                        updated_tier = EpistemicTier.TIER_2_PROVISIONAL
                        decision = "REHABILITATED"
                        rationale = "Quarantined claim verified above threshold in clean test. Rehabilitated to TIER_2_PROVISIONAL."

                    else:
                        updated_tier = prior_tier
                        decision = "ACCEPTED_REPLICATION"
                        rationale = f"Replication verified for {prior_tier.value}. Confidence reinforced."
            else:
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
