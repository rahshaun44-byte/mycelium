# mcp_layer/autonomous_swe_pipeline.py
"""
QuantumFlex Autonomous Software Engineering Pipeline (Phase V3.1)
==================================================================
Coordinates the end-to-end lifecycle of autonomous software development:
1. Directive Ingestion & Planning (Amara Orchestrator -> Athena Architect)
2. Isolated Sandboxed Worktree Provisioning (WorktreeTransactionManager)
3. Test-Driven Development & Implementation (Qwen Developer)
4. Isolated Test Runner & Execution (Subprocess in sandbox)
5. Bounded Self-Correction & Rework Loop (Up to MAX_REWORK_ATTEMPTS)
6. Independent Verification & Quality Gate (Amara Reviewer + Athena Evaluator)
7. Controlled Git Integration & Approval Gating (ApprovalManager HMAC)
8. Cryptographic Engineering Audit Ledger (logs/engineering_audit_ledger.jsonl)

Non-Negotiable Invariants:
1. Separation of Duties: Authoring models NEVER approve or review their own code.
2. Sandboxed Execution: Code NEVER runs directly on production hosts.
3. Zero-Drop Rework Loop: Bounded repair attempts with full defect history.
4. Authorization Membrane: Git commits require verification digests.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from mcp_layer.ast_guard import ASTGuard, ASTViolationType, ast_guard
from mcp_layer.autonomous_verifier import AutonomousVerifier, VerificationVerdict, autonomous_verifier
from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.execution.filesystem_executor import FilesystemExecutor
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.mesh_router import InferenceResult, MeshRouter, mesh_router
from mcp_layer.providers.autonomous_failure_recovery import AutonomousFailureRecoveryEngine
from mcp_layer.providers.base import GenerationResult, ProviderConfigError, ProviderRole
from mcp_layer.providers.independent_verifier import IndependentVerificationAgent
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.providers.oracle_auditor import OracleAuditor, OracleAuditResult, OracleVerdict
from mcp_layer.providers import sampling_policy
from mcp_layer.providers.provider_registry import ProviderRegistry
from mcp_layer.providers.qa_test_architect import QATestArchitect
from mcp_layer.reference_oracle import ReferenceOracle, reference_oracle
from mcp_layer.security.data_classification_guard import (
    DataClassification,
    DataClassificationGuard,
    DataRetentionController,
    EgressPolicyEnforcer,
    LifecycleClassificationTracker,
    LocalModelPolicy,
    PHIAuditLedger,
    sanitize_phi_structure,
    sanitize_phi_text,
)
from mcp_layer.shared_working_memory import SharedWorkingMemory, shared_working_memory

logger = logging.getLogger("qflex.swe_pipeline")

DEFAULT_SWE_AUDIT_LOG = Path(
    os.environ.get("QF_SWE_AUDIT_LOG", "/home/quant/mycelium/logs/engineering_audit_ledger.jsonl")
)

MAX_REWORK_ATTEMPTS = 3


from enum import Enum

class FailureClassification(str, Enum):
    TEST_DEFECT = "TEST_DEFECT"
    IMPLEMENTATION_DEFECT = "IMPLEMENTATION_DEFECT"
    TIMEOUT_OR_HANG = "TIMEOUT_OR_HANG"
    DEPENDENCY_ERROR = "DEPENDENCY_ERROR"
    TEST_ORACLE_CONTAMINATION = "TEST_ORACLE_CONTAMINATION"
    UNKNOWN_FAILURE = "UNKNOWN_FAILURE"


@dataclass
class DiagnosticReport:
    classification: FailureClassification
    confidence: float
    failing_file: Optional[str]
    failing_line: Optional[int]
    recommended_agent: str
    evidence: str
    traceback_snippet: str


@dataclass
class ReworkAttempt:
    attempt_number: int
    test_stdout: str
    test_stderr: str
    rework_prompt: str
    fixed_code_snippet: str
    passed: bool
    duration_ms: float
    diagnostic: Optional[DiagnosticReport] = None


@dataclass
class SWEPipelineReport:
    task_id: str
    directive: str
    worktree_path: str
    branch_name: str
    tests_passed: bool
    rework_attempts: int
    verification_verdict: VerificationVerdict
    commit_hash: Optional[str] = None
    audit_digest: str = ""
    rework_history: List[ReworkAttempt] = field(default_factory=list)
    total_duration_ms: float = 0.0
    ast_guarded: bool = True
    oracle_prevalidated: bool = False
    oracle_verdict: str = OracleVerdict.VALID.value
    oracle_audit: Optional[Dict[str, Any]] = None
    provider_telemetry: Dict[str, Any] = field(default_factory=dict)
    data_classification: str = DataClassification.PUBLIC.value
    downgrade_attempts_blocked: int = 0
    phi_redactions_applied: int = 0
    qa_coverage: Optional[Dict[str, Any]] = None
    independent_verification: Optional[Dict[str, Any]] = None
    recovery_diagnostics: List[Dict[str, Any]] = field(default_factory=list)
    qa_before_developer: bool = True
    # v3.6.6: rework attempts whose repair returned the prior draft byte for byte.
    duplicate_repair_attempts: List[int] = field(default_factory=list)

    @property
    def distinct_rework_attempts(self) -> int:
        """Rework attempts that actually produced a new draft (duplicates use budget, add nothing)."""
        return max(0, self.rework_attempts - len(self.duplicate_repair_attempts))

    @property
    def fully_certified(self) -> bool:
        return self.tests_passed and self.verification_verdict.verified

    def to_verification_contract(
        self,
        *,
        hidden_tests_passed: Optional[bool] = None,
        workspace_clean: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Builds the provider-independent v3.5+ verification contract record."""
        tel = self.provider_telemetry or {}
        audit = self.oracle_audit or {}
        cls_val = self.data_classification or DataClassification.PUBLIC.value
        cloud_permitted = (
            bool(tel["cloud_egress_permitted"])
            if "cloud_egress_permitted" in tel
            else cls_val == DataClassification.PUBLIC.value
        )
        return {
            "task_id": self.task_id,
            "architect_provider": tel.get("architect_provider", "ollama"),
            "developer_provider": tel.get("developer_provider", "ollama"),
            "qa_provider": tel.get("qa_provider", "ollama"),
            "oracle_auditor_provider": tel.get("oracle_auditor_provider", "ollama"),
            "verification_provider": "local",
            "oracle_verdict": self.oracle_verdict,
            "oracle_disagreement": bool(audit.get("oracle_disagreement", False)),
            "ast_guard_passed": self.ast_guarded,
            "public_tests_passed": self.tests_passed,
            "hidden_tests_passed": hidden_tests_passed,
            "workspace_clean": workspace_clean,
            "commit_created": self.commit_hash is not None,
            "models": {
                "architect": tel.get("architect_model", ""),
                "developer": tel.get("developer_model", ""),
                "qa": tel.get("qa_model", ""),
                "oracle_auditor": tel.get("oracle_auditor_model", ""),
                "verification": self.verification_verdict.evaluator_model,
            },
            "fallbacks_used": list(tel.get("fallbacks_used", [])),
            "data_classification": cls_val,
            "cloud_egress_permitted": cloud_permitted,
            "downgrade_attempts_blocked": self.downgrade_attempts_blocked,
            "qa_before_developer": self.qa_before_developer,
            "qa_coverage_passed": (
                bool(self.qa_coverage.get("passed")) if self.qa_coverage is not None else None
            ),
            "verifier_weight_diverse": (
                bool(self.independent_verification.get("weight_independent_verification"))
                if self.independent_verification is not None
                else None
            ),
        }


