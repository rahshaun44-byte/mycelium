# mcp_layer/providers/qa_test_architect.py
"""
QuantumFlex v3.6.2 — Component 1: Intelligent QA Test Architect
===============================================================
Operates strictly from the engineering specification (blind to Developer code)
to prevent test-developer circular bias and oracle-repair test collapse:

  1. Parses the engineering directive into a structured `SpecificationContract`
     (constructor signature, public methods, explicit exceptions, boundary rules).
  2. Builds comprehensive test generation prompts covering initialization (positive
     and boundary), normal operation, edge cases, invalid inputs, and method
     interactions.
  3. Validates AST structure + public API coverage (`TestCoverageReport`) and
     rejects incomplete or collapsed single-case suites before development begins.
  4. Guides oracle repair without allowing covered methods or positive-case tests
     to be stripped away.
"""

from __future__ import annotations

import ast
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from mcp_layer.ast_guard import ASTGuard, ASTValidationResult
from mcp_layer.reference_oracle import ReferenceOracle, ReferenceValidationResult


@dataclass(frozen=True)
class MethodSpec:
    name: str
    signature: str
    parameters: List[str] = field(default_factory=list)
    return_type: str = ""
    notes: str = ""


@dataclass
class SpecificationContract:
    component_name: str
    module_name: str
    constructor_sig: str = ""
    constructor_params: List[str] = field(default_factory=list)
    methods: List[MethodSpec] = field(default_factory=list)
    explicit_exceptions: List[str] = field(default_factory=list)
    boundary_rules: List[str] = field(default_factory=list)
    expects_positive_capacity_or_size: bool = False

    def method_names(self) -> List[str]:
        return [m.name for m in self.methods]

    def required_categories(self) -> List[str]:
        cats = ["initialization", "normal_operation"]
        if self.boundary_rules or self.expects_positive_capacity_or_size:
            cats.append("boundary_conditions")
        if self.explicit_exceptions or any(
            m.return_type.strip().lower() == "bool" for m in self.methods
        ):
            cats.append("invalid_or_negative_path")
        if len(self.methods) >= 2:
            cats.append("method_interactions")
        return cats

    def to_dict(self) -> Dict[str, Any]:
        return {
            "component_name": self.component_name,
            "module_name": self.module_name,
            "constructor_sig": self.constructor_sig,
            "constructor_params": list(self.constructor_params),
            "methods": [asdict(m) for m in self.methods],
            "explicit_exceptions": list(self.explicit_exceptions),
            "boundary_rules": list(self.boundary_rules),
            "required_categories": self.required_categories(),
        }


@dataclass
class TestCoverageReport:
    passed: bool
    total_test_functions: int
    required_min_tests: int
    extracted_methods: List[str]
    covered_methods: List[str]
    missing_methods: List[str]
    categories_covered: List[str]
    missing_categories: List[str]
    has_positive_initialization: bool
    trivial_only: bool
    assertion_count: int
    coverage_score: float
    remediation_instruction: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _split_param_names(param_str: str) -> List[str]:
    names: List[str] = []
    if not param_str.strip():
        return names
    # Split top-level commas only (ignore nested e.g. list[tuple[float, float]])
    depth = 0
    buf: List[str] = []
    parts: List[str] = []
    for ch in param_str:
        if ch in "([{" :
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf).strip())

    for p in parts:
        p = p.split("=", 1)[0].split(":", 1)[0].strip()
        if p and p != "self" and p != "cls":
            names.append(p)
    return names


