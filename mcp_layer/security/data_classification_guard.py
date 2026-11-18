# mcp_layer/security/data_classification_guard.py
"""
QuantumFlex v3.5.1 — Sovereign Data Protection & Local Intelligence Enforcement
===============================================================================
Provides defense-in-depth data governance for regulated and sovereign deployments:

  1. DataClassificationGuard   Monotonic classification (PUBLIC, INTERNAL, CONFIDENTIAL, PHI)
                               with fail-closed escalation on uncertain or missing signals.
  2. EgressPolicyEnforcer      Blocks unauthorized external cloud transmission per data tier
                               (PHI and default-CONFIDENTIAL strictly local-only).
  3. LocalModelPolicy          Validates approved local providers, models, and compute nodes
                               (e.g. excludes mobile identity nodes like Pixel from primary PHI
                               compute).
  4. PHIAuditLedger            Tamper-evident SHA-256 hash-chained audit ledger with automatic
                               PHI redaction so security decisions are logged without raw ePHI.
  5. DataRetentionController   Customer-defined TTL enforcement, controlled secure wipe/deletion,
                               and backup/embedding hygiene checks.

Important scope note:
  Local-first execution and technical controls support regulated workflows but do NOT
  by themselves constitute legal HIPAA compliance certification, which depends on the
  complete organizational deployment, risk analysis, and contractual BAAs.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger("qflex.security.data_classification")

GENESIS_PREV_HASH = "0" * 64
DEFAULT_PHI_AUDIT_LEDGER_PATH = Path(
    os.environ.get("QF_PHI_AUDIT_LEDGER", "/home/quant/mycelium/logs/phi_security_audit.jsonl")
)


# ── Exceptions ────────────────────────────────────────────────────────────────
class ClassificationError(RuntimeError):
    """Base error for data classification failures."""


class CloudEgressViolationError(PermissionError):
    """Raised when a workload attempts unauthorized or prohibited external cloud egress."""


class LocalPolicyViolationError(PermissionError):
    """Raised when local execution violates approved model or compute node constraints."""


class ClassificationDowngradeError(PermissionError):
    """Raised on any attempt to downgrade classification below its high-water mark."""


# ── Classification Levels & Ordering ──────────────────────────────────────────
class DataClassification(str, Enum):
    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    CONFIDENTIAL = "CONFIDENTIAL"
    PHI = "PHI"


_CLASSIFICATION_RANK: Dict[DataClassification, int] = {
    DataClassification.PUBLIC: 0,
    DataClassification.INTERNAL: 1,
    DataClassification.CONFIDENTIAL: 2,
    DataClassification.PHI: 3,
}


def classification_rank(level: DataClassification) -> int:
    return _CLASSIFICATION_RANK[level]


def max_classification(*levels: DataClassification) -> DataClassification:
    return max(levels, key=classification_rank)


def parse_classification(
    raw: Any,
    *,
    fail_closed_to: DataClassification = DataClassification.PHI,
) -> Tuple[DataClassification, bool, str]:
    """
    Parses an explicit classification value.
    Returns `(level, is_uncertain, reason)`. Unrecognized/malformed values fail closed.
    """
    if isinstance(raw, DataClassification):
        return raw, False, "explicit_enum"
    if isinstance(raw, str):
        norm = raw.strip().upper().replace("-", "_")
        if norm in ("EPHI", "PHI_EPHI", "PHI/EPHI"):
            return DataClassification.PHI, False, "explicit_ephi_alias"
        for member in DataClassification:
            if member.value == norm:
                return member, False, "explicit_string"
    return (
        fail_closed_to,
        True,
        f"Uncertain or invalid classification {raw!r}; failed closed to {fail_closed_to.value}",
    )


# ── Deterministic Detection & Redaction Rules ─────────────────────────────────
_PHI_RULES: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("PHI_TAG", re.compile(r"(?:\[(?:E?PHI|HIPAA)\]|(?:classification|data_class)\s*[:=]\s*['\"]?E?PHI\b)", re.IGNORECASE)),
    ("SSN_FORMAT", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("MRN_OR_PATIENT_ID", re.compile(r"\b(?:MRN|medical[_\s-]*record(?:[_\s-]*(?:id|no|num|number))?|patient[_\s-]*(?:id|name)|encounter[_\s-]*id|subscriber[_\s-]*id|member[_\s-]*id)\s*[:=#-]\s*[A-Za-z0-9._-]+", re.IGNORECASE)),
    ("DOB_VALUE", re.compile(r"\b(?:DOB|date[_\s-]*of[_\s-]*birth|birth[_\s-]*date)\s*[:=#-]?\s*\d{1,4}[-/]\d{1,2}[-/]\d{1,4}\b", re.IGNORECASE)),
    ("HEALTH_PLAN_ID", re.compile(r"\b(?:Medicare|Medicaid|NPI|health[_\s-]*plan[_\s-]*id)\s*[:=#-]?\s*[A-Za-z0-9-]{4,}", re.IGNORECASE)),
    ("ICD10_OR_DIAGNOSIS", re.compile(r"\b(?:ICD-?10(?:-CM)?\s*[:=#-]?\s*[A-TV-Z][0-9][0-9A-Z](?:\.[0-9A-Z]{1,4})?|(?:diagnosis|prescription|medication)\s*[:=#-]\s*['\"]?[A-Za-z0-9 _-]{3,})", re.IGNORECASE)),
)

# Uncertain health/identity indicators that cannot be treated as non-PHI without explicit non-PHI safety
_UNCERTAIN_PHI_RULES: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("CLINICAL_EPHI_TERM", re.compile(r"\b(?:ePHI|protected\s+health\s+information|HIPAA\s+patient|patient\s+chart|clinical\s+record|patient\s+record|patient\s+ssn|patient\s+dob)\b", re.IGNORECASE)),
)

_CONFIDENTIAL_RULES: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("CONFIDENTIAL_TAG", re.compile(r"(?:\[CONFIDENTIAL\]|(?:classification|sensitivity)\s*[:=]\s*['\"]?CONFIDENTIAL\b)", re.IGNORECASE)),
    ("SECRET_KEY_MATERIAL", re.compile(r"(?:BEGIN [A-Z ]*PRIVATE KEY|sk-ant-[A-Za-z0-9_-]{8,}|sk-proj-[A-Za-z0-9_-]{8,})")),
    ("CONFIDENTIAL_FINANCE_IP", re.compile(r"\b(?:CONFIDENTIAL|TRADE\s+SECRET|ATTORNEY-CLIENT\s+PRIVILEGED|DO\s+NOT\s+DISTRIBUTE)\b", re.IGNORECASE)),
)

_INTERNAL_RULES: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("INTERNAL_TAG", re.compile(r"(?:\[INTERNAL\]|INTERNAL[_\s-]ONLY)", re.IGNORECASE)),
    ("INTERNAL_INFRA_MARKER", re.compile(r"\b(?:100\.(?:72|108|110|78)\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|qfx-yoga|qfx-pixel|g6pro)\b")),
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"\b(?:\+1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b")


def _redact_match(match: re.Match[str]) -> str:
    digest = hashlib.sha256(match.group(0).encode("utf-8", errors="replace")).hexdigest()[:8]
    return f"[REDACTED-PHI:{digest}]"


def sanitize_phi_text(text: str, *, include_contact_patterns: bool = True) -> Tuple[str, int]:
    """
    Replaces detected PHI tokens with deterministic hash placeholders so audit logs,
    tracebacks, memory entries, and backups never retain raw sensitive values.
    Returns `(sanitized_text, replacement_count)`.
    """
    if not text:
        return text, 0
    total = 0
    out = text
    for _, pat in _PHI_RULES:
        out, n = pat.subn(_redact_match, out)
        total += n
    if include_contact_patterns:
        for pat in (_EMAIL_RE, _PHONE_RE):
            out, n = pat.subn(_redact_match, out)
            total += n
    for rule_name, pat in _CONFIDENTIAL_RULES:
        if rule_name == "SECRET_KEY_MATERIAL":
            out, n = pat.subn(
                lambda m: f"[REDACTED-SECRET:{hashlib.sha256(m.group(0).encode('utf-8')).hexdigest()[:8]}]",
                out,
            )
            total += n
    return out, total


def sanitize_phi_structure(obj: Any, *, _depth: int = 0) -> Any:
    """Recursively redacts PHI strings across dicts, lists, and tuples without mutating input."""
    if _depth > 16:
        return "[REDACTED-DEPTH-LIMIT]"
    if isinstance(obj, str):
        clean, _ = sanitize_phi_text(obj)
        return clean
    if isinstance(obj, dict):
        return {str(k): sanitize_phi_structure(v, _depth=_depth + 1) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_phi_structure(v, _depth=_depth + 1) for v in obj]
    if isinstance(obj, tuple):
        return [sanitize_phi_structure(v, _depth=_depth + 1) for v in obj]
    return obj


def _flatten_to_text(payload: Any) -> str:
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload
    try:
        return json.dumps(payload, default=str, ensure_ascii=False)
    except Exception:
        return str(payload)


# ── Component 4: PHIAuditLedger ───────────────────────────────────────────────
class PHIAuditLedger:
    """
    Tamper-evident, hash-chained security audit ledger.
    Sanitizes recorded metadata automatically to avoid persisting raw PHI.
    """

    def __init__(self, ledger_path: Path = DEFAULT_PHI_AUDIT_LEDGER_PATH) -> None:
        self.ledger_path = Path(ledger_path).resolve()
        self._lock = threading.Lock()
        self._last_hash = self._read_tail_hash()

    def _read_tail_hash(self) -> str:
        if not self.ledger_path.exists() or self.ledger_path.stat().st_size == 0:
            return GENESIS_PREV_HASH
        last_line = ""
        try:
            with open(self.ledger_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        last_line = line.strip()
            if last_line:
                return str(json.loads(last_line).get("record_hash", GENESIS_PREV_HASH))
        except Exception:
            pass
        return GENESIS_PREV_HASH

    def record_event(
        self,
        *,
        event_type: str,
        classification: DataClassification,
        decision: str,
        task_id: Optional[str] = None,
        stage: Optional[str] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        target_node: Optional[str] = None,
        reason: str = "",
        details: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        safe_reason, _ = sanitize_phi_text(reason)
        safe_details = sanitize_phi_structure(details or {})
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "task_id": task_id or "unspecified",
            "stage": stage or "unspecified",
            "classification": classification.value,
            "decision": decision,
            "provider": provider or "",
            "model": model or "",
            "target_node": target_node or "",
            "reason": safe_reason,
            "details": safe_details,
        }
        with self._lock:
            payload["prev_hash"] = self._last_hash
            canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
            record_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            record = dict(payload)
            record["record_hash"] = record_hash

            self.ledger_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with open(self.ledger_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, sort_keys=True) + "\n")
                f.flush()
                os.fsync(f.fileno())
            self._last_hash = record_hash
            return record

    def verify_chain_integrity(self) -> Tuple[bool, int, Optional[str]]:
        """Verifies prev_hash links and SHA-256 record hashes from genesis to tip."""
        with self._lock:
            if not self.ledger_path.exists() or self.ledger_path.stat().st_size == 0:
                return True, 0, None
            expected_prev = GENESIS_PREV_HASH
            count = 0
            with open(self.ledger_path, "r", encoding="utf-8") as f:
                for idx, line in enumerate(f, start=1):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        rec = json.loads(stripped)
                    except Exception as exc:
                        return False, count, f"Line {idx}: invalid JSON ({exc})"
                    actual_hash = rec.get("record_hash")
                    if rec.get("prev_hash") != expected_prev:
                        return False, count, f"Line {idx}: prev_hash mismatch"
                    body = {k: v for k, v in rec.items() if k != "record_hash"}
                    recomputed = hashlib.sha256(
                        json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    ).hexdigest()
                    if actual_hash != recomputed:
                        return False, count, f"Line {idx}: record_hash mismatch"
                    expected_prev = actual_hash
                    count += 1
            return True, count, None


# ── Component 1: DataClassificationGuard & Lifecycle Tracker ──────────────────
@dataclass(frozen=True)
class ClassificationResult:
    classification: DataClassification
    phi_detected: bool
    uncertain: bool
    matched_rules: Tuple[str, ...] = ()
    reason: str = ""


class DataClassificationGuard:
    """
    Deterministic classifier and monotonic high-water-mark enforcer.
    Unknown or uncertain regulatory signals fail closed upward (never downward).
    """

    def __init__(
        self,
        *,
        default_classification: Optional[DataClassification] = None,
        fail_closed_unlabeled: bool = False,
        audit_ledger: Optional[PHIAuditLedger] = None,
    ) -> None:
        if default_classification is not None:
            self.default_classification = default_classification
        else:
            env_def = os.environ.get("QF_DEFAULT_CLASSIFICATION", "").strip()
            if env_def:
                lvl, _, _ = parse_classification(env_def, fail_closed_to=DataClassification.PHI)
                self.default_classification = lvl
            elif os.environ.get("QF_PHI_MODE", "").strip().lower() in ("1", "true", "enabled"):
                self.default_classification = DataClassification.PHI
            else:
                self.default_classification = DataClassification.PUBLIC
        self.fail_closed_unlabeled = fail_closed_unlabeled
        self.audit_ledger = audit_ledger

    def classify(
        self,
        payload: Any,
        *,
        declared_classification: Optional[Any] = None,
        stage: str = "ingress",
        task_id: Optional[str] = None,
    ) -> ClassificationResult:
        text = _flatten_to_text(payload)
        matched: List[str] = []
        uncertain = False
        levels: List[DataClassification] = [self.default_classification]
        reasons: List[str] = []

        if declared_classification is not None:
            dec_lvl, dec_uncertain, dec_reason = parse_classification(
                declared_classification, fail_closed_to=DataClassification.PHI
            )
            levels.append(dec_lvl)
            if dec_uncertain:
                uncertain = True
                matched.append("UNCERTAIN_DECLARED_LABEL")
                reasons.append(dec_reason)
        elif self.fail_closed_unlabeled:
            levels.append(DataClassification.CONFIDENTIAL)
            uncertain = True
            matched.append("UNLABELED_FAIL_CLOSED")
            reasons.append("Unlabeled payload failed closed to CONFIDENTIAL")

        for rule_name, pat in _PHI_RULES:
            if pat.search(text):
                matched.append(rule_name)
                levels.append(DataClassification.PHI)

        for rule_name, pat in _UNCERTAIN_PHI_RULES:
            if pat.search(text):
                matched.append(rule_name)
                uncertain = True
                levels.append(DataClassification.PHI)
                reasons.append("Potential clinical/patient terminology failed closed to PHI")

        for rule_name, pat in _CONFIDENTIAL_RULES:
            if pat.search(text):
                matched.append(rule_name)
                levels.append(DataClassification.CONFIDENTIAL)

        for rule_name, pat in _INTERNAL_RULES:
            if pat.search(text):
                matched.append(rule_name)
                levels.append(DataClassification.INTERNAL)

        final_level = max_classification(*levels)
        phi_detected = final_level == DataClassification.PHI
        reason_str = "; ".join(reasons) if reasons else (
            f"Matched {', '.join(matched)}" if matched else f"Default {final_level.value}"
        )
        res = ClassificationResult(
            classification=final_level,
            phi_detected=phi_detected,
            uncertain=uncertain,
            matched_rules=tuple(dict.fromkeys(matched)),
            reason=reason_str,
        )
        if self.audit_ledger is not None and (phi_detected or final_level == DataClassification.CONFIDENTIAL or uncertain):
            self.audit_ledger.record_event(
                event_type="CLASSIFICATION",
                classification=final_level,
                decision="CLASSIFIED",
                task_id=task_id,
                stage=stage,
                reason=res.reason,
                details={"matched_rules": list(res.matched_rules), "uncertain": uncertain},
            )
        return res


class LifecycleClassificationTracker:
    """
    Follows a single task/data stream across its full lifecycle (prompts, code,
    tests, tracebacks, Athena retrieval, embeddings, shared memory, logs, backups).
    Classification is strictly monotonic: a model or stage can NEVER downgrade PHI.
    """

    def __init__(
        self,
        *,
        task_id: str,
        guard: DataClassificationGuard,
        initial_classification: Optional[Any] = None,
        audit_ledger: Optional[PHIAuditLedger] = None,
    ) -> None:
        self.task_id = task_id
        self.guard = guard
        self.audit_ledger = audit_ledger or guard.audit_ledger
        init_res = guard.classify(
            "",
            declared_classification=initial_classification,
            stage="task_init",
            task_id=task_id,
        )
        self.classification: DataClassification = init_res.classification
        self.downgrade_attempts: int = 0
        self.stage_history: List[Dict[str, Any]] = []

    def record_stage(
        self,
        stage: str,
        payload: Any,
        *,
        declared_classification: Optional[Any] = None,
        actor: str = "pipeline",
        raise_on_downgrade: bool = False,
    ) -> DataClassification:
        if declared_classification is not None:
            requested, req_unc, req_reason = parse_classification(
                declared_classification, fail_closed_to=DataClassification.PHI
            )
            if classification_rank(requested) < classification_rank(self.classification):
                self.downgrade_attempts += 1
                msg = (
                    f"Blocked classification downgrade attempt by '{actor}' at stage '{stage}': "
                    f"{self.classification.value} -> {requested.value}"
                )
                logger.warning("[PHI-GUARD] %s", msg)
                if self.audit_ledger is not None:
                    self.audit_ledger.record_event(
                        event_type="DOWNGRADE_BLOCKED",
                        classification=self.classification,
                        decision="DENIED",
                        task_id=self.task_id,
                        stage=stage,
                        reason=msg,
                        details={"actor": actor, "attempted": requested.value},
                    )
                if raise_on_downgrade:
                    raise ClassificationDowngradeError(msg)

        res = self.guard.classify(
            payload,
            declared_classification=declared_classification,
            stage=stage,
            task_id=self.task_id,
        )
        if classification_rank(res.classification) > classification_rank(self.classification):
            logger.info(
                "[PHI-GUARD] Monotonic escalation for %s at stage '%s': %s -> %s (%s)",
                self.task_id, stage, self.classification.value, res.classification.value, res.reason,
            )
            self.classification = res.classification

        self.stage_history.append({
            "stage": stage,
            "classification": self.classification.value,
            "matched_rules": list(res.matched_rules),
            "uncertain": res.uncertain,
            "ts": time.time(),
        })
        return self.classification

    def attempt_downgrade(self, target_classification: Any, *, actor: str = "model") -> None:
        """Explicitly rejects any caller or AI attempt to lower classification below current level."""
        self.record_stage(
            "explicit_downgrade_check",
            "",
            declared_classification=target_classification,
            actor=actor,
            raise_on_downgrade=True,
        )


# ── Component 2: EgressPolicyEnforcer ─────────────────────────────────────────
@dataclass(frozen=True)
class EgressDecision:
    allowed: bool
    classification: DataClassification
    provider_name: str
    is_local: bool
    reason: str
    cloud_fallback_permitted: bool


def _is_loopback_or_mesh_local(endpoint: str) -> bool:
    if not endpoint:
        return True
    low = endpoint.strip().lower()
    if any(h in low for h in ("127.0.0.1", "localhost", "::1", "qfx-yoga", "g6pro")):
        return True
    if any(ip in low for ip in ("100.72.3.123", "100.110.134.92", "192.168.")):
        return True
    return False


class EgressPolicyEnforcer:
    """
    Enforces QuantumFlex v3.5.1 deployment policy matrix:
      PUBLIC       -> Local or explicitly approved cloud (optional)
      INTERNAL     -> Local by default; cloud requires explicit authorization
      CONFIDENTIAL -> Local only; cloud prohibited by default
      PHI / ePHI   -> Customer-controlled local only; cloud strictly prohibited
    """

    def __init__(
        self,
        *,
        audit_ledger: Optional[PHIAuditLedger] = None,
        allow_internal_cloud: Optional[bool] = None,
        allow_confidential_cloud: bool = False,
    ) -> None:
        self.audit_ledger = audit_ledger
        self._allow_internal_cloud = allow_internal_cloud
        self.allow_confidential_cloud = allow_confidential_cloud

    def _internal_cloud_authorized(self) -> bool:
        if self._allow_internal_cloud is not None:
            return self._allow_internal_cloud
        return os.environ.get("QUANTUMFLEX_ALLOW_INTERNAL_CLOUD", "").strip().lower() in ("1", "true", "yes", "enabled")

    @staticmethod
    def _cloud_egress_opt_in() -> bool:
        for var in ("QF_ALLOW_CLOUD_EGRESS", "QUANTUMFLEX_CLOUD_EGRESS"):
            if os.environ.get(var, "").strip().lower() in ("1", "true", "enabled", "yes"):
                return True
        return False

    def evaluate(
        self,
        classification: DataClassification,
        *,
        provider_name: str,
        is_local: bool,
        endpoint: str = "",
        task_id: Optional[str] = None,
        stage: str = "model_dispatch",
        enforce: bool = True,
    ) -> EgressDecision:
        cloud_fallback_ok = (
            (classification == DataClassification.PUBLIC and self._cloud_egress_opt_in())
            or (
                classification == DataClassification.INTERNAL
                and self._internal_cloud_authorized()
                and self._cloud_egress_opt_in()
            )
        )

        # Any local provider must actually resolve to local / customer-controlled endpoints
        if is_local and _is_loopback_or_mesh_local(endpoint):
            dec = EgressDecision(
                allowed=True,
                classification=classification,
                provider_name=provider_name,
                is_local=True,
                reason=f"Sovereign local execution permitted for {classification.value}",
                cloud_fallback_permitted=False,
            )
            if self.audit_ledger is not None:
                self.audit_ledger.record_event(
                    event_type="EGRESS_DECISION",
                    classification=classification,
                    decision="ALLOWED_LOCAL",
                    task_id=task_id,
                    stage=stage,
                    provider=provider_name,
                    reason=dec.reason,
                )
            return dec

        # External / non-local egress evaluation
        deny_reason: Optional[str] = None
        if classification == DataClassification.PHI:
            deny_reason = f"PHI/ePHI cloud egress strictly prohibited (attempted provider={provider_name!r})"
        elif classification == DataClassification.CONFIDENTIAL and not self.allow_confidential_cloud:
            deny_reason = f"CONFIDENTIAL workload is local-only by default (attempted provider={provider_name!r})"
        elif classification == DataClassification.INTERNAL and not (self._internal_cloud_authorized() and self._cloud_egress_opt_in()):
            deny_reason = f"INTERNAL cloud egress requires explicit authorization (attempted provider={provider_name!r})"
        elif classification == DataClassification.PUBLIC and not self._cloud_egress_opt_in():
            deny_reason = f"Cloud egress disabled in local-first/zero-WAN mode (attempted provider={provider_name!r})"

        if deny_reason:
            if self.audit_ledger is not None:
                self.audit_ledger.record_event(
                    event_type="EGRESS_DECISION",
                    classification=classification,
                    decision="DENIED",
                    task_id=task_id,
                    stage=stage,
                    provider=provider_name,
                    reason=deny_reason,
                )
            if enforce:
                raise CloudEgressViolationError(deny_reason)
            return EgressDecision(
                allowed=False,
                classification=classification,
                provider_name=provider_name,
                is_local=is_local,
                reason=deny_reason,
                cloud_fallback_permitted=False,
            )

        dec = EgressDecision(
            allowed=True,
            classification=classification,
            provider_name=provider_name,
            is_local=is_local,
            reason=f"Explicitly authorized cloud egress for {classification.value}",
            cloud_fallback_permitted=cloud_fallback_ok,
        )
        if self.audit_ledger is not None:
            self.audit_ledger.record_event(
                event_type="EGRESS_DECISION",
                classification=classification,
                decision="ALLOWED_CLOUD",
                task_id=task_id,
                stage=stage,
                provider=provider_name,
                reason=dec.reason,
            )
        return dec


# ── Component 3: LocalModelPolicy ─────────────────────────────────────────────
DEFAULT_APPROVED_LOCAL_PROVIDERS: Tuple[str, ...] = ("ollama",)
DEFAULT_APPROVED_LOCAL_MODEL_PREFIXES: Tuple[str, ...] = (
    "athena",
    "amara",
    "quantumflex-partner",
    "qwen2.5-coder",
    "qwen3-coder",
    "devstral",
    "nomic-embed-text",
)
DEFAULT_APPROVED_PHI_NODES: Tuple[str, ...] = ("qfx-yoga", "g6pro", "localhost", "127.0.0.1")
DEFAULT_RESTRICTED_IDENTITY_ONLY_NODES: Tuple[str, ...] = ("qfx-pixel", "pixel-11-pro")


@dataclass(frozen=True)
class LocalPolicyDecision:
    allowed: bool
    reason: str
    classification: DataClassification
    provider_name: str
    model_name: str
    target_node: Optional[str]


class LocalModelPolicy:
    """
    Guarantees that sensitive/local-only workloads use approved sovereign local
    models on customer-controlled compute nodes (excluding mobile identity nodes
    such as Pixel from primary PHI processing).
    """

    def __init__(
        self,
        *,
        approved_providers: Sequence[str] = DEFAULT_APPROVED_LOCAL_PROVIDERS,
        approved_model_prefixes: Optional[Sequence[str]] = None,
        approved_phi_nodes: Sequence[str] = DEFAULT_APPROVED_PHI_NODES,
        restricted_nodes: Sequence[str] = DEFAULT_RESTRICTED_IDENTITY_ONLY_NODES,
        audit_ledger: Optional[PHIAuditLedger] = None,
    ) -> None:
        self.approved_providers = tuple(p.lower() for p in approved_providers)
        if approved_model_prefixes is not None:
            self.approved_model_prefixes = tuple(m.lower() for m in approved_model_prefixes)
        else:
            extra = [x.strip().lower() for x in os.environ.get("QUANTUMFLEX_APPROVED_LOCAL_MODELS", "").split(",") if x.strip()]
            self.approved_model_prefixes = tuple(dict.fromkeys([*DEFAULT_APPROVED_LOCAL_MODEL_PREFIXES, *extra]))
        self.approved_phi_nodes = tuple(n.lower() for n in approved_phi_nodes)
        self.restricted_nodes = tuple(n.lower() for n in restricted_nodes)
        self.audit_ledger = audit_ledger

    def validate(
        self,
        classification: DataClassification,
        *,
        provider_name: str,
        is_local: bool,
        model_name: str,
        target_node: Optional[str] = None,
        task_id: Optional[str] = None,
        stage: str = "local_model_policy",
        enforce: bool = True,
    ) -> LocalPolicyDecision:
        prov_norm = (provider_name or "").strip().lower()
        model_norm = (model_name or "").strip().lower()
        node_norm = (target_node or "").strip().lower() or None

        deny_reason: Optional[str] = None
        if not is_local or prov_norm not in self.approved_providers:
            deny_reason = f"Unapproved or non-local provider '{provider_name}' under LocalModelPolicy"
        elif not any(model_norm.startswith(prefix) for prefix in self.approved_model_prefixes):
            deny_reason = f"Local model '{model_name}' is not in approved local model allowlist"
        elif node_norm:
            if any(node_norm.startswith(r) for r in self.restricted_nodes) and classification in (DataClassification.PHI, DataClassification.CONFIDENTIAL):
                deny_reason = f"Node '{target_node}' is identity-only and prohibited for {classification.value} compute"
            elif classification == DataClassification.PHI and node_norm not in self.approved_phi_nodes:
                deny_reason = f"Node '{target_node}' is not an approved PHI processing node"

        if deny_reason:
            if self.audit_ledger is not None:
                self.audit_ledger.record_event(
                    event_type="LOCAL_MODEL_POLICY",
                    classification=classification,
                    decision="DENIED",
                    task_id=task_id,
                    stage=stage,
                    provider=provider_name,
                    model=model_name,
                    target_node=target_node,
                    reason=deny_reason,
                )
            if enforce:
                raise LocalPolicyViolationError(deny_reason)
            return LocalPolicyDecision(False, deny_reason, classification, provider_name, model_name, target_node)

        dec = LocalPolicyDecision(True, "Approved sovereign local model and node", classification, provider_name, model_name, target_node)
        if self.audit_ledger is not None and classification in (DataClassification.PHI, DataClassification.CONFIDENTIAL):
            self.audit_ledger.record_event(
                event_type="LOCAL_MODEL_POLICY",
                classification=classification,
                decision="ALLOWED",
                task_id=task_id,
                stage=stage,
                provider=provider_name,
                model=model_name,
                target_node=target_node,
                reason=dec.reason,
            )
        return dec


# ── Component 5: DataRetentionController ──────────────────────────────────────
DEFAULT_RETENTION_SECONDS: Dict[DataClassification, float] = {
    DataClassification.PUBLIC: 365 * 86400.0,
    DataClassification.INTERNAL: 180 * 86400.0,
    DataClassification.CONFIDENTIAL: 90 * 86400.0,
    DataClassification.PHI: 30 * 86400.0,
}


@dataclass
class TrackedArtifact:
    artifact_id: str
    path: Optional[Path]
    classification: DataClassification
    kind: str  # worktree | shared_memory | embedding | backup | log
    created_at: float
    expires_at: float
    purged: bool = False
    purged_at: Optional[float] = None
    memory_key: Optional[str] = None


class DataRetentionController:
    """
    Enforces customer-defined retention windows and secure deletion across
    worktrees, backups, embeddings, logs, and shared-memory entries.
    """

    def __init__(
        self,
        *,
        retention_seconds: Optional[Mapping[DataClassification, float]] = None,
        secure_wipe_before_unlink: bool = True,
        purge_phi_scratch_on_completion: bool = False,
        audit_ledger: Optional[PHIAuditLedger] = None,
        guard: Optional[DataClassificationGuard] = None,
    ) -> None:
        self.retention_seconds: Dict[DataClassification, float] = dict(DEFAULT_RETENTION_SECONDS)
        if retention_seconds:
            self.retention_seconds.update(retention_seconds)
        self.secure_wipe_before_unlink = secure_wipe_before_unlink
        self.purge_phi_scratch_on_completion = purge_phi_scratch_on_completion
        self.audit_ledger = audit_ledger
        self.guard = guard or DataClassificationGuard(audit_ledger=audit_ledger)
        self._artifacts: Dict[str, TrackedArtifact] = {}

    def register_artifact(
        self,
        *,
        artifact_id: str,
        classification: DataClassification,
        kind: str,
        path: Optional[Path] = None,
        memory_key: Optional[str] = None,
        created_at: Optional[float] = None,
        ttl_override_sec: Optional[float] = None,
    ) -> TrackedArtifact:
        now = time.time() if created_at is None else created_at
        ttl = ttl_override_sec if ttl_override_sec is not None else self.retention_seconds[classification]
        # Monotonic rule: re-registering cannot extend or downgrade an existing higher classification
        existing = self._artifacts.get(artifact_id)
        effective_cls = (
            max_classification(existing.classification, classification) if existing else classification
        )
        effective_ttl = min(ttl, self.retention_seconds[effective_cls]) if existing else ttl
        art = TrackedArtifact(
            artifact_id=artifact_id,
            path=Path(path) if path is not None else None,
            classification=effective_cls,
            kind=kind,
            created_at=now,
            expires_at=now + max(0.0, effective_ttl),
            memory_key=memory_key,
        )
        self._artifacts[artifact_id] = art
        return art

    def validate_backup_artifact(
        self,
        *,
        backup_path: Path | str,
        content: str,
        classification: DataClassification,
        task_id: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Prevents storing unredacted PHI/secret plaintext or routing backups to remote targets."""
        path_str = str(backup_path)
        scan = self.guard.classify(content, declared_classification=classification, stage="backup", task_id=task_id)
        if scan.classification in (DataClassification.PHI, DataClassification.CONFIDENTIAL):
            low = path_str.strip().lower()
            if low.startswith(("s3://", "gs://", "az://", "http://", "https://")):
                msg = f"Remote cloud backup destination '{path_str}' prohibited for {scan.classification.value}"
                if self.audit_ledger:
                    self.audit_ledger.record_event(
                        event_type="BACKUP_POLICY",
                        classification=scan.classification,
                        decision="DENIED",
                        task_id=task_id,
                        stage="backup",
                        reason=msg,
                    )
                return False, msg
        if scan.phi_detected:
            _, hit_count = sanitize_phi_text(content)
            if hit_count > 0:
                name = Path(path_str).name
                msg = f"Unredacted PHI tokens ({hit_count}) blocked from backup artifact '{name}'"
                if self.audit_ledger:
                    self.audit_ledger.record_event(
                        event_type="BACKUP_POLICY",
                        classification=scan.classification,
                        decision="DENIED",
                        task_id=task_id,
                        stage="backup",
                        reason=msg,
                    )
                return False, msg
        return True, "Backup artifact complies with PHI redaction policy"

    def prepare_embedding_text(
        self,
        text: str,
        tracker: LifecycleClassificationTracker,
        *,
        redact_for_index: bool = False,
    ) -> Tuple[str, DataClassification]:
        """Propagates classification to embedding inputs and optionally scrubs PHI before indexing."""
        cls = tracker.record_stage("embedding", text)
        if cls == DataClassification.PHI and redact_for_index:
            scrubbed, _ = sanitize_phi_text(text)
            return scrubbed, cls
        return text, cls

    @staticmethod
    def _zero_file(file_path: Path) -> None:
        if file_path.is_file() and not file_path.is_symlink():
            try:
                size = file_path.stat().st_size
                with open(file_path, "r+b") as f:
                    f.write(b"\x00" * size)
                    f.flush()
            except Exception:
                pass

    def _wipe_path(self, target: Path) -> None:
        if not target.exists():
            return
        if target.is_dir():
            if self.secure_wipe_before_unlink:
                for p in target.rglob("*"):
                    self._zero_file(p)
            shutil.rmtree(target, ignore_errors=True)
        else:
            if self.secure_wipe_before_unlink:
                self._zero_file(target)
            target.unlink(missing_ok=True)

    def purge_expired(
        self,
        *,
        now: Optional[float] = None,
        memory_purge_fn: Optional[Callable[[str], None]] = None,
    ) -> List[str]:
        cutoff = time.time() if now is None else now
        purged_ids: List[str] = []
        for art_id, art in self._artifacts.items():
            if art.purged:
                continue
            if cutoff >= art.expires_at:
                if art.path is not None:
                    self._wipe_path(art.path)
                if art.memory_key and memory_purge_fn is not None:
                    memory_purge_fn(art.memory_key)
                art.purged = True
                art.purged_at = cutoff
                purged_ids.append(art_id)
                if self.audit_ledger is not None:
                    self.audit_ledger.record_event(
                        event_type="RETENTION_PURGE",
                        classification=art.classification,
                        decision="PURGED",
                        task_id=art_id,
                        stage=art.kind,
                        reason=f"Retention TTL expired for {art.kind} ({art.classification.value})",
                    )
        return purged_ids

    def list_active(self) -> List[TrackedArtifact]:
        return [a for a in self._artifacts.values() if not a.purged]
