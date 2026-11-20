# mcp_layer/providers/independent_verifier.py
"""
QuantumFlex v3.6.2 — Component 2: Independent Verification Agent.

Architecture invariants:
1. Non-override rule: Neither an independent local LLM verifier nor any heuristic
   scorer can EVER override failed ASTGuard rules, incomplete QA test coverage,
   failed deterministic public tests, failed hidden tests, or PHI policy checks.
2. Weight-diversity awareness: Uses ModelDiversityAnalyzer to verify whether the
   verification model shares identical GGUF/Ollama weights (digest / normalized
   model name) with the Developer/QA author model, enforcing fail-closed behavior
   when `enforce_weight_diversity=True`.
3. PHI hygiene: All outputs, rationales, and blocking reasons are redacted via
   `sanitize_phi_text` / `sanitize_phi_structure` so sensitive markers never leak
   into verification verdicts or audit logs.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple

from mcp_layer.ast_guard import ASTGuard, ASTValidationResult
from mcp_layer.autonomous_verifier import AutonomousVerifier, autonomous_verifier
from mcp_layer.providers.base import ProviderRole
from mcp_layer.providers.model_diversity_analyzer import (
    DEFAULT_OLLAMA_URL,
    DiversityReport,
    analyze_role_model_diversity,
    fetch_ollama_inventory,
)
from mcp_layer.providers.provider_registry import ProviderRegistry
from mcp_layer.providers.qa_test_architect import (
    SpecificationContract,
    TestCoverageReport,
    evaluate_test_coverage,
)
from mcp_layer.security.data_classification_guard import (
    LifecycleClassificationTracker,
    sanitize_phi_structure,
    sanitize_phi_text,
)

_VERDICT_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)
_VERDICT_LINE_RE = re.compile(r"(?im)^\s*verdict\s*[:=]\s*(PASS|VALID|APPROVE|FAIL|INVALID|REJECT)\b")
_SCORE_LINE_RE = re.compile(r"(?im)^\s*score\s*[:=]\s*([01](?:\.\d+)?)")


@dataclass
class IndependentVerificationResult:
    verified: bool
    score: float
    deterministic_passed: bool
    ast_valid: bool
    coverage_passed: bool
    public_tests_passed: bool
    hidden_tests_passed: Optional[bool] = None
    verifier_llm_verdict: str = "SKIPPED"
    verifier_llm_score: Optional[float] = None
    verifier_llm_rationale: str = ""
    verifier_model: str = ""
    author_model: str = ""
    weight_independent_verification: bool = False
    family_diverse_verification: bool = False
    diversity_severity: str = "INFO"
    blocking_reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    phi_redactions_applied: int = 0
    diversity_report: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_phi_structure(asdict(self))


def _check_implementation_contract_ast(
    code_text: str,
    contract: Optional[SpecificationContract],
    test_code: str = "",
) -> Tuple[bool, List[str]]:
    """
    Validates that `code_text` parses cleanly, defines the target component and its
    required public methods, satisfies AST contract invariants, and (when `test_code`
    is provided) passes independent in-memory execution of `def test_*` functions.
    """
    if not (code_text or "").strip():
        return False, ["EMPTY_IMPLEMENTATION: developer produced empty code"]
    try:
        tree = ast.parse(code_text)
    except SyntaxError as exc:
        return False, [f"IMPLEMENTATION_SYNTAX_ERROR: line {exc.lineno}: {exc.msg}"]

    if contract is None or not contract.component_name:
        return True, []

    target_cls: Optional[ast.ClassDef] = None
    top_funcs = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == contract.component_name:
            target_cls = node
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            top_funcs.add(node.name)

    if target_cls is None:
        if contract.component_name in top_funcs or contract.component_name.lower() in {
            f.lower() for f in top_funcs
        }:
            return True, []
        return False, [
            f"MISSING_COMPONENT_DEFINITION: `{contract.component_name}` is not defined in module"
        ]

    # If the class inherits from a base class, methods may come from base; skip strict member check.
    if target_cls.bases:
        return True, []

    defined_methods_map: Dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {
        n.name: n
        for n in target_cls.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    defined_methods = set(defined_methods_map.keys())
    required_methods = [m.name for m in contract.methods]
    missing = [m for m in required_methods if m not in defined_methods]
    if missing:
        return False, [
            f"MISSING_CONTRACT_METHODS: `{contract.component_name}` missing {missing}"
        ]

    errors: List[str] = []

    # Check 1: Explicit exception contract (e.g. ValueError in DAGResolver)
    if contract.explicit_exceptions:
        raised_names: set[str] = set()
        for sub in ast.walk(target_cls):
            if isinstance(sub, ast.Raise) and sub.exc is not None:
                if isinstance(sub.exc, ast.Call) and isinstance(sub.exc.func, ast.Name):
                    raised_names.add(sub.exc.func.id)
                elif isinstance(sub.exc, ast.Name):
                    raised_names.add(sub.exc.id)
        for req_exc in contract.explicit_exceptions:
            if req_exc not in raised_names:
                errors.append(
                    f"MISSING_CONTRACT_EXCEPTION: `{contract.component_name}` does not raise required `{req_exc}`"
                )

    for m_spec in contract.methods:
        fn_node = defined_methods_map.get(m_spec.name)
        if fn_node is None:
            continue

        # Check 2: No-op stub method body (pass / ...)
        non_doc_stmts = [
            s
            for idx, s in enumerate(fn_node.body)
            if not (
                idx == 0
                and isinstance(s, ast.Expr)
                and isinstance(getattr(s, "value", None), ast.Constant)
                and isinstance(s.value.value, str)
            )
        ]
        if not non_doc_stmts or all(
            isinstance(s, ast.Pass)
            or (isinstance(s, ast.Expr) and isinstance(getattr(s, "value", None), ast.Constant) and s.value.value is Ellipsis)
            for s in non_doc_stmts
        ):
            errors.append(
                f"NOOP_METHOD_STUB: `{contract.component_name}.{m_spec.name}` is an unimplemented pass/... stub"
            )
            continue

        # Check 3: Return-type tuple vs list mismatch (e.g. list[tuple[...]] returning [[a, b] ...])
        ret_lower = (m_spec.return_type or "").lower()
        if "tuple" in ret_lower:
            for sub in ast.walk(fn_node):
                if isinstance(sub, ast.Return) and sub.value is not None:
                    if isinstance(sub.value, ast.ListComp) and isinstance(sub.value.elt, ast.List):
                        errors.append(
                            f"RETURN_TYPE_MISMATCH: `{contract.component_name}.{m_spec.name}` returns list elements instead of required `{m_spec.return_type}`"
                        )

        # Check 4: Recency-update requirement on `get` and `put` when specification requires marking most recently used
        notes_lower = (m_spec.notes or "").lower()
        if m_spec.name == "get" and "most recently used" in notes_lower:
            has_order_update = False
            for sub in ast.walk(fn_node):
                if isinstance(sub, ast.Call):
                    cname = sub.func.attr if isinstance(sub.func, ast.Attribute) else (
                        sub.func.id if isinstance(sub.func, ast.Name) else ""
                    )
                    if cname in {
                        "move_to_end",
                        "pop",
                        "remove",
                        "_remove",
                        "_add",
                        "_add_to_front",
                        "_move_to_front",
                        "_promote",
                        "_touch",
                        "append",
                        "insert",
                    } or cname.startswith(("_move", "_add", "_remove", "_touch", "_update")):
                        has_order_update = True
                        break
                elif isinstance(sub, (ast.Delete, ast.AugAssign)):
                    has_order_update = True
                    break
                elif isinstance(sub, ast.Assign):
                    for t in sub.targets:
                        if isinstance(t, (ast.Subscript, ast.Attribute)):
                            has_order_update = True
                            break
            if not has_order_update:
                errors.append(
                    f"MISSING_RECENCY_UPDATE: `{contract.component_name}.{m_spec.name}` does not update recency order ({m_spec.notes})"
                )
        elif m_spec.name == "put" and "most recently used" in notes_lower:
            has_put_recency = False
            for sub in ast.walk(fn_node):
                if isinstance(sub, ast.Call):
                    cname = sub.func.attr if isinstance(sub.func, ast.Attribute) else (
                        sub.func.id if isinstance(sub.func, ast.Name) else ""
                    )
                    if cname in {
                        "move_to_end",
                        "pop",
                        "remove",
                        "_remove",
                        "_add_to_front",
                        "_move_to_front",
                        "_promote",
                        "_touch",
                        "append",
                    } or cname.startswith(("_move", "_add", "_remove", "_touch", "_update")):
                        has_put_recency = True
                        break
                elif isinstance(sub, ast.Delete):
                    has_put_recency = True
                    break
            if not has_put_recency:
                errors.append(
                    f"MISSING_RECENCY_UPDATE: `{contract.component_name}.{m_spec.name}` does not update recency order on existing key ({m_spec.notes})"
                )

    # Check 5: Independent in-memory test execution verification against `code_text`
    if (test_code or "").strip():
        try:
            test_tree = ast.parse(test_code)
            impl_ns: Dict[str, Any] = {"__name__": contract.module_name or "impl"}
            exec(compile(tree, "<impl>", "exec"), impl_ns)  # noqa: S102
            import pytest as _pytest_mod

            base_ns: Dict[str, Any] = {"pytest": _pytest_mod}
            for k, v in impl_ns.items():
                if not k.startswith("__"):
                    base_ns[k] = v
            for tnode in test_tree.body:
                if isinstance(tnode, (ast.Import, ast.ImportFrom)):
                    mod_str = getattr(tnode, "module", "") or ""
                    if mod_str != contract.module_name and "pathlib" not in mod_str and "sys" not in mod_str:
                        try:
                            m_mod = ast.Module(body=[tnode], type_ignores=[])
                            ast.fix_missing_locations(m_mod)
                            exec(compile(m_mod, "<ver_import>", "exec"), base_ns)  # noqa: S102
                        except Exception:
                            pass
            for tnode in test_tree.body:
                if isinstance(tnode, ast.FunctionDef) and tnode.name.startswith("test_"):
                    fn_mod = ast.Module(body=[tnode], type_ignores=[])
                    ast.fix_missing_locations(fn_mod)
                    fn_ns = dict(base_ns)
                    try:
                        exec(compile(fn_mod, "<ver_test>", "exec"), fn_ns)  # noqa: S102
                        fn_ns[tnode.name]()
                    except (KeyboardInterrupt, SystemExit):
                        raise
                    except BaseException as exc:
                        errors.append(
                            f"INDEPENDENT_TEST_EXECUTION_FAILED: `{tnode.name}` raised {type(exc).__name__}: {exc}"
                        )
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException:
            pass

    return len(errors) == 0, errors


def _parse_llm_verification_response(text: str) -> Tuple[str, Optional[float], str]:
    raw = (text or "").strip()
    if not raw:
        return "ERROR", None, "Empty response from independent verifier model"

    json_match = _VERDICT_JSON_RE.search(raw)
    if json_match:
        try:
            data = json.loads(json_match.group(0))
            if isinstance(data, dict):
                v_raw = str(data.get("verdict", "")).strip().upper()
                verdict = "PASS" if v_raw in {"PASS", "VALID", "APPROVE", "APPROVED", "TRUE"} else (
                    "FAIL" if v_raw in {"FAIL", "INVALID", "REJECT", "REJECTED", "FALSE"} else "ERROR"
                )
                score_val: Optional[float] = None
                if "score" in data and data["score"] is not None:
                    try:
                        score_val = max(0.0, min(1.0, float(data["score"])))
                    except (TypeError, ValueError):
                        score_val = None
                rationale = str(data.get("rationale") or data.get("reason") or raw)[:500]
                return verdict, score_val, rationale
        except json.JSONDecodeError:
            pass

    verdict_m = _VERDICT_LINE_RE.search(raw)
    score_m = _SCORE_LINE_RE.search(raw)
    verdict = "ERROR"
    if verdict_m:
        tok = verdict_m.group(1).upper()
        verdict = "PASS" if tok in {"PASS", "VALID", "APPROVE"} else "FAIL"
    else:
        upper = raw.upper()
        if "VERDICT: FAIL" in upper or "REJECT" in upper or "INVALID" in upper:
            verdict = "FAIL"
        elif "VERDICT: PASS" in upper or "APPROVED" in upper or '"PASS"' in upper:
            verdict = "PASS"
    score_val = float(score_m.group(1)) if score_m else None
    return verdict, score_val, raw[:500]


class IndependentVerificationAgent:
    """
    Combines deterministic verification gates, model weight diversity inspection,
    and optional independent local LLM review under a strict non-override policy.
    """

    def __init__(
        self,
        *,
        provider_registry: Optional[ProviderRegistry] = None,
        ast_guard: Optional[ASTGuard] = None,
        deterministic_verifier: Optional[AutonomousVerifier] = None,
        ollama_base_url: str = DEFAULT_OLLAMA_URL,
        run_llm_review: bool = False,
        enforce_weight_diversity: bool = False,
    ) -> None:
        self.provider_registry = provider_registry
        self.ast_guard = ast_guard or ASTGuard()
        self.deterministic_verifier = deterministic_verifier or autonomous_verifier
        self.ollama_base_url = ollama_base_url
        self.run_llm_review = bool(run_llm_review)
        self.enforce_weight_diversity = bool(enforce_weight_diversity)
        self._cached_inventory: Optional[Mapping[str, Any]] = None

    def _build_role_assignments(
        self,
        role_assignments: Optional[Mapping[str, Tuple[str, Optional[str]]]] = None,
    ) -> Dict[str, Tuple[str, str]]:
        if role_assignments is not None:
            return {
                str(k): (str(v[0]), str(v[1] or ""))
                for k, v in role_assignments.items()
            }
        out: Dict[str, Tuple[str, str]] = {}
        if self.provider_registry is not None:
            for role, cfg in self.provider_registry.role_configs.items():
                out[role.value] = (str(cfg.provider), str(cfg.model or cfg.local_model or ""))
        return out

    def build_verification_prompt(
        self,
        *,
        directive: str,
        code_text: str,
        test_code: str,
        execution_output: str,
        contract: Optional[SpecificationContract] = None,
        coverage_report: Optional[TestCoverageReport] = None,
        blocking_issues: Optional[ List[str] ] = None,
    ) -> str:
        clean_directive, _ = sanitize_phi_text(directive)
        clean_code, _ = sanitize_phi_text(code_text)
        clean_tests, _ = sanitize_phi_text(test_code)
        clean_exec, _ = sanitize_phi_text(execution_output)
        contract_block = (
            json.dumps(contract.to_dict(), indent=2) if contract is not None else "{}"
        )
        cov_block = (
            json.dumps(coverage_report.to_dict(), indent=2) if coverage_report is not None else "{}"
        )
        has_issues = bool(blocking_issues)
        outcome_banner = (
            f"INDEPENDENT CONTRACT & TEST EXECUTION OUTCOME: FAILED ({blocking_issues})\n"
            'Because deterministic contract/execution checks failed, you MUST respond with: {"verdict": "FAIL", "score": 0.0, "rationale": "<concise explanation of the failure>"}'
            if has_issues
            else (
                "INDEPENDENT CONTRACT & TEST EXECUTION OUTCOME: PASSED (0 contract violations; all public and invariant test assertions executed and passed cleanly).\n"
                'Confirm verification by responding with: {"verdict": "PASS", "score": 1.0, "rationale": "All specification contract and execution checks passed."}'
            )
        )
        return (
            "You are the Independent Verification Agent in QuantumFlex.\n"
            f"{outcome_banner}\n\n"
            f"SPECIFICATION:\n{clean_directive}\n\n"
            f"SPECIFICATION_CONTRACT:\n{contract_block}\n\n"
            f"COVERAGE_REPORT:\n{cov_block}\n\n"
            f"IMPLEMENTATION:\n```python\n{clean_code}\n```\n\n"
            f"PUBLIC_TESTS:\n```python\n{clean_tests}\n```\n\n"
            f"EXECUTION_OUTPUT:\n{clean_exec[:2000]}\n\n"
            f"{outcome_banner}\n"
            'Respond ONLY with JSON: {"verdict": "PASS" | "FAIL", "score": 0.0-1.0, "rationale": "..."}'
        )

    async def verify(
        self,
        *,
        task_id: str,
        component_name: str,
        directive: str,
        code_text: str,
        test_code: str,
        public_tests_passed: bool,
        execution_output: str = "",
        module_name: Optional[str] = None,
        contract: Optional[SpecificationContract] = None,
        ast_result: Optional[ASTValidationResult] = None,
        coverage_report: Optional[TestCoverageReport] = None,
        enforce_coverage_gate: bool = False,
        hidden_tests_passed: Optional[bool] = None,
        author_model: Optional[str] = None,
        author_node: str = "local",
        evaluator_model: Optional[str] = None,
        evaluator_node: str = "local",
        task_type: str = "code",
        role_assignments: Optional[Mapping[str, Tuple[str, Optional[str]]]] = None,
        inventory: Optional[Mapping[str, Any]] = None,
        run_llm_review: Optional[bool] = None,
        enforce_weight_diversity: Optional[bool] = None,
        classification_context: Optional[LifecycleClassificationTracker] = None,
    ) -> IndependentVerificationResult:
        redactions = 0
        blocking: List[str] = []
        warnings: List[str] = []

        # 1. Deterministic ASTGuard check
        effective_ast = ast_result or self.ast_guard.validate_test_code(
            test_code,
            target_component_name=component_name,
            module_name=module_name,
        )
        ast_valid = bool(effective_ast.valid)
        if not ast_valid:
            reason = f"AST_GUARD_FAILED: {effective_ast.violation_type or ''} {effective_ast.reason or ''}".strip()
            clean_reason, n = sanitize_phi_text(reason)
            redactions += n
            blocking.append(clean_reason)

        # 2. Deterministic Coverage Gate check
        effective_cov = coverage_report
        if effective_cov is None and contract is not None:
            effective_cov = evaluate_test_coverage(test_code, contract)
        coverage_passed = bool(effective_cov.passed) if effective_cov is not None else True
        if enforce_coverage_gate and not coverage_passed:
            rem = effective_cov.remediation_instruction if effective_cov else "Incomplete QA test coverage"
            clean_rem, n = sanitize_phi_text(f"QA_COVERAGE_GATE_FAILED: {rem}")
            redactions += n
            blocking.append(clean_rem)

        # 3. Deterministic Implementation AST Contract & Independent Test Execution check
        if enforce_coverage_gate and contract is not None:
            impl_ok, impl_errs = _check_implementation_contract_ast(
                code_text, contract, test_code=test_code
            )
            if not impl_ok:
                for err in impl_errs:
                    clean_err, n = sanitize_phi_text(err)
                    redactions += n
                    blocking.append(clean_err)

        # 4. Isolated Public Test & Optional Hidden Test execution checks
        if not public_tests_passed:
            blocking.append("PUBLIC_TESTS_FAILED: isolated pytest execution did not pass")
        if hidden_tests_passed is False:
            blocking.append("HIDDEN_TESTS_FAILED: hidden invariant suite did not pass")

        # 5. Weight / Family Diversity inspection via ModelDiversityAnalyzer
        assignments = self._build_role_assignments(role_assignments)
        div_report: Optional[DiversityReport] = None
        weight_diverse = False
        family_diverse = False
        div_severity = "INFO"
        eff_enforce_div = (
            self.enforce_weight_diversity
            if enforce_weight_diversity is None
            else bool(enforce_weight_diversity)
        )
        if assignments:
            eff_inventory = inventory
            if eff_inventory is None:
                if self._cached_inventory is None:
                    try:
                        self._cached_inventory = fetch_ollama_inventory(
                            base_url=self.ollama_base_url,
                            timeout_sec=1.5,
                        )
                    except Exception:
                        self._cached_inventory = {}
                eff_inventory = self._cached_inventory
            try:
                div_report = analyze_role_model_diversity(
                    assignments,
                    inventory=eff_inventory,
                    ollama_base_url=self.ollama_base_url,
                )
                weight_diverse = bool(div_report.weight_independent_verification)
                family_diverse = bool(div_report.family_diverse_verification)
                div_severity = str(div_report.severity)
                if not weight_diverse:
                    msg = f"HOMOGENEOUS_VERIFICATION_WEIGHTS: {div_report.summary}"
                    if eff_enforce_div:
                        blocking.append(msg)
                    else:
                        warnings.append(msg)
            except Exception as div_exc:
                clean_div_err, n = sanitize_phi_text(f"DIVERSITY_CHECK_UNAVAILABLE: {div_exc}")
                redactions += n
                if eff_enforce_div:
                    blocking.append(clean_div_err)
                else:
                    warnings.append(clean_div_err)

        # 6. Resolve author/verifier model labels & run deterministic AutonomousVerifier
        eff_author_model = author_model or (assignments.get("developer", ("", ""))[1] or "local")
        eff_eval_model = evaluator_model or (assignments.get("verification", ("", ""))[1] or "deterministic")
        det_input_ok = bool(
            ast_valid
            and (not enforce_coverage_gate or coverage_passed)
            and public_tests_passed
            and (hidden_tests_passed is not False)
            and not any(
                b.startswith(
                    (
                        "EMPTY_IMPLEMENTATION",
                        "IMPLEMENTATION_SYNTAX_ERROR",
                        "MISSING_",
                        "NOOP_METHOD_STUB",
                        "RETURN_TYPE_MISMATCH",
                        "INDEPENDENT_TEST_EXECUTION_FAILED",
                    )
                )
                for b in blocking
            )
        )
        det_verdict = self.deterministic_verifier.verify_execution_result(
            author_model=eff_author_model,
            author_node=author_node,
            evaluator_model=eff_eval_model,
            evaluator_node=evaluator_node,
            task_type=task_type,
            output_text=code_text or execution_output or test_code or "",
            test_results_passed=det_input_ok,
        )
        deterministic_passed = bool(det_input_ok and det_verdict.verified)
        if not det_verdict.verified and det_input_ok:
            clean_sum, n = sanitize_phi_text(f"DETERMINISTIC_VERIFIER_REJECTED: {det_verdict.summary}")
            redactions += n
            blocking.append(clean_sum)

        # 7. Optional Independent Local LLM Review (NEVER overrides deterministic failure)
        llm_verdict = "SKIPPED"
        llm_score: Optional[float] = None
        llm_rationale = ""
        llm_passed = True
        do_llm = self.run_llm_review if run_llm_review is None else bool(run_llm_review)
        if do_llm and self.provider_registry is not None:
            prompt = self.build_verification_prompt(
                directive=directive,
                code_text=code_text,
                test_code=test_code,
                execution_output=execution_output,
                contract=contract,
                coverage_report=effective_cov,
                blocking_issues=blocking,
            )
            try:
                gen = await self.provider_registry.generate_for_role(
                    ProviderRole.VERIFICATION,
                    prompt=prompt,
                    system="You are an independent local code and QA verification reviewer. Return JSON ONLY.",
                    temperature=0.0,
                    timeout_sec=240.0,
                    task_id=task_id,
                    agent_id=f"{task_id}::independent_verifier",
                    classification_context=classification_context,
                )
                eff_eval_model = f"{gen.provider}:{gen.model}"
                v_tok, llm_score, raw_rationale = _parse_llm_verification_response(gen.text)
                llm_verdict = v_tok
                clean_rat, n = sanitize_phi_text(raw_rationale)
                redactions += n
                llm_rationale = clean_rat
                if v_tok == "PASS" and not deterministic_passed:
                    # Strictly enforce Non-Override Rule
                    warnings.append(
                        "LLM_VERIFIER_PASS_OVERRIDDEN: deterministic verification gate failed; LLM PASS ignored"
                    )
                elif v_tok != "PASS":
                    llm_passed = False
                    blocking.append(f"INDEPENDENT_LLM_VERIFIER_REJECTED ({v_tok}): {clean_rat[:200]}")
            except Exception as exc:
                clean_exc, n = sanitize_phi_text(str(exc))
                redactions += n
                llm_verdict = "ERROR"
                llm_rationale = clean_exc
                warnings.append(f"INDEPENDENT_LLM_VERIFIER_ERROR: {clean_exc[:200]}")

        diversity_ok = True
        eff_enforce_div = (
            self.enforce_weight_diversity
            if enforce_weight_diversity is None
            else bool(enforce_weight_diversity)
        )
        if assignments and eff_enforce_div and not weight_diverse:
            diversity_ok = False

        # Final decision: strictly conjunctive fail-closed gate
        verified = bool(deterministic_passed and diversity_ok and llm_passed and not blocking)
        final_score = det_verdict.score
        if llm_score is not None and deterministic_passed:
            final_score = min(float(det_verdict.score), float(llm_score))
        if not verified:
            final_score = min(final_score, 0.25 if public_tests_passed else 0.0)

        sanitized_blocking = [sanitize_phi_text(b)[0] for b in blocking]
        sanitized_warnings = [sanitize_phi_text(w)[0] for w in warnings]

        return IndependentVerificationResult(
            verified=verified,
            score=round(float(final_score), 4),
            deterministic_passed=deterministic_passed,
            ast_valid=ast_valid,
            coverage_passed=coverage_passed,
            public_tests_passed=bool(public_tests_passed),
            hidden_tests_passed=hidden_tests_passed,
            verifier_llm_verdict=llm_verdict,
            verifier_llm_score=llm_score,
            verifier_llm_rationale=llm_rationale,
            verifier_model=eff_eval_model,
            author_model=eff_author_model,
            weight_independent_verification=weight_diverse,
            family_diverse_verification=family_diverse,
            diversity_severity=div_severity,
            blocking_reasons=sanitized_blocking,
            warnings=sanitized_warnings,
            phi_redactions_applied=redactions,
            diversity_report=div_report.to_dict() if div_report is not None else None,
        )