def extract_specification_contract(
    directive: str,
    component_name: str,
    module_name: str,
) -> SpecificationContract:
    """Deterministically parses backticked constructor/methods/rules from directive."""
    ctor_sig = f"{component_name}()"
    ctor_params: List[str] = []
    ctor_pat = re.compile(rf"`({re.escape(component_name)}\(([^`]*?)\))`")
    m_ctor = ctor_pat.search(directive)
    if m_ctor:
        ctor_sig = m_ctor.group(1)
        ctor_params = _split_param_names(m_ctor.group(2))

    # Match `method(args) -> RetType` or `method(args)` inside directive backticks
    method_pat = re.compile(
        r"`([a-z][a-zA-Z0-9_]*)\(([^`]*?)\)(?:\s*->\s*([^`]+))?`(?:\s*\(([^)]+)\))?"
    )
    methods: List[MethodSpec] = []
    seen_names: Set[str] = set()
    for match in method_pat.finditer(directive):
        m_name = match.group(1)
        if m_name in seen_names:
            continue
        seen_names.add(m_name)
        args_raw = match.group(2).strip()
        ret_raw = (match.group(3) or "").strip()
        notes = (match.group(4) or "").strip()
        sig = f"{m_name}({args_raw})" + (f" -> {ret_raw}" if ret_raw else "")
        methods.append(
            MethodSpec(
                name=m_name,
                signature=sig,
                parameters=_split_param_names(args_raw),
                return_type=ret_raw,
                notes=notes,
            )
        )

    exc_matches = re.findall(r"raises?\s+([A-Z][A-Za-z0-9_]+Error|Exception)", directive, flags=re.IGNORECASE)
    explicit_exceptions = list(dict.fromkeys(exc_matches))

    boundary_keywords = (
        r"(?:capacity\s*<=\s*0|empty|if\s+full|evict|overwrite|cyclic|odd|<=|>=\s*\d+|false\s+positive|bounded)"
    )
    boundary_rules = list(dict.fromkeys(re.findall(boundary_keywords, directive, flags=re.IGNORECASE)))

    pos_cap = any(
        p in ("capacity", "expected_elements", "max_size", "fill_rate")
        for p in ctor_params
    ) or bool(re.search(r"\b(?:capacity|expected_elements|max_size)\b", directive, re.IGNORECASE))

    return SpecificationContract(
        component_name=component_name,
        module_name=module_name,
        constructor_sig=ctor_sig,
        constructor_params=ctor_params,
        methods=methods,
        explicit_exceptions=explicit_exceptions,
        boundary_rules=boundary_rules,
        expects_positive_capacity_or_size=pos_cap,
    )


def _literal_numeric_value(node: ast.AST) -> Optional[float]:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
        if isinstance(node.operand.value, (int, float)):
            return -float(node.operand.value)
    return None


