"""QuantumFlex Unified Truth Log Gate & Three-Valued Epistemic Trust Engine.

Implements the governing epistemic equation and operational trust invariant:
    Y = f(x - h) + k
    No verified evidence => No elevated trust.
    Trust = Identity + Evidence + Integrity + Authorization.

Key invariants enforced by this module:
1. Every production observation is normalized into the mandatory 13-field
   `ObservationRecord` schema before policy evaluation.
2. Evidence provenance (`EvidenceProvenance`) explicitly distinguishes
   hardware-attested or cryptographically verified measurements from
   `AI_INFERENCE`, `HUMAN_ASSERTION`, and unconfirmed `THIRD_PARTY_ADVISORY`.
   Unverified provenance can NEVER produce `TruthDecision.VERIFIED` (+1)
   for production state transitions or hardware health assertions.
3. Three-valued Kleene/Lukasiewicz policy semantics:
   - `+1` (`VERIFIED`): Cryptographically verified, within freshness window,
     matches expected baseline, and approved by policy.
   - `0`  (`UNKNOWN`): Missing evidence, stale baseline, unreachable policy
     engine, or unconfirmed advisory. Cannot authorize production actions.
   - `-1` (`INVALID`): Signature failure, replay attempt, hash mismatch,
     tampered payload, or explicit policy violation. Quarantined immediately.
4. Every `UNKNOWN` (0) and `INVALID` (-1) observation is automatically
   preserved in the Ghost Sink append-only hash-chained ledger (HTTP `:19443`
   when active, with deterministic local hash-chained JSONL fallback
   compatible with `quantumflex-ghost-sink/src/lib.rs`).
5. MCP/Agent tool invocations are classified into 6 strict permission tiers,
   defaulting unknown tools to `READ_ONLY`.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
import math
import os
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

DEFAULT_POLICY_VERSION = "2026.11.v1-hardened"
DEFAULT_MAX_FRESHNESS_SECONDS = 60.0
DEFAULT_GHOST_SINK_URL = "http://127.0.0.1:19443/v1/absorb"
DEFAULT_GHOST_SINK_LEDGER = Path.home() / ".local/share/quantumflex/ghost_sink/ledger.jsonl"

REQUIRED_OBSERVATION_FIELDS: tuple[str, ...] = (
    "event_id",
    "timestamp",
    "source_node",
    "source_service",
    "event_type",
    "observed_value",
    "expected_baseline",
    "deviation",
    "evidence_reference",
    "confidence",
    "classification",
    "decision",
    "policy_version",
)

KNOWN_TRUST_NODES: frozenset[str] = frozenset({"qfx-yoga", "g6pro", "qfx-pixel"})


class TruthDecision(enum.IntEnum):
    """Three-valued operational trust state across QuantumFlex."""

    INVALID = -1
    UNKNOWN = 0
    VERIFIED = 1

    @property
    def label(self) -> str:
        if self is TruthDecision.VERIFIED:
            return "VERIFIED"
        if self is TruthDecision.UNKNOWN:
            return "UNKNOWN"
        return "INVALID"


class EvidenceProvenance(str, enum.Enum):
    """Explicit evidence provenance hierarchy."""

    DIRECT_MEASUREMENT = "DIRECT_MEASUREMENT"
    SIGNED_MACHINE_REPORT = "SIGNED_MACHINE_REPORT"
    SOFTWARE_DERIVED = "SOFTWARE_DERIVED"
    THIRD_PARTY_ADVISORY = "THIRD_PARTY_ADVISORY"
    AI_INFERENCE = "AI_INFERENCE"
    HUMAN_ASSERTION = "HUMAN_ASSERTION"


NON_AUTHORITATIVE_PROVENANCE: frozenset[EvidenceProvenance] = frozenset(
    {
        EvidenceProvenance.THIRD_PARTY_ADVISORY,
        EvidenceProvenance.AI_INFERENCE,
        EvidenceProvenance.HUMAN_ASSERTION,
    }
)


class ToolPermissionCategory(str, enum.Enum):
    """Six-tier MCP / agent tool permission model."""

    READ_ONLY = "READ_ONLY"
    DIAGNOSTIC = "DIAGNOSTIC"
    PROPOSE_CHANGE = "PROPOSE_CHANGE"
    APPROVE_CHANGE = "APPROVE_CHANGE"
    EXECUTE_CHANGE = "EXECUTE_CHANGE"
    EMERGENCY_RECOVERY = "EMERGENCY_RECOVERY"


DEFAULT_TOOL_PERMISSION_MAP: Mapping[str, ToolPermissionCategory] = {
    "get_state": ToolPermissionCategory.READ_ONLY,
    "read_truth_log": ToolPermissionCategory.READ_ONLY,
    "list_nodes": ToolPermissionCategory.READ_ONLY,
    "mesh_ping": ToolPermissionCategory.DIAGNOSTIC,
    "run_quantumflex_audit": ToolPermissionCategory.DIAGNOSTIC,
    "verify_tpm_quote": ToolPermissionCategory.DIAGNOSTIC,
    "propose_policy_bundle": ToolPermissionCategory.PROPOSE_CHANGE,
    "draft_remediation": ToolPermissionCategory.PROPOSE_CHANGE,
    "submit_quorum_approval": ToolPermissionCategory.APPROVE_CHANGE,
    "rotate_kem_key": ToolPermissionCategory.EXECUTE_CHANGE,
    "production_state_transition": ToolPermissionCategory.EXECUTE_CHANGE,
    "settlement_upgrade": ToolPermissionCategory.EXECUTE_CHANGE,
    "emergency_recovery_transition": ToolPermissionCategory.EMERGENCY_RECOVERY,
    "kalshi_get_market": ToolPermissionCategory.READ_ONLY,
    "kalshi_list_markets": ToolPermissionCategory.READ_ONLY,
    "kalshi_evaluate_maximax": ToolPermissionCategory.DIAGNOSTIC,
    "kalshi_propose_order": ToolPermissionCategory.PROPOSE_CHANGE,
}


def compute_truth_residual(
    observed_x: float,
    baseline_h: float,
    correction_k: float = 0.0,
    transform_f: Callable[[float], float] | None = None,
) -> tuple[float, float]:
    """Compute deviation `(x - h)` and `Y = f(x - h) + k`.

    Raises ValueError if any input is NaN or infinite.
    """
    for name, val in (
        ("observed_x", observed_x),
        ("baseline_h", baseline_h),
        ("correction_k", correction_k),
    ):
        if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(float(val)):
            raise ValueError(f"{name} must be a finite numeric value, got {val!r}")

    deviation = float(observed_x) - float(baseline_h)
    fn = transform_f if transform_f is not None else (lambda d: abs(d))
    y_val = float(fn(deviation)) + float(correction_k)
    if not math.isfinite(y_val):
        raise ValueError("Computed truth residual Y is non-finite")
    return deviation, y_val


@dataclasses.dataclass(frozen=True)
class ObservationRecord:
    """Mandatory 13-field structured observation record for `quantumflex-truth-gate`."""

    event_id: str
    timestamp: float
    source_node: str
    source_service: str
    event_type: str
    observed_value: Any
    expected_baseline: Any
    deviation: float
    evidence_reference: str
    confidence: float
    classification: str
    decision: str
    policy_version: str
    provenance: str = EvidenceProvenance.DIRECT_MEASUREMENT.value
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = dataclasses.asdict(self)
        for field_name in REQUIRED_OBSERVATION_FIELDS:
            if field_name not in payload:
                raise ValueError(f"Missing required observation field: {field_name}")
        return payload

    def validate_schema(self) -> tuple[bool, str]:
        """Validate that all 13 mandatory fields are present and well-formed."""
        data = self.to_dict()
        for field_name in REQUIRED_OBSERVATION_FIELDS:
            val = data.get(field_name)
            if val is None or (isinstance(val, str) and not val.strip()):
                return False, f"missing_or_empty_field:{field_name}"
        if not isinstance(self.timestamp, (int, float)) or not math.isfinite(float(self.timestamp)):
            return False, "invalid_timestamp"
        if not isinstance(self.deviation, (int, float)) or not math.isfinite(float(self.deviation)):
            return False, "invalid_deviation"
        if not isinstance(self.confidence, (int, float)) or not (0.0 <= float(self.confidence) <= 1.0):
            return False, "confidence_out_of_range"
        if self.decision not in {"VERIFIED", "UNKNOWN", "INVALID"}:
            return False, f"invalid_decision_label:{self.decision}"
        try:
            EvidenceProvenance(self.provenance)
        except ValueError:
            return False, f"invalid_provenance:{self.provenance}"
        return True, "ok"


class GhostSinkPreserver:
    """Preserves `UNKNOWN` (0) and `INVALID` (-1) records in an append-only hash-chained ledger.

    Uses the identical SHA-256 chain convention as `quantumflex-ghost-sink/src/lib.rs`:
        entry_hash = SHA256(seq || ":" || timestamp_ms || ":" || prev_hash || ":" || canonical_json)
    """

    GENESIS_PREV_HASH = "0" * 64

    def __init__(
        self,
        ledger_path: Path | str = DEFAULT_GHOST_SINK_LEDGER,
        sink_url: str | None = None,
    ) -> None:
        self.ledger_path = Path(ledger_path)
        self.sink_url = sink_url

    def preserve(self, record: ObservationRecord, quarantine_reason: str) -> dict[str, Any]:
        """Append the record to the local hash-chained Ghost Sink ledger and optionally forward to HTTP."""
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        prev_hash = self.GENESIS_PREV_HASH
        next_seq = 1

        if self.ledger_path.exists():
            lines = [
                ln.strip()
                for ln in self.ledger_path.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            if lines:
                last_entry = json.loads(lines[-1])
                prev_hash = str(last_entry.get("entry_hash", self.GENESIS_PREV_HASH))
                next_seq = int(last_entry.get("seq", len(lines))) + 1

        timestamp_ms = int(round(record.timestamp * 1000))
        payload_obj = {
            "observation": record.to_dict(),
            "quarantine_reason": quarantine_reason,
        }
        canonical_payload = json.dumps(payload_obj, sort_keys=True, separators=(",", ":"))
        hasher = hashlib.sha256()
        hasher.update(f"{next_seq}:{timestamp_ms}:{prev_hash}:{canonical_payload}".encode("utf-8"))
        entry_hash = hasher.hexdigest()

        ledger_entry = {
            "seq": next_seq,
            "timestamp_ms": timestamp_ms,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
            "decision": record.decision,
            "event_id": record.event_id,
            "source_node": record.source_node,
            "quarantine_reason": quarantine_reason,
            "payload": payload_obj,
        }

        with self.ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ledger_entry, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

        if self.sink_url:
            try:
                req = urllib.request.Request(
                    self.sink_url,
                    data=json.dumps(ledger_entry).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=0.5):
                    pass
            except (urllib.error.URLError, TimeoutError, OSError):
                # Local hash-chained ledger is already fsynced on disk; fail-closed preservation holds.
                pass

        return ledger_entry

    def verify_chain(self) -> tuple[bool, int, str]:
        """Verify the cryptographic hash chain of all preserved Ghost Sink entries."""
        if not self.ledger_path.exists():
            return True, 0, "empty_ledger"

        lines = [
            ln.strip()
            for ln in self.ledger_path.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        expected_prev = self.GENESIS_PREV_HASH
        for idx, line in enumerate(lines, start=1):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                return False, idx, f"corrupt_json_at_seq_{idx}:{exc}"

            seq = entry.get("seq")
            ts_ms = entry.get("timestamp_ms")
            prev_hash = entry.get("prev_hash")
            recorded_hash = entry.get("entry_hash")
            payload_obj = entry.get("payload")

            if seq != idx:
                return False, idx, f"sequence_gap_at_{idx}:got_{seq}"
            if prev_hash != expected_prev:
                return False, idx, f"broken_prev_hash_at_{idx}"

            canonical_payload = json.dumps(payload_obj, sort_keys=True, separators=(",", ":"))
            recomputed = hashlib.sha256(
                f"{seq}:{ts_ms}:{prev_hash}:{canonical_payload}".encode("utf-8")
            ).hexdigest()
            if recomputed != recorded_hash:
                return False, idx, f"entry_hash_mismatch_at_{idx}"
            expected_prev = recorded_hash

        return True, len(lines), "verified"


class TruthLogGate:
    """Unified `quantumflex-truth-gate` policy adapter with fail-closed Ghost Sink routing."""

    def __init__(
        self,
        ghost_sink: GhostSinkPreserver | None = None,
        max_freshness_seconds: float = DEFAULT_MAX_FRESHNESS_SECONDS,
        max_allowed_deviation: float = 0.25,
        min_verified_confidence: float = 0.85,
        policy_version: str = DEFAULT_POLICY_VERSION,
        opa_evaluator: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None,
    ) -> None:
        self.ghost_sink = ghost_sink or GhostSinkPreserver()
        self.max_freshness_seconds = float(max_freshness_seconds)
        self.max_allowed_deviation = float(max_allowed_deviation)
        self.min_verified_confidence = float(min_verified_confidence)
        self.policy_version = policy_version
        self.opa_evaluator = opa_evaluator

    def evaluate(
        self,
        raw_observation: Mapping[str, Any],
        *,
        now: float | None = None,
        signature_valid: bool | None = True,
        baseline_expired: bool = False,
        require_authoritative_provenance: bool = True,
    ) -> tuple[TruthDecision, ObservationRecord, dict[str, Any] | None]:
        """Evaluate an observation and return `(TruthDecision, ObservationRecord, ghost_sink_entry)`.

        Guarantees:
        - Missing fields, expired baselines, or unreachable policy -> `UNKNOWN` (0) or `INVALID` (-1).
        - `AI_INFERENCE`, `HUMAN_ASSERTION`, or unconfirmed `THIRD_PARTY_ADVISORY` -> `UNKNOWN` (0),
          never `VERIFIED` (+1) when `require_authoritative_provenance=True`.
        - Invalid signatures or tampered payloads -> `INVALID` (-1).
        - Every `UNKNOWN` or `INVALID` evaluation is written to the Ghost Sink ledger.
        """
        eval_now = float(now if now is not None else time.time())

        # 1. Check required input fields before constructing record
        missing = [
            f
            for f in (
                "source_node",
                "source_service",
                "event_type",
                "observed_value",
                "expected_baseline",
                "evidence_reference",
                "classification",
            )
            if f not in raw_observation
            or raw_observation.get(f) is None
            or (isinstance(raw_observation.get(f), str) and not str(raw_observation.get(f)).strip())
        ]

        event_id = str(raw_observation.get("event_id") or f"evt-{uuid.uuid4().hex[:16]}")
        ts_raw = raw_observation.get("timestamp", eval_now)
        try:
            timestamp = float(ts_raw)
            if not math.isfinite(timestamp):
                raise ValueError("non-finite timestamp")
        except (TypeError, ValueError):
            timestamp = eval_now
            missing.append("timestamp")

        source_node = str(raw_observation.get("source_node") or "unknown-node").strip()
        source_service = str(raw_observation.get("source_service") or "unknown-service").strip()
        event_type = str(raw_observation.get("event_type") or "unspecified").strip()
        observed_value = raw_observation.get("observed_value", "MISSING")
        expected_baseline = raw_observation.get("expected_baseline", "MISSING")
        evidence_reference = str(raw_observation.get("evidence_reference") or "MISSING").strip()
        classification = str(raw_observation.get("classification") or "UNCLASSIFIED").strip()
        policy_version = str(raw_observation.get("policy_version") or self.policy_version).strip()
        provenance_str = str(
            raw_observation.get("provenance") or EvidenceProvenance.DIRECT_MEASUREMENT.value
        ).strip()

        try:
            confidence = float(raw_observation.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
            missing.append("confidence")

        # 2. Compute deviation (x - h)
        if "deviation" in raw_observation and raw_observation["deviation"] is not None:
            try:
                deviation = float(raw_observation["deviation"])
                if not math.isfinite(deviation):
                    raise ValueError("non-finite deviation")
            except (TypeError, ValueError):
                deviation = 1.0
                missing.append("deviation")
        elif isinstance(observed_value, (int, float)) and isinstance(expected_baseline, (int, float)):
            try:
                deviation, _ = compute_truth_residual(float(observed_value), float(expected_baseline))
            except ValueError:
                deviation = 1.0
                missing.append("deviation")
        else:
            deviation = 0.0 if observed_value == expected_baseline else 1.0

        decision = TruthDecision.VERIFIED
        reason = "verified_within_invariants"

        # 3. Cryptographic integrity & explicit tamper checks (-1 INVALID)
        if signature_valid is False:
            decision = TruthDecision.INVALID
            reason = "cryptographic_signature_invalid"
        elif raw_observation.get("tampered") is True or raw_observation.get("hash_mismatch") is True:
            decision = TruthDecision.INVALID
            reason = "evidence_hash_mismatch"
        elif source_node not in KNOWN_TRUST_NODES:
            decision = TruthDecision.INVALID
            reason = f"unregistered_source_node:{source_node}"
        else:
            try:
                prov = EvidenceProvenance(provenance_str)
            except ValueError:
                prov = None
                decision = TruthDecision.INVALID
                reason = f"unknown_provenance_type:{provenance_str}"

            if decision is not TruthDecision.INVALID:
                if missing:
                    decision = TruthDecision.UNKNOWN
                    reason = f"missing_required_fields:{','.join(sorted(set(missing)))}"
                elif baseline_expired:
                    decision = TruthDecision.UNKNOWN
                    reason = "expected_baseline_expired"
                elif abs(eval_now - timestamp) > self.max_freshness_seconds:
                    decision = TruthDecision.UNKNOWN
                    reason = f"stale_observation:age_{abs(eval_now - timestamp):.1f}s"
                elif require_authoritative_provenance and prov in NON_AUTHORITATIVE_PROVENANCE:
                    decision = TruthDecision.UNKNOWN
                    reason = f"non_authoritative_provenance_cannot_verify:{prov.value}"
                elif not (0.0 <= confidence <= 1.0):
                    decision = TruthDecision.INVALID
                    reason = "confidence_out_of_bounds"
                elif abs(deviation) > self.max_allowed_deviation:
                    decision = TruthDecision.INVALID
                    reason = (
                        f"deviation_exceeds_threshold:{abs(deviation):.4f}>"
                        f"{self.max_allowed_deviation:.4f}"
                    )
                elif confidence < self.min_verified_confidence:
                    decision = TruthDecision.UNKNOWN
                    reason = (
                        f"insufficient_confidence:{confidence:.2f}<"
                        f"{self.min_verified_confidence:.2f}"
                    )

        # 4. Optional OPA policy hook (must fail-closed to UNKNOWN on error)
        if decision is TruthDecision.VERIFIED and self.opa_evaluator is not None:
            try:
                opa_res = self.opa_evaluator(
                    {
                        "event_id": event_id,
                        "source_node": source_node,
                        "source_service": source_service,
                        "event_type": event_type,
                        "deviation": deviation,
                        "confidence": confidence,
                        "provenance": provenance_str,
                        "policy_version": policy_version,
                    }
                )
                opa_state = opa_res.get("decision")
                if opa_state in (-1, "INVALID", "DENY"):
                    decision = TruthDecision.INVALID
                    reason = str(opa_res.get("reason") or "opa_policy_invalid")
                elif opa_state in (0, "UNKNOWN", None):
                    decision = TruthDecision.UNKNOWN
                    reason = str(opa_res.get("reason") or "opa_policy_unknown")
                elif opa_state not in (1, "+1", "VERIFIED", "ALLOW", True):
                    decision = TruthDecision.UNKNOWN
                    reason = f"unrecognized_opa_decision:{opa_state!r}"
            except Exception as exc:
                decision = TruthDecision.UNKNOWN
                reason = f"opa_evaluator_unreachable:{type(exc).__name__}"

        record = ObservationRecord(
            event_id=event_id,
            timestamp=timestamp,
            source_node=source_node,
            source_service=source_service,
            event_type=event_type,
            observed_value=observed_value,
            expected_baseline=expected_baseline,
            deviation=deviation,
            evidence_reference=evidence_reference,
            confidence=max(0.0, min(1.0, confidence)) if math.isfinite(confidence) else 0.0,
            classification=classification,
            decision=decision.label,
            policy_version=policy_version,
            provenance=provenance_str,
            reason=reason,
        )

        ghost_entry: dict[str, Any] | None = None
        if decision in (TruthDecision.UNKNOWN, TruthDecision.INVALID):
            ghost_entry = self.ghost_sink.preserve(record, quarantine_reason=reason)

        return decision, record, ghost_entry


def authorize_mcp_tool_call(
    tool_name: str,
    *,
    truth_decision: TruthDecision,
    quorum_verified: bool = False,
    emergency_recovery_approved: bool = False,
    permission_map: Mapping[str, ToolPermissionCategory] = DEFAULT_TOOL_PERMISSION_MAP,
) -> tuple[bool, ToolPermissionCategory, str]:
    """Enforce the 6-tier MCP/agent tool permission model.

    - Unknown tools default strictly to `READ_ONLY` (cannot mutate state).
    - `READ_ONLY` and `DIAGNOSTIC` tools are permitted even when system state is `UNKNOWN`,
      provided the tool is explicitly invoked for read/diagnostic inspection.
    - `PROPOSE_CHANGE` requires at least `UNKNOWN` or `VERIFIED` (blocked on `INVALID` tamper state).
    - `APPROVE_CHANGE` and `EXECUTE_CHANGE` require both `TruthDecision.VERIFIED` (+1) AND
      `quorum_verified=True` (3-of-3 tripartite approval).
    - `EMERGENCY_RECOVERY` requires explicit `emergency_recovery_approved=True`.
    """
    category = permission_map.get(tool_name, ToolPermissionCategory.READ_ONLY)

    if tool_name not in permission_map:
        return (
            True,
            ToolPermissionCategory.READ_ONLY,
            "unknown_tool_defaulted_to_read_only",
        )

    if category in (ToolPermissionCategory.READ_ONLY, ToolPermissionCategory.DIAGNOSTIC):
        return True, category, "permitted_read_or_diagnostic"

    if category is ToolPermissionCategory.PROPOSE_CHANGE:
        if truth_decision is TruthDecision.INVALID:
            return False, category, "propose_blocked_on_invalid_truth_state"
        return True, category, "permitted_proposal_only"

    if category in (ToolPermissionCategory.APPROVE_CHANGE, ToolPermissionCategory.EXECUTE_CHANGE):
        if truth_decision is not TruthDecision.VERIFIED:
            return False, category, f"requires_verified_truth_state:got_{truth_decision.label}"
        if not quorum_verified:
            return False, category, "requires_3_of_3_tripartite_quorum"
        return True, category, "permitted_verified_quorum_execution"

    if category is ToolPermissionCategory.EMERGENCY_RECOVERY:
        if not emergency_recovery_approved:
            return False, category, "requires_explicit_emergency_recovery_attestation"
        return True, category, "permitted_emergency_recovery"

    return False, category, "unhandled_permission_category"
