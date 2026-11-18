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
from mcp_layer.providers.base import GenerationResult, ProviderConfigError, ProviderRole
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.providers.oracle_auditor import OracleAuditor, OracleAuditResult, OracleVerdict
from mcp_layer.providers.provider_registry import ProviderRegistry
from mcp_layer.reference_oracle import ReferenceOracle, reference_oracle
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

    @property
    def fully_certified(self) -> bool:
        return self.tests_passed and self.verification_verdict.verified

    def to_verification_contract(
        self,
        *,
        hidden_tests_passed: Optional[bool] = None,
        workspace_clean: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Builds the provider-independent v3.5 verification contract record."""
        tel = self.provider_telemetry or {}
        audit = self.oracle_audit or {}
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
    ) -> None:
        self.router = router or mesh_router
        self.workspace_root = workspace_root.resolve()
        self.tx_manager = tx_manager or WorktreeTransactionManager(workspace_root=self.workspace_root)
        self.verifier = verifier or autonomous_verifier
        self.memory = memory or shared_working_memory
        self.ast_guard = ast_guard_inst or ast_guard
        self.reference_oracle = reference_oracle_inst or reference_oracle
        if provider_registry is not None:
            self.provider_registry = provider_registry
        else:
            # Bind the default local Ollama provider to self.router so existing
            # router injections and mesh failover remain preserved.
            self.provider_registry = ProviderRegistry(
                providers={"ollama": OllamaProvider(router=self.router)}
            )
        self.oracle_auditor = oracle_auditor or OracleAuditor(
            provider_registry=self.provider_registry,
            reference_oracle_inst=self.reference_oracle,
            ast_guard_inst=self.ast_guard,
        )
        self.audit_log = audit_log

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
            line_num = None
            m_line = re.search(rf"{re.escape(target_file_name)}:(\d+):", combined)
            if m_line:
                line_num = int(m_line.group(1))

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
    ) -> SWEPipelineReport:
        eval_model, eval_node = self._evaluator_identity()
        return SWEPipelineReport(
            task_id=task_id,
            directive=directive,
            worktree_path=worktree_path,
            branch_name=branch_name,
            tests_passed=False,
            rework_attempts=0,
            verification_verdict=VerificationVerdict(
                verified=False,
                score=0.0,
                evaluator_model=eval_model,
                evaluator_node=eval_node,
                summary=summary,
            ),
            commit_hash=None,
            audit_digest="",
            total_duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
            ast_guarded=ast_guarded,
            oracle_prevalidated=oracle_prevalidated,
            oracle_verdict=oracle_verdict,
            oracle_audit=oracle_audit,
            provider_telemetry=provider_telemetry or {},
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
    ) -> SWEPipelineReport:
        t0 = time.monotonic()
        clean_task_id = "".join(c for c in task_id if c.isalnum() or c in ("-", "_"))
        try:
            return await self._execute_task_internal(
                clean_task_id=clean_task_id,
                directive=directive,
                target_file_rel=target_file_rel,
                test_file_rel=test_file_rel,
                component_name=component_name,
                test_command=test_command,
                max_rework_attempts=max_rework_attempts,
                t0=t0,
            )
        except Exception as exc:
            logger.error("[SWE-PIPELINE] Execution failed for task %s: %s", clean_task_id, exc)
            return self._abort_report(
                task_id=clean_task_id,
                directive=directive,
                worktree_path="",
                branch_name="",
                summary=f"Task aborted: {exc}",
                t0=t0,
                ast_guarded=False,
                oracle_prevalidated=False,
                oracle_verdict=OracleVerdict.INVALID_TEST.value,
                provider_telemetry={"configured": self.provider_registry.provider_map()},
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
    ) -> SWEPipelineReport:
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
        }

        def _track(role: ProviderRole, res: GenerationResult) -> None:
            tel_state[f"{role.value}_provider"] = res.provider
            tel_state[f"{role.value}_model"] = res.model
            if res.fallback_used:
                tel_state["fallbacks_used"].append(
                    {"role": role.value, "model": res.model, "reason": res.fallback_reason}
                )
            tel_state["role_calls"].append(res.telemetry())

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
        branch_name = wt_info["branch"]

        target_file_path = wt_path / target_file_rel
        test_file_path = wt_path / test_file_rel

        # Step 2: Architect plans the implementation (routed by ProviderRole.ARCHITECT)
        logger.info("[SWE-PIPELINE] Architect planning for directive: %s", directive)
        plan_res = await self.provider_registry.generate_for_role(
            ProviderRole.ARCHITECT,
            prompt=f"Architectural Plan for directive: {directive}\nIn 3 concise bullet points, define the class methods and edge-case invariants. Keep response under 150 words.",
            timeout_sec=120.0,
            task_id=clean_task_id,
            agent_id=f"{clean_task_id}::athena_planner",
        )
        _track(ProviderRole.ARCHITECT, plan_res)
        plan_text = plan_res.text

        # Record in Shared Working Memory (read/append interface preserved)
        self.memory.set(
            key=f"swe::{clean_task_id}::plan",
            value={"plan": plan_text, "directive": directive},
            origin_node=plan_res.target_node or plan_res.provider,
            origin_model=plan_res.model,
        )

        # Step 3: Developer & QA Generator generate initial implementation and unit tests by role
        logger.info("[SWE-PIPELINE] Developer generating initial implementation for %s...", component_name)
        code_prompt = (
            f"You are a Python software engineer. Implement clean, correct Python code for the following directive:\n"
            f"Directive: {directive}\n"
            f"Architectural guidance: {plan_text}\n"
            f"Requirements:\n"
            f"- Define all necessary classes and functions.\n"
            f"- In `__init__`, ALWAYS initialize all instance attributes (dictionaries, lists, counters, balances) under ALL conditions, even if capacity <= 0 or on boundary inputs.\n"
            f"- Do NOT include tests in this file.\n"
            f"- Output ONLY Python code within a ```python block."
        )
        code_res = await self.provider_registry.generate_for_role(
            ProviderRole.DEVELOPER,
            prompt=code_prompt,
            timeout_sec=120.0,
            task_id=clean_task_id,
            agent_id=f"{clean_task_id}::qwen_dev",
        )
        _track(ProviderRole.DEVELOPER, code_res)
        current_code = self._clean_code_snippet(code_res.text)
        dev_model = code_res.model
        dev_node = code_res.target_node or code_res.provider

        test_prompt = (
            f"You are a QA automation engineer. Write pytest unit tests for the following module:\n"
            f"Module to test: {module_name}\n"
            f"Target component: {component_name}\n"
            f"Directive: {directive}\n"
            f"Implementation:\n```python\n{current_code}\n```\n"
            f"Requirements:\n"
            f"- Always import any needed standard libraries (e.g., `import time`, `import math`, `import pytest`).\n"
            f"- All classes and functions from `{module_name}` (including `{component_name}`) are ALREADY imported into the test scope via `from {module_name} import *`.\n"
            f"- Do NOT import internal private helper classes that might not exist.\n"
            f"- Test ONLY through the public methods specified in the directive. Do NOT assert internal private attributes.\n"
            f"- CRITICAL: Do NOT redeclare, redefine, mock, or reimplement `{component_name}` in this test file!\n"
            f"- Do NOT use pytest fixtures. In each test function, instantiate `{component_name}` directly (e.g. `obj = {component_name}(...)`).\n"
            f"- Define ONLY test functions starting with `def test_` or test classes starting with `class Test...`.\n"
            f"- You MUST write tests covering standard usage AND edge cases specified in the directive (e.g. zero/negative capacities, boundary conditions, empty containers, eviction).\n"
            f"- When testing operations that raise exceptions (e.g. `raises IndexError if empty`), you MUST wrap the call in `with pytest.raises(IndexError):`. Do NOT call methods that raise on empty containers without `pytest.raises()`!\n"
            f"- CRITICAL: Do NOT invent, assume, or assert unprompted exceptions (such as ValueError or TypeError) unless explicitly specified in the directive! If the directive does NOT say a method raises ValueError on negative or invalid inputs, do NOT write `with pytest.raises(...)` for it.\n"
            f"- Output ONLY valid pytest code within a ```python block."
        )
        test_res = await self.provider_registry.generate_for_role(
            ProviderRole.QA_GENERATOR,
            prompt=test_prompt,
            timeout_sec=120.0,
            task_id=clean_task_id,
            agent_id=f"{clean_task_id}::qwen_test",
        )
        _track(ProviderRole.QA_GENERATOR, test_res)
        current_test = self._clean_code_snippet(test_res.text)
        qa_provider, qa_model = test_res.provider, test_res.model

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

        current_test = _ensure_test_imports(current_test)

        # Gate A: Deterministic AST Guard Verification (never weakened or overridden)
        ast_result = self.ast_guard.validate_test_code(
            test_code=current_test,
            target_component_name=component_name,
            module_name=module_name,
        )
        ast_attempts = 0
        while not ast_result.valid and ast_attempts < 2:
            ast_attempts += 1
            logger.warning(
                "[SWE-PIPELINE] AST Guard violation (%s): %s. Triggering remediation attempt %d...",
                ast_result.violation_type, ast_result.reason, ast_attempts
            )
            regen_prompt = (
                f"You are a QA automation engineer fixing a pytest unit test file that failed static AST validation.\n"
                f"Violation Type: {ast_result.violation_type}\n"
                f"Reason: {ast_result.reason}\n"
                f"Remediation Requirement: {ast_result.remediation_instruction}\n"
                f"Module: {module_name}\n"
                f"Target component: {component_name}\n"
                f"Directive: {directive}\n"
                f"Current Defective Test Code:\n```python\n{current_test}\n```\n"
                f"Requirements:\n"
                f"- Ensure valid Python syntax! Never write pseudo-code like `.raises ValueError`.\n"
                f"- Do NOT redeclare, mock, or redefine `{component_name}`.\n"
                f"- Write at least 3 valid pytest test functions starting with `def test_`.\n"
                f"- Output ONLY valid pytest code inside a ```python block."
            )
            regen_res = await self.provider_registry.generate_for_role(
                ProviderRole.QA_GENERATOR,
                prompt=regen_prompt,
                timeout_sec=120.0,
                task_id=clean_task_id,
                agent_id=f"{clean_task_id}::ast_guard_repair_{ast_attempts}",
            )
            _track(ProviderRole.QA_GENERATOR, regen_res)
            qa_provider, qa_model = regen_res.provider, regen_res.model
            current_test = _ensure_test_imports(self._clean_code_snippet(regen_res.text))
            ast_result = self.ast_guard.validate_test_code(
                test_code=current_test,
                target_component_name=component_name,
                module_name=module_name,
            )

        if not ast_result.valid:
            logger.error("[SWE-PIPELINE] Task %s aborted: Tests failed AST Guard validation (%s: %s)", clean_task_id, ast_result.violation_type, ast_result.reason)
            return self._abort_report(
                task_id=clean_task_id,
                directive=directive,
                worktree_path=str(wt_path),
                branch_name=branch_name,
                summary=f"Task aborted: QA tests failed AST Guard ({ast_result.violation_type}: {ast_result.reason})",
                t0=t0,
                ast_guarded=False,
                oracle_prevalidated=False,
                oracle_verdict=OracleVerdict.INVALID_TEST.value,
                provider_telemetry=tel_state,
            )

        # Gate B: Independent Oracle Auditor + Reference Oracle Pre-Validation
        audit_res = await self.oracle_auditor.audit(
            directive=directive,
            test_code=current_test,
            module_name=module_name,
            target_component_name=component_name,
            task_id=clean_task_id,
            qa_provider=qa_provider,
            qa_model=qa_model,
            ast_result=ast_result,
            timeout_sec=15.0,
        )
        oracle_attempts = 0
        while (
            audit_res.verdict == OracleVerdict.INVALID_TEST
            and not audit_res.auditor_error
            and oracle_attempts < 3
        ):
            oracle_attempts += 1
            logger.warning(
                "[SWE-PIPELINE] OracleAuditor rejected test suite for %s (attempt %d/3, verdict=%s). Repairing tests...",
                module_name, oracle_attempts, audit_res.verdict.value,
            )
            failure_details = (audit_res.oracle_result.traceback if audit_res.oracle_result else "") or audit_res.remediation_hint or audit_res.summary
            oracle_prompt = (
                f"You are a QA automation engineer fixing unit tests that failed against the certified reference implementation.\n"
                f"Your test assertions contradict the specification or public API of `{component_name}`.\n"
                f"Module: {module_name}\n"
                f"Component: {component_name}\n"
                f"Directive: {directive}\n"
                f"Current Tests:\n```python\n{current_test}\n```\n"
                f"Auditor Feedback: {audit_res.summary}\n"
                f"Execution Failure against Reference Implementation:\n{failure_details}\n"
                f"Requirements:\n"
                f"- The reference implementation is 100% certified correct ground truth.\n"
                f"- For any AssertionError where the traceback shows `assert <actual> == <expected>` (or diff), update your test's expected value to match `<actual>` from the reference implementation!\n"
                f"- If an exception like `IndexError` was raised on an empty container, wrap the call in `with pytest.raises(IndexError):` or enqueue/insert items beforehand!\n"
                f"- If the failure is `Failed: DID NOT RAISE ValueError` or similar, remove `with pytest.raises(...)`! Do NOT assert unprompted exceptions unless explicitly commanded in the directive.\n"
                f"- If the error is an AttributeError, do NOT assert private or internal attributes (e.g. `obj._*` or `obj.tasks`). Test ONLY through public methods in the directive.\n"
                f"- Do NOT declare `class {component_name}` or mock classes in the test file.\n"
                f"- Write valid pytest tests.\n"
                f"Output ONLY valid pytest code inside a ```python block."
            )
            oracle_repair_res = await self.provider_registry.generate_for_role(
                ProviderRole.QA_GENERATOR,
                prompt=oracle_prompt,
                timeout_sec=120.0,
                task_id=clean_task_id,
                agent_id=f"{clean_task_id}::oracle_repair_{oracle_attempts}",
            )
            _track(ProviderRole.QA_GENERATOR, oracle_repair_res)
            qa_provider, qa_model = oracle_repair_res.provider, oracle_repair_res.model
            candidate_test = _ensure_test_imports(self._clean_code_snippet(oracle_repair_res.text))
            ast_check = self.ast_guard.validate_test_code(candidate_test, component_name, module_name)
            if not ast_check.valid:
                logger.warning("[SWE-PIPELINE] Oracle repair %d failed AST guard: %s (%s)", oracle_attempts, ast_check.violation_type, ast_check.reason)
                continue
            current_test = candidate_test
            audit_res = await self.oracle_auditor.audit(
                directive=directive,
                test_code=current_test,
                module_name=module_name,
                target_component_name=component_name,
                task_id=clean_task_id,
                qa_provider=qa_provider,
                qa_model=qa_model,
                ast_result=ast_check,
                timeout_sec=15.0,
            )

        if not audit_res.reference_skipped:
            tel_state["oracle_auditor_provider"] = audit_res.auditor_provider
            tel_state["oracle_auditor_model"] = audit_res.auditor_model
        else:
            aud_cfg = self.provider_registry.role_configs[ProviderRole.ORACLE_AUDITOR]
            tel_state["oracle_auditor_provider"] = aud_cfg.provider
            tel_state["oracle_auditor_model"] = aud_cfg.model or aud_cfg.local_model

        oracle_validated = audit_res.verdict == OracleVerdict.VALID and audit_res.reference_passed
        if not oracle_validated:
            logger.error(
                "[SWE-PIPELINE] Task %s aborted: OracleAuditor returned %s (%s).",
                clean_task_id, audit_res.verdict.value, audit_res.summary,
            )
            return self._abort_report(
                task_id=clean_task_id,
                directive=directive,
                worktree_path=str(wt_path),
                branch_name=branch_name,
                summary=f"Task aborted: OracleAuditor {audit_res.verdict.value} ({audit_res.summary})",
                t0=t0,
                ast_guarded=audit_res.ast_guarded,
                oracle_prevalidated=False,
                oracle_verdict=audit_res.verdict.value,
                oracle_audit=audit_res.to_dict(),
                provider_telemetry=tel_state,
            )

        # Write code and validated test to isolated worktree filesystem
        target_file_path.parent.mkdir(parents=True, exist_ok=True)
        test_file_path.parent.mkdir(parents=True, exist_ok=True)
        target_file_path.write_text(current_code, encoding="utf-8")
        test_file_path.write_text(current_test, encoding="utf-8")

        # Step 4 & 5: Isolated Test Runner & Bounded Self-Correction Loop
        rework_history: List[ReworkAttempt] = []
        tests_passed = False
        rework_count = 0

        cmd = test_command or [
            "/home/quant/mycelium/venv/bin/python3", "-m", "pytest", str(test_file_path.relative_to(wt_path))
        ]

        while rework_count <= max_rework_attempts:
            t_test_0 = time.monotonic()
            test_run = self.tx_manager.run_isolated_tests(task_id=clean_task_id, test_command=cmd, timeout_sec=20)
            t_test_dt = round((time.monotonic() - t_test_0) * 1000.0, 2)

            if test_run.get("status") == "PASSED":
                tests_passed = True
                logger.info("[SWE-PIPELINE] Isolated test suite passed on attempt %d!", rework_count)
                break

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

            if diag.classification in (FailureClassification.TEST_DEFECT, FailureClassification.DEPENDENCY_ERROR):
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
                    prompt=repair_prompt,
                    timeout_sec=180.0,
                    task_id=clean_task_id,
                    agent_id=f"{clean_task_id}::test_repair_{rework_count}",
                )
                _track(ProviderRole.QA_GENERATOR, repair_res)
                qa_provider, qa_model = repair_res.provider, repair_res.model
                candidate_test = _ensure_test_imports(self._clean_code_snippet(repair_res.text))
                ast_res = self.ast_guard.validate_test_code(candidate_test, component_name, module_name)
                if ast_res.valid:
                    current_test = candidate_test
                test_file_path.write_text(current_test, encoding="utf-8")
            else:
                timeout_note = ""
                if diag.classification == FailureClassification.TIMEOUT_OR_HANG:
                    timeout_note = "CRITICAL: The previous implementation caused an infinite loop, unbounded recursion, or hang. Ensure all loops have terminating conditions!\n"

                repair_prompt = (
                    f"You are a Senior Python Engineer diagnosing and fixing a defective implementation.\n"
                    f"Diagnostic Classification: {diag.classification.value}\n"
                    f"Evidence: {diag.evidence}\n"
                    f"{timeout_note}"
                    f"Directive: {directive}\n"
                    f"Target file: {target_file_rel}\n"
                    f"Target component: {component_name}\n"
                    f"Current Code:\n```python\n{current_code}\n```\n"
                    f"Tests:\n```python\n{current_test}\n```\n"
                    f"Failure Traceback:\n{diag.traceback_snippet}\n"
                    f"Requirements:\n"
                    f"- Follow ONLY the directive specifications. Do NOT add unprompted constraints or defensive checks.\n"
                    f"- Fix the implementation in `{module_name}` so that all tests pass without errors or hangs.\n"
                    f"Output ONLY the corrected Python implementation inside a ```python block."
                )
                repair_res = await self.provider_registry.generate_for_role(
                    ProviderRole.DEVELOPER,
                    prompt=repair_prompt,
                    timeout_sec=180.0,
                    task_id=clean_task_id,
                    agent_id=f"{clean_task_id}::code_repair_{rework_count}",
                )
                _track(ProviderRole.DEVELOPER, repair_res)
                dev_model = repair_res.model
                dev_node = repair_res.target_node or repair_res.provider
                current_code = self._clean_code_snippet(repair_res.text)
                target_file_path.write_text(current_code, encoding="utf-8")

            rework_history.append(
                ReworkAttempt(
                    attempt_number=rework_count,
                    test_stdout=test_run.get("stdout", "")[:500],
                    test_stderr=test_run.get("stderr", "")[:500],
                    rework_prompt=repair_prompt[:300],
                    fixed_code_snippet=current_code[:300],
                    passed=False,
                    duration_ms=t_test_dt,
                    diagnostic=diag,
                )
            )

        # Step 6: Local Deterministic Verification Gate (verification never outsourced)
        eval_model, eval_node = self._evaluator_identity()
        diff_text = self.tx_manager.get_worktree_diff(clean_task_id)
        verdict = self.verifier.verify_execution_result(
            author_model=dev_model,
            author_node=dev_node,
            evaluator_model=eval_model,
            evaluator_node=eval_node,
            task_type="CODE_GEN",
            output_text=current_code,
            test_results_passed=tests_passed,
        )

        # Step 7: Controlled Git Commit & Audit Recording
        commit_hash = None
        if tests_passed and verdict.verified:
            commit_res = self.tx_manager.commit_worktree(
                task_id=clean_task_id,
                commit_message=f"feat({clean_task_id}): {directive} [automated verified]",
                require_tests=False,
            )
            if commit_res.get("status") == "COMMITTED":
                commit_hash = commit_res.get("commit_sha") or commit_res.get("commit_hash")

        dt_total = round((time.monotonic() - t0) * 1000.0, 2)
        report = SWEPipelineReport(
            task_id=clean_task_id,
            directive=directive,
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
            oracle_audit=audit_res.to_dict(),
            provider_telemetry=tel_state,
        )

        # Step 8: Cryptographic Engineering Audit Ledger
        audit_entry = {
            "task_id": clean_task_id,
            "timestamp": time.time(),
            "directive": directive,
            "branch": branch_name,
            "tests_passed": tests_passed,
            "rework_attempts": rework_count,
            "commit_hash": commit_hash,
            "verdict": verdict.to_dict(),
            "verification_contract": report.to_verification_contract(),
            "provider_telemetry": tel_state,
        }
        audit_digest = hashlib.sha256(json.dumps(audit_entry, sort_keys=True).encode("utf-8")).hexdigest()
        audit_entry["audit_digest"] = audit_digest
        report.audit_digest = audit_digest
        self._append_to_audit_log(audit_entry)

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