def evaluate_test_coverage(
    test_code: str,
    contract: SpecificationContract,
) -> TestCoverageReport:
    """
    AST-level test completeness verifier ensuring QA tests actually cover every
    public method in `contract`, exercise positive initialization alongside
    boundaries, and contain real multi-method behavioral assertions.
    """
    extracted = contract.method_names()
    required_min = 3 if len(extracted) >= 2 else 2
    try:
        tree = ast.parse(test_code)
    except SyntaxError as exc:
        return TestCoverageReport(
            passed=False,
            total_test_functions=0,
            required_min_tests=required_min,
            extracted_methods=extracted,
            covered_methods=[],
            missing_methods=extracted,
            categories_covered=[],
            missing_categories=contract.required_categories(),
            has_positive_initialization=False,
            trivial_only=True,
            assertion_count=0,
            coverage_score=0.0,
            remediation_instruction=f"Test suite has SyntaxError on line {exc.lineno}: {exc.msg}",
        )

    test_fns: List[ast.FunctionDef | ast.AsyncFunctionDef] = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
    ]

    called_names: Set[str] = set()
    ctor_calls: List[ast.Call] = []
    has_non_trivial_assert = False
    total_asserts = 0
    has_raises = False
    max_distinct_methods_in_one_test = 0
    has_zero_or_neg_ctor_arg = False
    has_pos_ctor_arg = False
    has_false_expectation = False

    method_set = set(extracted)

    for fn in test_fns:
        fn_methods: Set[str] = set()
        for sub in ast.walk(fn):
            if isinstance(sub, ast.Assert):
                total_asserts += 1
                # Detect trivial `assert True`
                if not (isinstance(sub.test, ast.Constant) and sub.test.value is True):
                    has_non_trivial_assert = True
                if isinstance(sub.test, ast.Compare):
                    for comp in sub.test.comparators:
                        if isinstance(comp, ast.Constant) and comp.value is False:
                            has_false_expectation = True
                    if isinstance(sub.test.left, ast.UnaryOp) and isinstance(sub.test.left.op, ast.Not):
                        has_false_expectation = True
            if isinstance(sub, ast.Attribute):
                if sub.attr == "raises":
                    has_raises = True
                if isinstance(sub.ctx, ast.Load) and sub.attr in method_set:
                    called_names.add(sub.attr)
                    fn_methods.add(sub.attr)
            if isinstance(sub, ast.Call):
                if isinstance(sub.func, ast.Attribute):
                    called_names.add(sub.func.attr)
                    if sub.func.attr in method_set:
                        fn_methods.add(sub.func.attr)
                    if sub.func.attr == "raises":
                        has_raises = True
                elif isinstance(sub.func, ast.Name):
                    if sub.func.id == contract.component_name:
                        ctor_calls.append(sub)
                    elif sub.func.id in method_set:
                        called_names.add(sub.func.id)
                        fn_methods.add(sub.func.id)
        max_distinct_methods_in_one_test = max(max_distinct_methods_in_one_test, len(fn_methods))

    for c in ctor_calls:
        vals: List[float] = []
        for a in c.args:
            v = _literal_numeric_value(a)
            if v is not None:
                vals.append(v)
        for kw in c.keywords:
            v = _literal_numeric_value(kw.value)
            if v is not None:
                vals.append(v)
        for v in vals:
            if v > 0:
                has_pos_ctor_arg = True
            else:
                has_zero_or_neg_ctor_arg = True

    if contract.expects_positive_capacity_or_size:
        has_positive_init = has_pos_ctor_arg or (bool(ctor_calls) and not has_zero_or_neg_ctor_arg)
    else:
        has_positive_init = bool(ctor_calls) or bool(called_names)

    covered = [m for m in extracted if m in called_names]
    missing_methods = [m for m in extracted if m not in called_names]

    covered_cats: List[str] = []
    if has_positive_init and ctor_calls:
        covered_cats.append("initialization")
    if has_non_trivial_assert and bool(covered) and has_positive_init:
        covered_cats.append("normal_operation")
    if has_zero_or_neg_ctor_arg or has_raises or has_false_expectation or len(test_fns) >= 3:
        covered_cats.append("boundary_conditions")
    if has_raises or has_false_expectation or has_zero_or_neg_ctor_arg:
        covered_cats.append("invalid_or_negative_path")
    if max_distinct_methods_in_one_test >= 2:
        covered_cats.append("method_interactions")

    req_cats = contract.required_categories()
    missing_cats = [c for c in req_cats if c not in covered_cats]
    trivial_only = (not has_non_trivial_assert) or (len(test_fns) < 2 and len(extracted) >= 2)

    passed = (
        len(test_fns) >= required_min
        and not missing_methods
        and has_positive_init
        and not trivial_only
        and not missing_cats
    )

    method_ratio = (len(covered) / len(extracted)) if extracted else (1.0 if has_non_trivial_assert else 0.0)
    cat_ratio = (len([c for c in req_cats if c in covered_cats]) / len(req_cats)) if req_cats else 1.0
    score = round(0.5 * method_ratio + 0.3 * cat_ratio + 0.2 * (1.0 if not trivial_only else 0.0), 3)

    reasons: List[str] = []
    if len(test_fns) < required_min:
        reasons.append(f"Only {len(test_fns)} test functions found; need at least {required_min}.")
    if missing_methods:
        reasons.append(f"Untested public methods from specification: {missing_methods}.")
    if not has_positive_init:
        reasons.append(f"Missing positive non-zero initialization of `{contract.component_name}` (tests cannot cover only 0/negative capacity).")
    if missing_cats:
        reasons.append(f"Missing required test categories: {missing_cats}.")
    if trivial_only:
        reasons.append("Test assertions are trivial; add behavioral assertions verifying return values and state transitions.")

    return TestCoverageReport(
        passed=passed,
        total_test_functions=len(test_fns),
        required_min_tests=required_min,
        extracted_methods=extracted,
        covered_methods=covered,
        missing_methods=missing_methods,
        categories_covered=covered_cats,
        missing_categories=missing_cats,
        has_positive_initialization=has_positive_init,
        trivial_only=trivial_only,
        assertion_count=total_asserts,
        coverage_score=score,
        remediation_instruction=" ".join(reasons),
    )