class AutonomousSWEPipeline:
    """
    End-to-end Autonomous Software Engineering Pipeline for QuantumFlex.
    """

    def __init__(
        self,
        router: Optional[MeshRouter] = None,
        tx_manager: Optional[WorktreeTransactionManager] = None,
        verifier: Optional[AutonomousVerifier] = None,
        memory: Optional[SharedWorkingMemory] = None,
        ast_guard_inst: Optional[ASTGuard] = None,
        reference_oracle_inst: Optional[ReferenceOracle] = None,
        provider_registry: Optional[ProviderRegistry] = None,
        oracle_auditor: Optional[OracleAuditor] = None,
        audit_log: Path = DEFAULT_SWE_AUDIT_LOG,
        workspace_root: Path = Path("/home/quant/mycelium"),
        phi_ledger: Optional[PHIAuditLedger] = None,
        data_guard: Optional[DataClassificationGuard] = None,
        egress_enforcer: Optional[EgressPolicyEnforcer] = None,
        local_model_policy: Optional[LocalModelPolicy] = None,
        retention_controller: Optional[DataRetentionController] = None,
        classification_state_dir: Optional[Path] = None,
        qa_architect: Optional[QATestArchitect] = None,
        independent_verifier: Optional[IndependentVerificationAgent] = None,
        recovery_engine: Optional[AutonomousFailureRecoveryEngine] = None,
        enforce_qa_coverage_gate: bool = False,
        qa_before_developer: bool = True,
        enforce_weight_diversity: bool = False,
        run_llm_verifier_review: bool = False,
        deterministic_qa_repair: bool = False,
        default_timeout_sec: Optional[float] = None,
    ) -> None:
        self.router = router or mesh_router
        self.workspace_root = workspace_root.resolve()
        self.tx_manager = tx_manager or WorktreeTransactionManager(workspace_root=self.workspace_root)
        self.verifier = verifier or autonomous_verifier
        self.memory = memory or shared_working_memory
        self.ast_guard = ast_guard_inst or ast_guard
        self.reference_oracle = reference_oracle_inst or reference_oracle
        self.audit_log = Path(audit_log)
        self.classification_state_dir = (
            Path(classification_state_dir)
            if classification_state_dir is not None
            else self.audit_log.parent / f"{self.audit_log.stem}_classification_state"
        )
        if provider_registry is not None:
            self.provider_registry = provider_registry
            self.phi_ledger = phi_ledger or self.provider_registry.phi_audit_ledger
            self.data_guard = data_guard or self.provider_registry.classification_guard
            self.egress_enforcer = egress_enforcer or self.provider_registry.egress_enforcer
            self.local_model_policy = local_model_policy or self.provider_registry.local_model_policy
        else:
            self.phi_ledger = phi_ledger or PHIAuditLedger()
            self.data_guard = data_guard or DataClassificationGuard(audit_ledger=self.phi_ledger)
            self.egress_enforcer = egress_enforcer or EgressPolicyEnforcer(audit_ledger=self.phi_ledger)
            self.local_model_policy = local_model_policy or LocalModelPolicy(audit_ledger=self.phi_ledger)
            # Bind the default local Ollama provider to self.router so existing
            # router injections and mesh failover remain preserved.
            self.provider_registry = ProviderRegistry(
                providers={"ollama": OllamaProvider(router=self.router)},
                phi_audit_ledger=self.phi_ledger,
                classification_guard=self.data_guard,
                egress_enforcer=self.egress_enforcer,
                local_model_policy=self.local_model_policy,
            )
        self.retention_controller = retention_controller or DataRetentionController(
            audit_ledger=self.phi_ledger,
            guard=self.data_guard,
            manifest_path=self.audit_log.parent / f"{self.audit_log.stem}_retention_manifest.json",
        )
        self.oracle_auditor = oracle_auditor or OracleAuditor(
            provider_registry=self.provider_registry,
            reference_oracle_inst=self.reference_oracle,
            ast_guard_inst=self.ast_guard,
        )
        self.enforce_qa_coverage_gate = bool(enforce_qa_coverage_gate)
        self.qa_before_developer = bool(qa_before_developer)
        self.enforce_weight_diversity = bool(enforce_weight_diversity)
        self.deterministic_qa_repair = bool(deterministic_qa_repair)
        self.default_timeout_sec = float(
            default_timeout_sec
            if default_timeout_sec is not None
            else os.environ.get("QUANTUMFLEX_PIPELINE_TIMEOUT_SEC", "240.0")
        )
        self.qa_architect = qa_architect or QATestArchitect()
        self.independent_verifier = independent_verifier or IndependentVerificationAgent(
            provider_registry=self.provider_registry,
            ast_guard=self.ast_guard,
            deterministic_verifier=self.verifier,
            run_llm_review=run_llm_verifier_review,
            enforce_weight_diversity=self.enforce_weight_diversity,
        )
        self.recovery_engine = recovery_engine or AutonomousFailureRecoveryEngine()

    def diagnose_test_failure(
        self,
        test_run: Dict[str, Any],
        target_file_rel: str,
        test_file_rel: str,
    ) -> DiagnosticReport:
        """
        Phase 1: Deterministic Traceback & Attribution Engine (P0).
        Classifies failure into TEST_DEFECT, IMPLEMENTATION_DEFECT, TIMEOUT_OR_HANG,
        DEPENDENCY_ERROR, or UNKNOWN_FAILURE with actionable evidence.
        """
        import re
        status = test_run.get("status", "")
        stdout = test_run.get("stdout", "")
        stderr = test_run.get("stderr", "")
        combined = f"{stdout}\n{stderr}".strip()
        test_file_name = Path(test_file_rel).name
        target_file_name = Path(target_file_rel).name

        # 1. Check for TIMEOUT_OR_HANG
        if status == "TIMEOUT" or "timed out after" in combined or "TIMEOUT ERROR" in combined:
            return DiagnosticReport(
                classification=FailureClassification.TIMEOUT_OR_HANG,
                confidence=0.95,
                failing_file=target_file_rel,
                failing_line=None,
                recommended_agent="qwen_dev",
                evidence=f"Subprocess timed out: {test_run.get('error', 'Execution hang/infinite loop')}",
                traceback_snippet=combined[-800:] if combined else "Timeout without subprocess traceback",
            )

        # 2. Check for DEPENDENCY_ERROR
        if "ModuleNotFoundError: No module named" in combined:
            m = re.search(r"ModuleNotFoundError: No module named ['\"]([^'\"]+)['\"]", combined)
            missing = m.group(1) if m else "unknown"
            if missing not in Path(target_file_rel).stem:
                return DiagnosticReport(
                    classification=FailureClassification.DEPENDENCY_ERROR,
                    confidence=0.90,
                    failing_file=test_file_rel,
                    failing_line=None,
                    recommended_agent="qwen_test",
                    evidence=f"Missing external dependency: {missing}",
                    traceback_snippet=combined[-800:],
                )

        # 3. Check for TEST_DEFECT
        # Collection errors, syntax errors in test file, fixture errors, missing imports, or empty test suite (Exit code 5)
        exit_code = test_run.get("exit_code")
        is_empty_suite = (exit_code == 5) or ("collected 0 items" in combined) or ("no tests ran" in combined)
        is_collection_err = "ERROR collecting" in combined
        has_test_syntax = "SyntaxError" in combined and test_file_name in combined
        has_fixture_err = "fixture" in combined and "not found" in combined
        has_test_name_err = test_file_name in combined and ("NameError:" in combined or "ImportError:" in combined)
        
        # Check if traceback points to test file asserting private attributes
        has_private_assert = (
            "AssertionError" in combined
            and test_file_name in combined
            and ("assert" in combined and ("_items" in combined or "._" in combined or ".items ==" in combined))
        )

        if is_empty_suite or is_collection_err or has_test_syntax or has_fixture_err or has_test_name_err or has_private_assert:
            # Locate failing line in test file if possible
            line_num = None
            m_line = re.search(rf"{re.escape(test_file_name)}:(\d+):", combined)
            if m_line:
                line_num = int(m_line.group(1))

            evidence_items = []
            if is_empty_suite:
                evidence_items.append(f"Empty test suite (Exit {exit_code}): No pytest test functions (def test_*) collected in {test_file_name}")
            if is_collection_err:
                evidence_items.append("Pytest collection error in test harness")
            if has_test_syntax:
                evidence_items.append(f"SyntaxError in {test_file_name}")
            if has_fixture_err:
                evidence_items.append("Missing or unrequested pytest fixture")
            if has_test_name_err:
                evidence_items.append(f"NameError/ImportError in {test_file_name}")
            if has_private_assert:
                evidence_items.append("Test asserted private implementation detail instead of public API")

            return DiagnosticReport(
                classification=FailureClassification.TEST_DEFECT,
                confidence=0.90,
                failing_file=test_file_rel,
                failing_line=line_num,
                recommended_agent="qwen_test",
                evidence="; ".join(evidence_items),
                traceback_snippet=combined[-1000:],
            )

        # 4. Check for IMPLEMENTATION_DEFECT
        # Traceback originated or terminated inside target_file
        has_impl_traceback = target_file_name in combined
        has_assertion_fail = "AssertionError" in combined or "assert" in combined
        has_runtime_exc = any(
            exc in combined for exc in ["IndexError", "ValueError", "TypeError", "KeyError", "ZeroDivisionError", "AttributeError"]
        )

        if has_impl_traceback or has_assertion_fail or has_runtime_exc:
            # v3.6.5: the deepest frame in the implementation file itself. The old unanchored
            # search for "merkle_tree.py:N:" matched inside "tests/test_merkle_tree.py:N:" (pytest
            # prints the test frame first), so every diagnosed "implementation" line before
            # v3.6.5 was the failing test's line.
            line_num = None
            impl_frames = re.findall(rf"(?<![\w.\-]){re.escape(target_file_name)}:(\d+):", combined)
            if impl_frames:
                line_num = int(impl_frames[-1])

            evidence = "Assertion failure or exception encountered during test execution"
            if has_impl_traceback:
                evidence = f"Exception originated in {target_file_name}"

            return DiagnosticReport(
                classification=FailureClassification.IMPLEMENTATION_DEFECT,
                confidence=0.85,
                failing_file=target_file_rel,
                failing_line=line_num,
                recommended_agent="qwen_dev",
                evidence=evidence,
                traceback_snippet=combined[-1000:],
            )

        # 5. Default: UNKNOWN_FAILURE
        return DiagnosticReport(
            classification=FailureClassification.UNKNOWN_FAILURE,
            confidence=0.40,
            failing_file=None,
            failing_line=None,
            recommended_agent="qwen_dev",
            evidence="Ambiguous error output; unable to attribute conclusively",
            traceback_snippet=combined[-1000:],
        )

    def _evaluator_identity(self) -> Tuple[str, str]:
        ver_cfg = self.provider_registry.role_configs[ProviderRole.VERIFICATION]
        return (ver_cfg.model or ver_cfg.local_model, "qfx-yoga")

    @staticmethod
    def _sanitize_if_phi(text: str, classification: str | DataClassification) -> Tuple[str, int]:
        cls_val = classification.value if isinstance(classification, DataClassification) else str(classification)
        if cls_val == DataClassification.PHI.value and text:
            return sanitize_phi_text(text)
        return text, 0

    def _cloud_permitted_for(self, cls: DataClassification) -> bool:
        if cls == DataClassification.PHI:
            return False
        if cls == DataClassification.CONFIDENTIAL:
            return bool(self.egress_enforcer.allow_confidential_cloud)
        if cls == DataClassification.INTERNAL:
            return bool(self.egress_enforcer.allow_internal_cloud)
        return True

    def _purge_phi_scratch(self, clean_task_id: str, wt_path: Optional[Path]) -> None:
        if wt_path is not None:
            self.retention_controller.cleanup_worktree_caches(wt_path)
            self.retention_controller.register_artifact(
                artifact_id=f"wt::{clean_task_id}",
                classification=DataClassification.PHI,
                kind="worktree",
                path=wt_path,
                ttl_override_sec=0.0,
            )
        self.retention_controller.register_artifact(
            artifact_id=f"mem::{clean_task_id}::plan",
            classification=DataClassification.PHI,
            kind="shared_memory",
            memory_key=f"swe::{clean_task_id}::plan",
            ttl_override_sec=0.0,
        )
        self.retention_controller.purge_expired(
            now=time.time() + 1.0,
            memory_purge_fn=lambda k: self.memory._store.pop(k, None) if hasattr(self.memory, "_store") else None,
        )

    def _abort_report(
        self,
        *,
        task_id: str,
        directive: str,
        worktree_path: str,
        branch_name: str,
        summary: str,
        t0: float,
        ast_guarded: bool,
        oracle_prevalidated: bool,
        oracle_verdict: str,
        oracle_audit: Optional[Dict[str, Any]] = None,
        provider_telemetry: Optional[Dict[str, Any]] = None,
        data_classification: str = DataClassification.PUBLIC.value,
        downgrade_attempts_blocked: int = 0,
        phi_redactions_applied: int = 0,
        qa_coverage: Optional[Dict[str, Any]] = None,
        independent_verification: Optional[Dict[str, Any]] = None,
        recovery_diagnostics: Optional[List[Dict[str, Any]]] = None,
        qa_before_developer: bool = True,
    ) -> SWEPipelineReport:
        eval_model, eval_node = self._evaluator_identity()
        safe_directive, d_hits = self._sanitize_if_phi(directive, data_classification)
        safe_summary, s_hits = self._sanitize_if_phi(summary, data_classification)
        safe_oracle_audit = (
            sanitize_phi_structure(oracle_audit)
            if (oracle_audit is not None and data_classification == DataClassification.PHI.value)
            else oracle_audit
        )
        safe_tel = (
            sanitize_phi_structure(provider_telemetry or {})
            if data_classification == DataClassification.PHI.value
            else (provider_telemetry or {})
        )
        safe_qa_cov = (
            sanitize_phi_structure(qa_coverage)
            if (qa_coverage is not None and data_classification == DataClassification.PHI.value)
            else qa_coverage
        )
        safe_indep = (
            sanitize_phi_structure(independent_verification)
            if (independent_verification is not None and data_classification == DataClassification.PHI.value)
            else independent_verification
        )
        safe_rec = (
            sanitize_phi_structure(recovery_diagnostics or [])
            if data_classification == DataClassification.PHI.value
            else list(recovery_diagnostics or [])
        )
        if data_classification == DataClassification.PHI.value and self.retention_controller.purge_phi_scratch_on_completion:
            self._purge_phi_scratch(task_id, Path(worktree_path) if worktree_path else None)
        return SWEPipelineReport(
            task_id=task_id,
            directive=safe_directive,
            worktree_path=worktree_path,
            branch_name=branch_name,
            tests_passed=False,
            rework_attempts=0,
            verification_verdict=VerificationVerdict(
                verified=False,
                score=0.0,
                evaluator_model=eval_model,
                evaluator_node=eval_node,
                summary=safe_summary,
            ),
            commit_hash=None,
            audit_digest="",
            total_duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
            ast_guarded=ast_guarded,
            oracle_prevalidated=oracle_prevalidated,
            oracle_verdict=oracle_verdict,
            oracle_audit=safe_oracle_audit,
            provider_telemetry=safe_tel,
            data_classification=data_classification,
            downgrade_attempts_blocked=downgrade_attempts_blocked,
            phi_redactions_applied=phi_redactions_applied + d_hits + s_hits,
            qa_coverage=safe_qa_cov,
            independent_verification=safe_indep,
            recovery_diagnostics=safe_rec,
            qa_before_developer=qa_before_developer,
        )

    async def execute_task(
        self,
        task_id: str,
        directive: str,
        target_file_rel: str,
        test_file_rel: str,
        component_name: Optional[str] = None,
        test_command: Optional[List[str]] = None,
        max_rework_attempts: int = MAX_REWORK_ATTEMPTS,
        data_classification: Optional[Any] = None,
    ) -> SWEPipelineReport:
        t0 = time.monotonic()
        clean_task_id = "".join(c for c in task_id if c.isalnum() or c in ("-", "_"))
        tracker: Optional[LifecycleClassificationTracker] = None
        redaction_state: Dict[str, int] = {"count": 0}
        wt_ref: Dict[str, Optional[Path]] = {"path": None}
        try:
            tracker = LifecycleClassificationTracker(
                task_id=clean_task_id,
                guard=self.data_guard,
                initial_classification=data_classification,
                audit_ledger=self.phi_ledger,
                state_path=self.classification_state_dir / f"{clean_task_id}.json",
            )
            tracker.record_stage(
                "ingress",
                directive,
                declared_classification=data_classification,
                actor="user",
            )
            return await self._execute_task_internal(
                clean_task_id=clean_task_id,
                directive=directive,
                target_file_rel=target_file_rel,
                test_file_rel=test_file_rel,
                component_name=component_name,
                test_command=test_command,
                max_rework_attempts=max_rework_attempts,
                t0=t0,
                tracker=tracker,
                redaction_state=redaction_state,
                wt_ref=wt_ref,
            )
        except Exception as exc:
            cls_val = tracker.classification.value if tracker is not None else DataClassification.PHI.value
            downgrades = tracker.downgrade_attempts if tracker is not None else 0
            safe_exc, _ = self._sanitize_if_phi(str(exc), cls_val)
            logger.error("[SWE-PIPELINE] Execution failed for task %s: %s", clean_task_id, safe_exc)
            wt_str = str(wt_ref["path"]) if wt_ref["path"] is not None else ""
            if cls_val == DataClassification.PHI.value and wt_ref["path"] is not None:
                self.retention_controller.cleanup_worktree_caches(wt_ref["path"])
            return self._abort_report(
                task_id=clean_task_id,
                directive=directive,
                worktree_path=wt_str,
                branch_name="",
                summary=f"Task aborted: {safe_exc}",
                t0=t0,
                ast_guarded=False,
                oracle_prevalidated=False,
                oracle_verdict=OracleVerdict.INVALID_TEST.value,
                provider_telemetry={
                    "configured": self.provider_registry.provider_map(),
                    "data_classification": cls_val,
                    "cloud_egress_permitted": (
                        self._cloud_permitted_for(tracker.classification) if tracker is not None else False
                    ),
                },
                data_classification=cls_val,
                downgrade_attempts_blocked=downgrades,
                phi_redactions_applied=redaction_state["count"],
            )

    async def _execute_task_internal(
        self,
        clean_task_id: str,
        directive: str,
        target_file_rel: str,
        test_file_rel: str,
        component_name: Optional[str],
        test_command: Optional[List[str]],
        max_rework_attempts: int,
        t0: float,
        tracker: Optional[LifecycleClassificationTracker] = None,
        redaction_state: Optional[Dict[str, int]] = None,
        wt_ref: Optional[Dict[str, Optional[Path]]] = None,
    ) -> SWEPipelineReport:
        if tracker is None:
            tracker = LifecycleClassificationTracker(
                task_id=clean_task_id,
                guard=self.data_guard,
                audit_ledger=self.phi_ledger,
                state_path=self.classification_state_dir / f"{clean_task_id}.json",
            )
            tracker.record_stage("ingress", directive, actor="user")
        if redaction_state is None:
            redaction_state = {"count": 0}
        # v3.6.5: the Developer's seed is unique per (run, attempt); judges keep the fixed seed.
        sampling_run_index = sampling_policy.run_index_from_task_id(clean_task_id)

        # Step 0: Enforce Provider Fabric invariants (I1 local verification, I2 independent auditor)
        self.provider_registry.assert_valid()

        # Refresh local mesh registry state (non-fatal if standalone/mocked)
        try:
            await self.router.registry.refresh_once()
        except Exception as ref_err:
            logger.debug("[SWE-PIPELINE] Initial mesh refresh note: %s", ref_err)

        tel_state: Dict[str, Any] = {
            "configured": self.provider_registry.provider_map(),
            "fallbacks_used": [],
            "role_calls": [],
            "data_classification": tracker.classification.value,
            "cloud_egress_permitted": self._cloud_permitted_for(tracker.classification),
        }

        def _track(role: ProviderRole, res: GenerationResult) -> None:
            tel_state[f"{role.value}_provider"] = res.provider
            tel_state[f"{role.value}_model"] = res.model
            if res.fallback_used:
                tel_state["fallbacks_used"].append(
                    {"role": role.value, "model": res.model, "reason": res.fallback_reason}
                )
            call = res.telemetry()
            if (res.details or {}).get("sampling_options"):
                call["sampling_options"] = res.details["sampling_options"]
            tel_state["role_calls"].append(call)

        # v3.6.5 draft recorder (opt-in via QF_SWE_DRAFT_DIR; never for PHI): every Developer
        # draft and every public-test result, so rework diversity can be measured afterwards.
        draft_root = os.environ.get("QF_SWE_DRAFT_DIR", "").strip()
        draft_dir: Optional[Path] = Path(draft_root) / clean_task_id if draft_root else None
        saved_test_digest: Dict[str, Optional[str]] = {"sha": None}

        def _drafts_enabled() -> bool:
            return draft_dir is not None and tracker.classification != DataClassification.PHI

        def _draft_event(event: Dict[str, Any]) -> None:
            draft_dir.mkdir(parents=True, exist_ok=True)
            with open(draft_dir / "attempts.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": time.time(), **event}, sort_keys=True) + "\n")

        def _save_draft(attempt: int, kind: str, code: str, res: GenerationResult) -> None:
            if not _drafts_enabled():
                return
            name = f"attempt_{attempt}_{kind}.py"
            draft_dir.mkdir(parents=True, exist_ok=True)
            (draft_dir / name).write_text(code, encoding="utf-8")
            _draft_event({
                "event": "draft", "attempt": attempt, "kind": kind, "file": name,
                "sha256": hashlib.sha256(code.encode("utf-8")).hexdigest(),
                "model": res.model, "node": res.target_node, "latency_ms": res.latency_ms,
                "output_tokens": res.output_tokens,
                "sampling_options": (res.details or {}).get("sampling_options"),
            })

        def _save_test_result(attempt: int, test_code: str, run: Dict[str, Any]) -> None:
            if not _drafts_enabled():
                return
            sha = hashlib.sha256(test_code.encode("utf-8")).hexdigest()
            if sha != saved_test_digest["sha"]:
                draft_dir.mkdir(parents=True, exist_ok=True)
                (draft_dir / f"public_tests_at_attempt_{attempt}.py").write_text(test_code, encoding="utf-8")
                saved_test_digest["sha"] = sha
            out = f"{run.get('stdout', '')}\n{run.get('stderr', '')}"
            _draft_event({
                "event": "public_tests", "attempt": attempt, "status": run.get("status"),
                "exit_code": run.get("exit_code"), "tests_sha256": sha,
                "failure_signature": [list(x) for x in sampling_policy.failure_signature(out)],
                "output_tail": out[-3000:],
            })

        # Step 0.5: Resolve component name if not explicitly provided
        module_name = Path(target_file_rel).stem
        if not component_name:
            import re
            m = re.search(r"class\s+`?([A-Za-z0-9_]+)`?", directive)
            if m:
                component_name = m.group(1)
            else:
                m2 = re.search(r"`([A-Z][A-Za-z0-9_]+)(?:\([^\)]*\))?`", directive)
                if m2:
                    component_name = m2.group(1)
                else:
                    component_name = "".join(part.capitalize() for part in module_name.split("_"))

        # Step 1: Provision Isolated Worktree Sandbox
        logger.info("[SWE-PIPELINE] Provisioning isolated worktree for task %s (%s)...", clean_task_id, component_name)
        wt_info = self.tx_manager.create_worktree(clean_task_id)
        wt_path = Path(wt_info["worktree_path"])
        if wt_ref is not None:
            wt_ref["path"] = wt_path
        branch_name = wt_info["branch"]
        self.retention_controller.register_artifact(
            artifact_id=f"wt::{clean_task_id}",
            classification=tracker.classification,
            kind="worktree",
            path=wt_path,
        )

        target_file_path = wt_path / target_file_rel
        test_file_path = wt_path / test_file_rel

        # Step 2: Architect plans the implementation (routed by ProviderRole.ARCHITECT)
        safe_log_dir, _ = self._sanitize_if_phi(directive, tracker.classification)
        logger.info("[SWE-PIPELINE] Architect planning for directive: %s", safe_log_dir)
        plan_res = await self.provider_registry.generate_for_role(
            ProviderRole.ARCHITECT,
            prompt=f"Architectural Plan for directive: {directive}\nIn 3 concise bullet points, define the class methods and edge-case invariants. Keep response under 150 words.",
            timeout_sec=self.default_timeout_sec,
            task_id=clean_task_id,
            agent_id=f"{clean_task_id}::athena_planner",
            classification_context=tracker,
        )
        _track(ProviderRole.ARCHITECT, plan_res)
        plan_text = plan_res.text
        tracker.record_stage("athena_retrieval", plan_text, actor="architect")
        _, _ = self.retention_controller.prepare_embedding_text(
            plan_text, tracker, redact_for_index=(tracker.classification == DataClassification.PHI)
        )

        # Record in Shared Working Memory (sanitized when classified PHI)
        tracker.record_stage("shared_memory", {"plan": plan_text, "directive": directive}, actor="pipeline")
        mem_plan, c_plan = self._sanitize_if_phi(plan_text, tracker.classification)
        mem_directive, c_dir = self._sanitize_if_phi(directive, tracker.classification)
        redaction_state["count"] += c_plan + c_dir
        self.memory.set(
            key=f"swe::{clean_task_id}::plan",
            value={"plan": mem_plan, "directive": mem_directive},
            origin_node=plan_res.target_node or plan_res.provider,
            origin_model=plan_res.model,
            classification=tracker.classification.value,
        )
        self.retention_controller.register_artifact(
            artifact_id=f"mem::{clean_task_id}::plan",
            classification=tracker.classification,
            kind="shared_memory",
            memory_key=f"swe::{clean_task_id}::plan",
        )

        # Step 2.5: Extract Specification Contract deterministically from Directive (blind to Developer code)
        spec_contract = self.qa_architect.extract_specification_contract(
            directive=directive,
            component_name=component_name,
            module_name=module_name,
        )

        # Standard header ensuring target module resolution
        import_stmt = (
            f"import sys\n"
            f"from pathlib import Path\n"
            f"_src_dir = str((Path(__file__).parent.parent / '{Path(target_file_rel).parent}').resolve())\n"
            f"if _src_dir not in sys.path:\n"
            f"    sys.path.insert(0, _src_dir)\n"
            f"from {module_name} import *\n\n"
        )

        def _ensure_test_imports(t_code: str) -> str:
            cleaned = t_code.strip()
            if "sys.path.insert" not in cleaned:
                lines = [l for l in cleaned.splitlines() if not l.startswith(f"from {module_name} import")]
                return import_stmt + "\n".join(lines).strip()
            return cleaned

        async def _run_developer_phase(attempt: int = 0, extra_guidance: str = "") -> Tuple[str, str, str]:
            if attempt == 0:
                logger.info("[SWE-PIPELINE] Developer generating initial implementation for %s...", component_name)
            else:
                logger.info("[SWE-PIPELINE] Developer regenerating %s from scratch (attempt %d)...", component_name, attempt)
            methods_summary = "\n".join(
                f"- `{m.signature}`" + (f" ({m.notes})" if m.notes else "")
                for m in spec_contract.methods
            )
            api_section = (
                f"Public API Contract:\n- Constructor: `{spec_contract.constructor_sig}`\n{methods_summary}\n"
                if methods_summary
                else ""
            )
            exc_section = (
                f"- Required exceptions: {', '.join(spec_contract.explicit_exceptions)}\n"
                if spec_contract.explicit_exceptions
                else ""
            )
            code_prompt = (
                f"You are a Python software engineer. Implement clean, correct Python code for the following directive:\n"
                f"Directive: {directive}\n"
                f"Architectural guidance: {plan_text}\n"
                f"{api_section}"
                f"Requirements:\n"
                f"- Define all necessary classes and functions.\n"
                f"- In `__init__`, ALWAYS initialize all instance attributes (dictionaries, lists, counters, balances) under ALL conditions, even if capacity <= 0 or on boundary inputs.\n"
                f"{exc_section}"
                f"- Do NOT include tests in this file.\n"
                f"- Output ONLY Python code within a ```python block."
            )
            if extra_guidance:
                code_prompt = f"{extra_guidance}\n\n{code_prompt}"
            code_res = await self.provider_registry.generate_for_role(
                ProviderRole.DEVELOPER,
                prompt=code_prompt,
                temperature=sampling_policy.developer_temperature(attempt),
                seed=sampling_policy.developer_seed(sampling_run_index, attempt),
                timeout_sec=self.default_timeout_sec,
                task_id=clean_task_id,
                agent_id=f"{clean_task_id}::qwen_dev" if attempt == 0 else f"{clean_task_id}::clean_slate_{attempt}",
                classification_context=tracker,
            )
            _track(ProviderRole.DEVELOPER, code_res)
            code_out = self._clean_code_snippet(code_res.text)
            tracker.record_stage("generated_code", code_out, actor="developer")
            _save_draft(attempt, "initial" if attempt == 0 else "clean_slate", code_out, code_res)
            return code_out, code_res.model, (code_res.target_node or code_res.provider)

        async def _run_qa_and_gate_a_phase(
            legacy_dev_code: Optional[str] = None,
        ) -> Tuple[str, str, str, Any, Any, Optional[SWEPipelineReport]]:
            # QA Test Architect designs tests blindly from SpecificationContract when legacy_dev_code is None
            base_test_prompt = self.qa_architect.build_qa_generation_prompt(spec_contract, directive)
            if legacy_dev_code is not None:
                base_test_prompt = (
                    f"{base_test_prompt}\n"
                    f"Reference Implementation Draft (legacy context):\n```python\n{legacy_dev_code}\n```"
                )
            test_res = await self.provider_registry.generate_for_role(
                ProviderRole.QA_GENERATOR,
                temperature=sampling_policy.JUDGE_TEMPERATURE,
                seed=sampling_policy.judge_seed(),
                prompt=base_test_prompt,
                timeout_sec=self.default_timeout_sec,
                task_id=clean_task_id,
                agent_id=f"{clean_task_id}::qwen_test",
                classification_context=tracker,
            )
            _track(ProviderRole.QA_GENERATOR, test_res)
            cur_test = _ensure_test_imports(self._clean_code_snippet(test_res.text))
            cur_qa_prov, cur_qa_mod = test_res.provider, test_res.model
            tracker.record_stage("test_fixture", cur_test, actor="qa_generator")

            # Gate A: Deterministic AST Guard + Specification Coverage Gate
            cur_ast = self.ast_guard.validate_test_code(
                test_code=cur_test,
                target_component_name=component_name,
                module_name=module_name,
            )
            cur_cov = self.qa_architect.evaluate_test_coverage(cur_test, spec_contract)
            if self.deterministic_qa_repair and cur_ast.valid and not cur_cov.passed:
                det_a, det_a_ok = self.qa_architect.repair_against_reference(
                    test_code=cur_test,
                    contract=spec_contract,
                    ast_guard_inst=self.ast_guard,
                    reference_oracle_inst=self.reference_oracle,
                )
                if det_a_ok:
                    cur_test = _ensure_test_imports(det_a)
                    cur_ast = self.ast_guard.validate_test_code(cur_test, component_name, module_name)
                    cur_cov = self.qa_architect.evaluate_test_coverage(cur_test, spec_contract)
                    tracker.record_stage("test_fixture", cur_test, actor="qa_generator")
            ast_attempts = 0
            while (
                not cur_ast.valid or (self.enforce_qa_coverage_gate and not cur_cov.passed)
            ) and ast_attempts < 2:
                ast_attempts += 1
                logger.warning(
                    "[SWE-PIPELINE] Gate A remediation attempt %d (ast_valid=%s, cov_passed=%s, missing=%s)",
                    ast_attempts, cur_ast.valid, cur_cov.passed, cur_cov.missing_methods,
                )
                regen_prompt = self.qa_architect.build_qa_repair_prompt(
                    contract=spec_contract,
                    directive=directive,
                    current_test=cur_test,
                    coverage_report=cur_cov if self.enforce_qa_coverage_gate else None,
                    ast_result=cur_ast if not cur_ast.valid else None,
                )
                regen_res = await self.provider_registry.generate_for_role(
                    ProviderRole.QA_GENERATOR,
                    temperature=sampling_policy.JUDGE_TEMPERATURE,
                    seed=sampling_policy.judge_seed(),
                    prompt=regen_prompt,
                    timeout_sec=self.default_timeout_sec,
                    task_id=clean_task_id,
                    agent_id=f"{clean_task_id}::ast_guard_repair_{ast_attempts}",
                    classification_context=tracker,
                )
                _track(ProviderRole.QA_GENERATOR, regen_res)
                cur_qa_prov, cur_qa_mod = regen_res.provider, regen_res.model
                cur_test = _ensure_test_imports(self._clean_code_snippet(regen_res.text))
                tracker.record_stage("test_fixture", cur_test, actor="qa_generator")
                cur_ast = self.ast_guard.validate_test_code(
                    test_code=cur_test,
                    target_component_name=component_name,
                    module_name=module_name,
                )
                cur_cov = self.qa_architect.evaluate_test_coverage(cur_test, spec_contract)
                if self.deterministic_qa_repair and cur_ast.valid and not cur_cov.passed:
                    det_a, det_a_ok = self.qa_architect.repair_against_reference(
                        test_code=cur_test,
                        contract=spec_contract,
                        ast_guard_inst=self.ast_guard,
                        reference_oracle_inst=self.reference_oracle,
                    )
                    if det_a_ok:
                        cur_test = _ensure_test_imports(det_a)
                        cur_ast = self.ast_guard.validate_test_code(cur_test, component_name, module_name)
                        cur_cov = self.qa_architect.evaluate_test_coverage(cur_test, spec_contract)
                        tracker.record_stage("test_fixture", cur_test, actor="qa_generator")

            if not cur_ast.valid:
                logger.error("[SWE-PIPELINE] Task %s aborted: Tests failed AST Guard validation (%s: %s)", clean_task_id, cur_ast.violation_type, cur_ast.reason)
                tel_state["data_classification"] = tracker.classification.value
                tel_state["cloud_egress_permitted"] = self._cloud_permitted_for(tracker.classification)
                tel_state["qa_coverage_passed"] = cur_cov.passed
                return (
                    cur_test, cur_qa_prov, cur_qa_mod, cur_ast, cur_cov,
                    self._abort_report(
                        task_id=clean_task_id,
                        directive=directive,
                        worktree_path=str(wt_path),
                        branch_name=branch_name,
                        summary=f"Task aborted: QA tests failed AST Guard ({cur_ast.violation_type}: {cur_ast.reason})",
                        t0=t0,
                        ast_guarded=False,
                        oracle_prevalidated=False,
                        oracle_verdict=OracleVerdict.INVALID_TEST.value,
                        provider_telemetry=tel_state,
                        data_classification=tracker.classification.value,
                        downgrade_attempts_blocked=tracker.downgrade_attempts,
                        phi_redactions_applied=redaction_state["count"],
                        qa_coverage=cur_cov.to_dict(),
                        qa_before_developer=self.qa_before_developer,
                    ),
                )

            if self.enforce_qa_coverage_gate and not cur_cov.passed:
                logger.error(
                    "[SWE-PIPELINE] Task %s aborted: QA tests failed Coverage Gate (%s)",
                    clean_task_id, cur_cov.remediation_instruction,
                )
                tel_state["data_classification"] = tracker.classification.value
                tel_state["cloud_egress_permitted"] = self._cloud_permitted_for(tracker.classification)
                tel_state["qa_coverage_passed"] = False
                return (
                    cur_test, cur_qa_prov, cur_qa_mod, cur_ast, cur_cov,
                    self._abort_report(
                        task_id=clean_task_id,
                        directive=directive,
                        worktree_path=str(wt_path),
                        branch_name=branch_name,
                        summary=f"Task aborted: QA tests failed Coverage Gate ({cur_cov.remediation_instruction})",
                        t0=t0,
                        ast_guarded=True,
                        oracle_prevalidated=False,
                        oracle_verdict=OracleVerdict.INVALID_TEST.value,
                        provider_telemetry=tel_state,
                        data_classification=tracker.classification.value,
                        downgrade_attempts_blocked=tracker.downgrade_attempts,
                        phi_redactions_applied=redaction_state["count"],
                        qa_coverage=cur_cov.to_dict(),
                        qa_before_developer=self.qa_before_developer,
                    ),
                )

            return cur_test, cur_qa_prov, cur_qa_mod, cur_ast, cur_cov, None

        async def _run_gate_b_oracle_phase(
            cur_test: str,
            cur_qa_prov: str,
            cur_qa_mod: str,
            cur_ast: Any,
            cur_cov: Any,
        ) -> Tuple[str, str, str, Any, Any, bool, Optional[SWEPipelineReport]]:
            # Optional pre-audit deterministic non-collapsing reference pruning
            if self.deterministic_qa_repair and cur_ast.valid and cur_cov.passed:
                det_code, det_ok = self.qa_architect.repair_against_reference(
                    test_code=cur_test,
                    contract=spec_contract,
                    ast_guard_inst=self.ast_guard,
                    reference_oracle_inst=self.reference_oracle,
                )
                if det_ok:
                    cur_test = _ensure_test_imports(det_code)
                    cur_ast = self.ast_guard.validate_test_code(cur_test, component_name, module_name)
                    cur_cov = self.qa_architect.evaluate_test_coverage(cur_test, spec_contract)
                    tracker.record_stage("test_fixture", cur_test, actor="qa_generator")

            # Gate B: Independent Oracle Auditor + Non-Collapsing Oracle Repair
            cur_audit = await self.oracle_auditor.audit(
                directive=directive,
                test_code=cur_test,
                module_name=module_name,
                target_component_name=component_name,
                task_id=clean_task_id,
                qa_provider=cur_qa_prov,
                qa_model=cur_qa_mod,
                ast_result=cur_ast,
                timeout_sec=15.0,
                classification_context=tracker,
            )
            oracle_attempts = 0
            collapse_feedback = ""
            while (
                cur_audit.verdict == OracleVerdict.INVALID_TEST
                and not cur_audit.auditor_error
                and oracle_attempts < 3
            ):
                oracle_attempts += 1
                logger.warning(
                    "[SWE-PIPELINE] OracleAuditor rejected test suite for %s (attempt %d/3, verdict=%s). Repairing tests...",
                    module_name, oracle_attempts, cur_audit.verdict.value,
                )
                failure_details = (
                    (cur_audit.oracle_result.traceback if cur_audit.oracle_result else "")
                    or cur_audit.remediation_hint
                    or cur_audit.summary
                )
                if collapse_feedback:
                    failure_details = f"{failure_details}\n{collapse_feedback}"
                oracle_prompt = self.qa_architect.build_qa_repair_prompt(
                    contract=spec_contract,
                    directive=directive,
                    current_test=cur_test,
                    coverage_report=cur_cov if self.enforce_qa_coverage_gate else None,
                    oracle_feedback=cur_audit.summary or "OracleAuditor rejected test suite",
                    failure_details=failure_details,
                )
                oracle_repair_res = await self.provider_registry.generate_for_role(
                    ProviderRole.QA_GENERATOR,
                    temperature=sampling_policy.JUDGE_TEMPERATURE,
                    seed=sampling_policy.judge_seed(),
                    prompt=oracle_prompt,
                    timeout_sec=self.default_timeout_sec,
                    task_id=clean_task_id,
                    agent_id=f"{clean_task_id}::oracle_repair_{oracle_attempts}",
                    classification_context=tracker,
                )
                _track(ProviderRole.QA_GENERATOR, oracle_repair_res)
                cur_qa_prov, cur_qa_mod = oracle_repair_res.provider, oracle_repair_res.model
                candidate_test = _ensure_test_imports(self._clean_code_snippet(oracle_repair_res.text))
                ast_check = self.ast_guard.validate_test_code(candidate_test, component_name, module_name)
                if not ast_check.valid:
                    collapse_feedback = (
                        f"Previous repair candidate failed AST Guard ({ast_check.violation_type}): "
                        f"{ast_check.remediation_instruction}"
                    )
                    logger.warning("[SWE-PIPELINE] Oracle repair %d failed AST guard: %s (%s)", oracle_attempts, ast_check.violation_type, ast_check.reason)
                    continue
                cov_check = self.qa_architect.evaluate_test_coverage(candidate_test, spec_contract)
                if self.deterministic_qa_repair:
                    det_cand, det_ok = self.qa_architect.repair_against_reference(
                        test_code=candidate_test,
                        contract=spec_contract,
                        ast_guard_inst=self.ast_guard,
                        reference_oracle_inst=self.reference_oracle,
                    )
                    if det_ok:
                        candidate_test = _ensure_test_imports(det_cand)
                        ast_check = self.ast_guard.validate_test_code(candidate_test, component_name, module_name)
                        cov_check = self.qa_architect.evaluate_test_coverage(candidate_test, spec_contract)
                if self.enforce_qa_coverage_gate and not cov_check.passed:
                    collapse_feedback = (
                        f"Previous repair candidate collapsed QA coverage and was rejected: "
                        f"{cov_check.remediation_instruction}"
                    )
                    logger.warning("[SWE-PIPELINE] Oracle repair %d collapsed coverage: %s", oracle_attempts, cov_check.remediation_instruction)
                    continue
                collapse_feedback = ""
                cur_test = candidate_test
                cur_ast = ast_check
                cur_cov = cov_check
                tracker.record_stage("test_fixture", cur_test, actor="qa_generator")
                cur_audit = await self.oracle_auditor.audit(
                    directive=directive,
                    test_code=cur_test,
                    module_name=module_name,
                    target_component_name=component_name,
                    task_id=clean_task_id,
                    qa_provider=cur_qa_prov,
                    qa_model=cur_qa_mod,
                    ast_result=ast_check,
                    timeout_sec=15.0,
                    classification_context=tracker,
                )

            if not cur_audit.reference_skipped:
                tel_state["oracle_auditor_provider"] = cur_audit.auditor_provider
                tel_state["oracle_auditor_model"] = cur_audit.auditor_model
            else:
                aud_cfg = self.provider_registry.role_configs[ProviderRole.ORACLE_AUDITOR]
                tel_state["oracle_auditor_provider"] = aud_cfg.provider
                tel_state["oracle_auditor_model"] = aud_cfg.model or aud_cfg.local_model
            tel_state["qa_coverage_passed"] = cur_cov.passed

            is_oracle_valid = bool(
                cur_ast.valid
                and (
                    not self.enforce_qa_coverage_gate
                    or (
                        cur_cov.passed
                        and cur_cov.coverage_score == 1.0
                        and cur_cov.total_test_functions >= cur_cov.required_min_tests
                    )
                )
                and cur_audit.verdict == OracleVerdict.VALID
                and cur_audit.reference_passed
            )
            if not is_oracle_valid:
                logger.error(
                    "[SWE-PIPELINE] Task %s aborted: OracleAuditor returned %s (%s).",
                    clean_task_id, cur_audit.verdict.value, cur_audit.summary,
                )
                tel_state["data_classification"] = tracker.classification.value
                tel_state["cloud_egress_permitted"] = self._cloud_permitted_for(tracker.classification)
                return (
                    cur_test, cur_qa_prov, cur_qa_mod, cur_cov, cur_audit, False,
                    self._abort_report(
                        task_id=clean_task_id,
                        directive=directive,
                        worktree_path=str(wt_path),
                        branch_name=branch_name,
                        summary=f"Task aborted: OracleAuditor {cur_audit.verdict.value} ({cur_audit.summary})",
                        t0=t0,
                        ast_guarded=cur_audit.ast_guarded,
                        oracle_prevalidated=False,
                        oracle_verdict=cur_audit.verdict.value,
                        oracle_audit=cur_audit.to_dict(),
                        provider_telemetry=tel_state,
                        data_classification=tracker.classification.value,
                        downgrade_attempts_blocked=tracker.downgrade_attempts,
                        phi_redactions_applied=redaction_state["count"],
                        qa_coverage=cur_cov.to_dict(),
                        qa_before_developer=self.qa_before_developer,
                    ),
                )
            return cur_test, cur_qa_prov, cur_qa_mod, cur_cov, cur_audit, True, None

        # Step 3: Execute Blind QA-First (default v3.6.2) or Legacy Developer-First order
        if self.qa_before_developer:
            current_test, qa_provider, qa_model, ast_result, cov_report, abort_rep = await _run_qa_and_gate_a_phase(
                legacy_dev_code=None
            )
            if abort_rep is not None:
                return abort_rep
            current_code, dev_model, dev_node = await _run_developer_phase()
        else:
            current_code, dev_model, dev_node = await _run_developer_phase()
            current_test, qa_provider, qa_model, ast_result, cov_report, abort_rep = await _run_qa_and_gate_a_phase(
                legacy_dev_code=current_code
            )
            if abort_rep is not None:
                return abort_rep

        current_test, qa_provider, qa_model, cov_report, audit_res, oracle_validated, abort_rep = (
            await _run_gate_b_oracle_phase(current_test, qa_provider, qa_model, ast_result, cov_report)
        )
        if abort_rep is not None:
            return abort_rep

        # Write code and validated test to isolated worktree filesystem
        target_file_path.parent.mkdir(parents=True, exist_ok=True)
        test_file_path.parent.mkdir(parents=True, exist_ok=True)
        target_file_path.write_text(current_code, encoding="utf-8")
        test_file_path.write_text(current_test, encoding="utf-8")

        # Step 4 & 5: Isolated Test Runner & Bounded Self-Correction Loop
        rework_history: List[ReworkAttempt] = []
        recovery_diagnostics: List[Dict[str, Any]] = []
        tests_passed = False
        rework_count = 0
        last_test_output = ""
        prev_fail_sig: Optional[Tuple[Tuple[str, str], ...]] = None
        clean_slate_attempts: List[int] = []
        duplicate_repairs: List[int] = []

        default_cmd = [
            "/home/quant/mycelium/venv/bin/python3", "-m", "pytest", str(test_file_path.relative_to(wt_path))
        ]
        if tracker.classification == DataClassification.PHI:
            default_cmd.extend(["-p", "no:cacheprovider"])
        cmd = test_command or default_cmd

        while rework_count <= max_rework_attempts:
            t_test_0 = time.monotonic()
            test_run = self.tx_manager.run_isolated_tests(task_id=clean_task_id, test_command=cmd, timeout_sec=20)
            t_test_dt = round((time.monotonic() - t_test_0) * 1000.0, 2)
            last_test_output = f"{test_run.get('stdout', '')}\n{test_run.get('stderr', '')}".strip()
            _save_test_result(rework_count, current_test, test_run)
            if tracker.classification == DataClassification.PHI:
                self.retention_controller.cleanup_worktree_caches(wt_path)

            if test_run.get("status") == "PASSED":
                tests_passed = True
                logger.info("[SWE-PIPELINE] Isolated test suite passed on attempt %d!", rework_count)
                break

            tracker.record_stage(
                "traceback",
                last_test_output,
                actor="test_runner",
            )
            logger.warning(
                "[SWE-PIPELINE] Tests failed on attempt %d (Exit: %s). Engaging repair loop...",
                rework_count, test_run.get("exit_code")
            )

            if rework_count == max_rework_attempts:
                break

            rework_count += 1
            diag = self.diagnose_test_failure(
                test_run=test_run,
                target_file_rel=target_file_rel,
                test_file_rel=test_file_rel,
            )

            # If tests are pre-validated by Reference Oracle, test assertions cannot be defective
            if oracle_validated and diag.classification == FailureClassification.TEST_DEFECT:
                logger.info("[SWE-PIPELINE] Overriding TEST_DEFECT to IMPLEMENTATION_DEFECT (test certified by Reference Oracle)")
                diag.classification = FailureClassification.IMPLEMENTATION_DEFECT
                diag.recommended_agent = "qwen_dev"
                diag.failing_file = target_file_rel

            logger.info(
                "[SWE-PIPELINE] Rework %d diagnosis: %s (Confidence: %.2f, Agent: %s, File: %s:%s)",
                rework_count, diag.classification.value, diag.confidence, diag.recommended_agent,
                diag.failing_file, diag.failing_line
            )

            # Stuck-draft signal: the same public tests failing with the same exception types.
            # A code line number moves with every edit, so it cannot detect a repeat on its own.
            cur_fail_sig = sampling_policy.failure_signature(last_test_output)
            if diag.classification in (FailureClassification.TEST_DEFECT, FailureClassification.DEPENDENCY_ERROR):
                prev_fail_sig = None
                repair_prompt = (
                    f"You are a QA automation engineer fixing a pytest unit test file that failed.\n"
                    f"Diagnostic Classification: {diag.classification.value}\n"
                    f"Evidence: {diag.evidence}\n"
                    f"Directive: {directive}\n"
                    f"Target Component: {component_name}\n"
                    f"Implementation:\n```python\n{current_code}\n```\n"
                    f"Current Tests:\n```python\n{current_test}\n```\n"
                    f"Failure Traceback:\n{diag.traceback_snippet}\n"
                    f"Requirements:\n"
                    f"- Import any needed standard libraries explicitly (e.g. `import time`, `import math`).\n"
                    f"- Test ONLY through the public methods in the directive. Do NOT assert internal private attributes.\n"
                    f"- Do NOT declare `class {component_name}` in the test file.\n"
                    f"- Fix the tests in `{test_file_rel}` so they are valid pytest tests and pass cleanly.\n"
                    f"Output ONLY the corrected pytest code inside a ```python block."
                )
                repair_res = await self.provider_registry.generate_for_role(
                    ProviderRole.QA_GENERATOR,
                    temperature=sampling_policy.JUDGE_TEMPERATURE,
                    seed=sampling_policy.judge_seed(),
                    prompt=repair_prompt,
                    timeout_sec=180.0,
                    task_id=clean_task_id,
                    agent_id=f"{clean_task_id}::test_repair_{rework_count}",
                    classification_context=tracker,
                )
                _track(ProviderRole.QA_GENERATOR, repair_res)
                qa_provider, qa_model = repair_res.provider, repair_res.model
                candidate_test = _ensure_test_imports(self._clean_code_snippet(repair_res.text))
                ast_res = self.ast_guard.validate_test_code(candidate_test, component_name, module_name)
                if ast_res.valid:
                    current_test = candidate_test
                    tracker.record_stage("test_fixture", current_test, actor="qa_generator")
                test_file_path.write_text(current_test, encoding="utf-8")
            elif sampling_policy.is_repeated_failure(prev_fail_sig, cur_fail_sig):
                # v3.6.5 clean-slate rework: the draft is stuck (the same tests failed the same
                # way twice in a row), so patching it again would reproduce it. Drop it and
                # regenerate from the directive alone, told to take a different approach.
                repeated = sampling_policy.describe_signature(cur_fail_sig)
                logger.info(
                    "[SWE-PIPELINE] Rework %d: CLEAN-SLATE regeneration (repeated failure: %s; last raise at %s:%s)",
                    rework_count, repeated, diag.failing_file, diag.failing_line,
                )
                clean_slate_attempts.append(rework_count)
                recovery_diagnostics.append({
                    "attempt": rework_count,
                    "strategy": "CLEAN_SLATE",
                    "repeated_failure": repeated,
                    "last_raise_location": f"{diag.failing_file}:{diag.failing_line}",
                })
                safe_pub_tests, r_pub = self._sanitize_if_phi(current_test, tracker.classification)
                safe_tb, r_tb = self._sanitize_if_phi(
                    (diag.traceback_snippet or last_test_output or diag.evidence or "")[:1500],
                    tracker.classification,
                )
                redaction_state["count"] += r_pub + r_tb
                repair_prompt = (
                    f"CLEAN-SLATE REWRITE: earlier drafts of {component_name} kept failing the same way "
                    f"({repeated}) and patching them did not help. Discard that "
                    f"approach entirely. Write a NEW implementation from scratch, using a different internal "
                    f"data structure or algorithm, that satisfies the directive and these public tests.\n"
                    f"Last failure (excerpt):\n{safe_tb}\n\n"
                    f"PUBLIC TESTS THAT MUST PASS:\n```python\n{safe_pub_tests}\n```"
                )
                current_code, dev_model, dev_node = await _run_developer_phase(
                    attempt=rework_count, extra_guidance=repair_prompt
                )
                target_file_path.write_text(current_code, encoding="utf-8")
                prev_fail_sig = None  # a fresh draft starts a fresh comparison
            else:
                prev_fail_sig = cur_fail_sig
                timeout_note = ""
                if diag.classification == FailureClassification.TIMEOUT_OR_HANG:
                    timeout_note = "CRITICAL: The previous implementation caused an infinite loop, unbounded recursion, or hang. Ensure all loops have terminating conditions!\n"

                rec_dir = self.recovery_engine.build_recovery_directive(
                    task_id=clean_task_id,
                    attempt=rework_count,
                    directive=directive,
                    contract=spec_contract,
                    code_text=current_code,
                    failure_output=last_test_output or diag.traceback_snippet or diag.evidence,
                    failure_stage="public_test",
                )
                recovery_diagnostics.append(rec_dir.to_dict())
                safe_pub_tests, r_pub = self._sanitize_if_phi(current_test, tracker.classification)
                redaction_state["count"] += r_pub
                repair_prompt = (
                    f"{timeout_note}"
                    f"{rec_dir.developer_repair_prompt}\n\n"
                    f"PUBLIC TESTS THAT MUST PASS:\n```python\n{safe_pub_tests}\n```"
                )
                repair_res = await self.provider_registry.generate_for_role(
                    ProviderRole.DEVELOPER,
                    prompt=repair_prompt,
                    temperature=sampling_policy.developer_temperature(rework_count),
                    seed=sampling_policy.developer_seed(sampling_run_index, rework_count),
                    timeout_sec=180.0,
                    task_id=clean_task_id,
                    agent_id=f"{clean_task_id}::code_repair_{rework_count}",
                    classification_context=tracker,
                )
                _track(ProviderRole.DEVELOPER, repair_res)
                dev_model = repair_res.model
                dev_node = repair_res.target_node or repair_res.provider
                prior_sha = hashlib.sha256(current_code.encode("utf-8")).hexdigest()
                current_code = self._clean_code_snippet(repair_res.text)
                new_sha = hashlib.sha256(current_code.encode("utf-8")).hexdigest()
                tracker.record_stage("generated_code", current_code, actor="developer")
                if new_sha == prior_sha:
                    # v3.6.6: the repair handed back the draft it was given. It used one attempt of
                    # budget but is not a distinct recovery attempt.
                    logger.warning(
                        "[SWE-PIPELINE] Rework %d: DUPLICATE_REPAIR (repair returned the prior draft byte "
                        "for byte, sha256 %s); not counted as a distinct recovery attempt",
                        rework_count, new_sha[:12],
                    )
                    duplicate_repairs.append(rework_count)
                    recovery_diagnostics.append({
                        "attempt": rework_count, "strategy": "REPAIR", "outcome": "DUPLICATE_REPAIR",
                        "sha256": new_sha,
                    })
                _save_draft(rework_count, "repair_duplicate" if new_sha == prior_sha else "repair",
                            current_code, repair_res)
                target_file_path.write_text(current_code, encoding="utf-8")

            safe_stdout, r1 = self._sanitize_if_phi(test_run.get("stdout", "")[:500], tracker.classification)
            safe_stderr, r2 = self._sanitize_if_phi(test_run.get("stderr", "")[:500], tracker.classification)
            safe_rprompt, r3 = self._sanitize_if_phi(repair_prompt[:300], tracker.classification)
            safe_snippet, r4 = self._sanitize_if_phi(current_code[:300], tracker.classification)
            diag.evidence, r5 = self._sanitize_if_phi(diag.evidence, tracker.classification)
            diag.traceback_snippet, r6 = self._sanitize_if_phi(diag.traceback_snippet, tracker.classification)
            redaction_state["count"] += r1 + r2 + r3 + r4 + r5 + r6

            rework_history.append(
                ReworkAttempt(
                    attempt_number=rework_count,
                    test_stdout=safe_stdout,
                    test_stderr=safe_stderr,
                    rework_prompt=safe_rprompt,
                    fixed_code_snippet=safe_snippet,
                    passed=False,
                    duration_ms=t_test_dt,
                    diagnostic=diag,
                )
            )

        # Step 6: Independent Verification Gate (strict non-override over deterministic gates)
        eval_model, eval_node = self._evaluator_identity()
        diff_text = self.tx_manager.get_worktree_diff(clean_task_id)
        indep_res = await self.independent_verifier.verify(
            task_id=clean_task_id,
            component_name=component_name,
            directive=directive,
            code_text=current_code,
            test_code=current_test,
            public_tests_passed=tests_passed,
            execution_output=last_test_output or current_code,
            module_name=module_name,
            contract=spec_contract,
            ast_result=ast_result,
            coverage_report=cov_report,
            enforce_coverage_gate=self.enforce_qa_coverage_gate,
            author_model=dev_model,
            author_node=dev_node,
            evaluator_model=eval_model,
            evaluator_node=eval_node,
            task_type="CODE_GEN",
            classification_context=tracker,
        )
        redaction_state["count"] += indep_res.phi_redactions_applied
        verdict = VerificationVerdict(
            verified=indep_res.verified,
            score=indep_res.score,
            evaluator_model=eval_model,
            evaluator_node=eval_node,
            summary=(
                "VERIFIED"
                if indep_res.verified
                else f"BLOCKED: {'; '.join(indep_res.blocking_reasons)[:240]}"
            ),
        )

        # Update final telemetry classification state before commit and audit
        tel_state["data_classification"] = tracker.classification.value
        tel_state["cloud_egress_permitted"] = self._cloud_permitted_for(tracker.classification)
        tel_state["downgrade_attempts_blocked"] = tracker.downgrade_attempts

        # Step 7: Controlled Git Commit & Pre-Commit Raw PHI Gate
        safe_directive, c_dir_final = self._sanitize_if_phi(directive, tracker.classification)
        redaction_state["count"] += c_dir_final
        self.retention_controller.register_artifact(
            artifact_id=f"wt::{clean_task_id}",
            classification=tracker.classification,
            kind="worktree",
            path=wt_path,
        )
        self.retention_controller.register_artifact(
            artifact_id=f"mem::{clean_task_id}::plan",
            classification=tracker.classification,
            kind="shared_memory",
            memory_key=f"swe::{clean_task_id}::plan",
        )

        _, code_phi_hits = sanitize_phi_text(current_code)
        _, test_phi_hits = sanitize_phi_text(current_test)
        _, msg_phi_hits = sanitize_phi_text(safe_directive)
        wt_phi_findings = (
            DataRetentionController.scan_tree_for_raw_phi(wt_path, skip_dirs=(".git",))
            if tracker.classification == DataClassification.PHI
            else []
        )
        raw_phi_in_commit = (code_phi_hits + test_phi_hits + msg_phi_hits) > 0 or len(wt_phi_findings) > 0

        commit_hash = None
        if raw_phi_in_commit:
            redaction_state["count"] += code_phi_hits + test_phi_hits
            if tracker.classification != DataClassification.PHI:
                tracker.record_stage("pre_commit_phi_gate", f"{current_code}\n{current_test}", actor="pre_commit_gate")
            block_reason = "Refused git commit: raw PHI tokens detected in generated code, tests, or worktree scratch"
            logger.error("[SWE-PIPELINE] %s for task %s", block_reason, clean_task_id)
            if self.phi_ledger is not None:
                self.phi_ledger.record_event(
                    event_type="PHI_GIT_COMMIT_BLOCKED",
                    classification=tracker.classification,
                    decision="DENIED",
                    task_id=clean_task_id,
                    stage="git_commit",
                    reason=block_reason,
                    details={"code_hits": code_phi_hits, "test_hits": test_phi_hits, "wt_findings": len(wt_phi_findings)},
                )
            verdict.verified = False
            verdict.score = 0.0
            verdict.summary = block_reason
            self._purge_phi_scratch(clean_task_id, wt_path)
            if hasattr(self.tx_manager, "remove_worktree"):
                try:
                    self.tx_manager.remove_worktree(clean_task_id, force=True)
                except Exception:
                    pass
        elif tests_passed and verdict.verified:
            commit_res = self.tx_manager.commit_worktree(
                task_id=clean_task_id,
                commit_message=f"feat({clean_task_id}): {safe_directive} [automated verified]",
                require_tests=False,
            )
            if commit_res.get("status") == "COMMITTED":
                commit_hash = commit_res.get("commit_sha") or commit_res.get("commit_hash")

        oracle_audit_dict = audit_res.to_dict()
        qa_cov_dict = cov_report.to_dict() if cov_report is not None else None
        indep_dict = indep_res.to_dict() if indep_res is not None else None
        rec_diag_list = list(recovery_diagnostics)
        if tracker.classification == DataClassification.PHI:
            tel_state = sanitize_phi_structure(tel_state)
            oracle_audit_dict = sanitize_phi_structure(oracle_audit_dict)
            if qa_cov_dict is not None:
                qa_cov_dict = sanitize_phi_structure(qa_cov_dict)
            if indep_dict is not None:
                indep_dict = sanitize_phi_structure(indep_dict)
            if rec_diag_list:
                rec_diag_list = sanitize_phi_structure(rec_diag_list)

        tracker.record_stage("audit_log", directive, actor="audit_logger")
        dt_total = round((time.monotonic() - t0) * 1000.0, 2)
        report = SWEPipelineReport(
            task_id=clean_task_id,
            directive=safe_directive,
            worktree_path=str(wt_path),
            branch_name=branch_name,
            tests_passed=tests_passed,
            rework_attempts=rework_count,
            verification_verdict=verdict,
            commit_hash=commit_hash,
            audit_digest="",
            rework_history=rework_history,
            total_duration_ms=dt_total,
            ast_guarded=True,
            oracle_prevalidated=oracle_validated,
            oracle_verdict=audit_res.verdict.value,
            oracle_audit=oracle_audit_dict,
            provider_telemetry=tel_state,
            data_classification=tracker.classification.value,
            downgrade_attempts_blocked=tracker.downgrade_attempts,
            phi_redactions_applied=redaction_state["count"],
            qa_coverage=qa_cov_dict,
            independent_verification=indep_dict,
            recovery_diagnostics=rec_diag_list,
            qa_before_developer=self.qa_before_developer,
            duplicate_repair_attempts=list(duplicate_repairs),
        )

        # Step 8: Cryptographic Engineering Audit Ledger (backup/audit hygiene checked)
        audit_entry: Dict[str, Any] = {
            "task_id": clean_task_id,
            "timestamp": time.time(),
            "directive": safe_directive,
            "branch": branch_name,
            "tests_passed": tests_passed,
            "rework_attempts": rework_count,
            "clean_slate_attempts": clean_slate_attempts,
            "duplicate_repair_attempts": duplicate_repairs,
            "distinct_rework_attempts": max(0, rework_count - len(duplicate_repairs)),
            "commit_hash": commit_hash,
            "verdict": verdict.to_dict(),
            "verification_contract": report.to_verification_contract(),
            "provider_telemetry": tel_state,
            "data_classification": tracker.classification.value,
            "downgrade_attempts_blocked": tracker.downgrade_attempts,
            "qa_coverage": qa_cov_dict,
            "independent_verification": indep_dict,
            "recovery_diagnostics": rec_diag_list,
            "qa_before_developer": self.qa_before_developer,
        }
        if tracker.classification == DataClassification.PHI:
            audit_entry = sanitize_phi_structure(audit_entry)
            backup_ok, backup_reason = self.retention_controller.validate_backup_artifact(
                backup_path=self.audit_log,
                content=json.dumps(audit_entry, sort_keys=True),
                classification=tracker.classification,
                task_id=clean_task_id,
            )
            if not backup_ok:
                raise PermissionError(backup_reason)
        audit_digest = hashlib.sha256(json.dumps(audit_entry, sort_keys=True).encode("utf-8")).hexdigest()
        audit_entry["audit_digest"] = audit_digest
        report.audit_digest = audit_digest
        self._append_to_audit_log(audit_entry)

        if self.retention_controller.purge_phi_scratch_on_completion and tracker.classification == DataClassification.PHI:
            self._purge_phi_scratch(clean_task_id, wt_path)

        return report

    def _clean_code_snippet(self, raw_text: str) -> str:
        """Strips markdown code fences and extraneous text."""
        # 1. If explicit markdown code block exists, extract exact contents
        if "```" in raw_text:
            parts = raw_text.split("```")
            # If standard markdown fence: text before ```python code ``` text after
            for i in range(1, len(parts), 2):
                snippet = parts[i]
                lines = snippet.splitlines()
                if lines and lines[0].strip().lower() in ("python", "py", ""):
                    return "\n".join(lines[1:]).strip()
                return snippet.strip()

        # 2. Heuristic fallback: remove obvious conversational preamble/postscript
        lines = raw_text.splitlines()
        code_lines = []
        for line in lines:
            stripped = line.strip()
            if any(stripped.startswith(p) for p in ("Here is", "Below is", "Note:", "In the original", "This code")):
                continue
            code_lines.append(line)

        cleaned = "\n".join(code_lines).strip()
        return cleaned if cleaned else raw_text

    def _append_to_audit_log(self, entry: Dict[str, Any]) -> None:
        try:
            self.audit_log.parent.mkdir(parents=True, exist_ok=True)
            with open(self.audit_log, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
                f.flush()
                os.fsync(f.fileno())
        except Exception as exc:
            logger.debug("[SWE-PIPELINE] Audit ledger append note: %s", exc)


# Global singleton
autonomous_swe_pipeline = AutonomousSWEPipeline()