class QATestArchitect:
    """
    Component 1 orchestrator for blind specification-driven QA test design,
    static coverage gating, and non-destructive oracle repair.
    """

    def extract_specification_contract(
        self,
        directive: str,
        component_name: str,
        module_name: str,
    ) -> SpecificationContract:
        return extract_specification_contract(directive, component_name, module_name)

    def evaluate_test_coverage(
        self,
        test_code: str,
        contract: SpecificationContract,
    ) -> TestCoverageReport:
        return evaluate_test_coverage(test_code, contract)

    def build_qa_generation_prompt(
        self,
        contract: SpecificationContract,
        directive: str,
    ) -> str:
        methods_block = "\n".join(f"  - `{m.signature}`" + (f" ({m.notes})" if m.notes else "") for m in contract.methods)
        if not methods_block:
            methods_block = "  - All public methods described in the directive"
        exc_block = (
            f"- Explicit exceptions to test with `with pytest.raises(...):`: {', '.join(contract.explicit_exceptions)}.\n"
            "- Do NOT assert ValueError/TypeError unless explicitly specified in the directive.\n"
            if contract.explicit_exceptions
            else "- Do NOT invent unprompted exceptions (`pytest.raises(ValueError)`) unless explicitly stated in the directive.\n"
        )
        return (
            f"You are a QA automation engineer and Test Architect.\n"
            f"Design an independent, comprehensive pytest suite STRICTLY from the specification below (you do NOT have implementation code).\n"
            f"Module to test: {contract.module_name}\n"
            f"Target component: `{contract.constructor_sig}`\n"
            f"Directive: {directive}\n"
            f"Extracted Public API Contract (EVERY method below MUST be tested):\n{methods_block}\n"
            f"Mandatory Test Coverage Categories (generate >= {max(3, min(max(len(contract.methods), 1), 5))} distinct `def test_*` functions):\n"
            f"1. Initialization: positive capacity/size AND boundary inputs (e.g., 0 or empty state).\n"
            f"2. Normal operation: verify exact return values for EVERY listed method.\n"
            f"3. Boundary & invalid paths: empty/full conditions, missing keys returning None/False, return types (e.g. tuple vs list).\n"
            f"4. Method interactions & invariants: multi-step sequences (e.g., insert/get-promote/evict, push/overwrite/pop, add/remove/merge, proof roundtrip).\n"
            f"Rules:\n"
            f"- All classes from `{contract.module_name}` are ALREADY imported via `from {contract.module_name} import *`.\n"
            f"- NEVER redeclare, subclass, or mock `{contract.component_name}`.\n"
            f"- NEVER use pytest fixtures or assert internal private attributes (`obj._*`).\n"
            f"- For probabilistic/hash structures (BloomFilter, MerkleTree), test behavioral/roundtrip invariants rather than guessing magic hashes.\n"
            f"{exc_block}"
            f"- Output ONLY valid Python pytest code inside a ```python block."
        )

    def build_qa_repair_prompt(
        self,
        *,
        contract: SpecificationContract,
        directive: str,
        current_test: str,
        coverage_report: Optional[TestCoverageReport] = None,
        ast_result: Optional[ASTValidationResult] = None,
        oracle_feedback: str = "",
        failure_details: str = "",
    ) -> str:
        issues: List[str] = []
        if ast_result is not None and not ast_result.valid:
            issues.append(f"AST Guard Failure ({ast_result.violation_type}): {ast_result.remediation_instruction}")
        if coverage_report is not None and not coverage_report.passed:
            issues.append(f"Coverage Incomplete: {coverage_report.remediation_instruction}")
        if oracle_feedback or failure_details:
            issues.append(f"Reference Execution Feedback: {oracle_feedback}\n{failure_details}")

        req_methods = ", ".join(contract.method_names()) or contract.component_name
        header = (
            "You are a QA automation engineer repairing a pytest test suite that failed against the certified reference implementation.\n"
            if (oracle_feedback or failure_details)
            else "You are a QA automation engineer repairing a pytest test suite.\n"
        )
        return (
            f"{header}"
            f"Module: {contract.module_name} | Component: {contract.component_name}\n"
            f"Directive: {directive}\n"
            f"Required Public Methods (MUST ALL REMAIN TESTED): {req_methods}\n"
            f"Current Tests:\n```python\n{current_test}\n```\n"
            f"Issues to Fix:\n" + "\n".join(issues) + "\n"
            f"CRITICAL REPAIR RULES:\n"
            f"- NEVER delete valid positive-capacity tests or drop required methods to trivially pass!\n"
            f"- Fix ONLY defective assertions/expectations to match the reference implementation output and specification.\n"
            f"- Keep at least {max(3, min(max(len(contract.methods), 1), 5))} `def test_*` functions covering ALL required methods.\n"
            f"- Output ONLY valid pytest code inside a ```python block."
        )

    def verify_tests_executable(
        self,
        *,
        test_code: str,
        contract: SpecificationContract,
        ast_guard_inst: ASTGuard,
        reference_oracle_inst: ReferenceOracle,
        timeout_sec: float = 15.0,
    ) -> Tuple[ASTValidationResult, TestCoverageReport, Optional[ReferenceValidationResult]]:
        ast_res = ast_guard_inst.validate_test_code(
            test_code=test_code,
            target_component_name=contract.component_name,
            module_name=contract.module_name,
        )
        cov_res = self.evaluate_test_coverage(test_code, contract)
        if not ast_res.valid:
            return ast_res, cov_res, None
        oracle_res = reference_oracle_inst.pre_validate_test_suite(
            test_code=test_code,
            module_name=contract.module_name,
            target_component_name=contract.component_name,
            timeout_sec=timeout_sec,
        )
        return ast_res, cov_res, oracle_res
