# mcp_layer/ast_guard.py
"""
QuantumFlex AST Test Guard (Milestone v3.4)
===========================================
Deterministic AST analysis for agent-generated test suites.
Enforces non-negotiable test oracle invariants:
1. Zero Redeclaration / Shadowing (TEST_ORACLE_CONTAMINATION):
   Tests must NEVER redefine the target component class or mock implementations.
2. Non-Empty Test Collection (EMPTY_TEST_SUITE):
   Tests must define at least one valid `test_*` function (preventing Pytest Exit 5).
3. Public Interface Adherence:
   Warns or blocks assertions against internal private attributes (_*).
4. Structural Syntactic Validity:
   Ensures the test file is valid Python AST before sandboxed execution.
"""

from __future__ import annotations

import ast
import logging
from dataclasses import dataclass, field
from typing import List, Optional, Set

logger = logging.getLogger("qflex.ast_guard")


class ASTViolationType:
    TEST_ORACLE_CONTAMINATION = "TEST_ORACLE_CONTAMINATION"
    EMPTY_TEST_SUITE = "EMPTY_TEST_SUITE"
    SYNTAX_ERROR = "SYNTAX_ERROR"
    INVALID_STRUCTURE = "INVALID_STRUCTURE"


@dataclass
class ASTValidationResult:
    valid: bool
    violation_type: Optional[str] = None
    reason: str = ""
    remediation_instruction: str = ""
    test_function_count: int = 0
    declared_classes: List[str] = field(default_factory=list)
    declared_test_functions: List[str] = field(default_factory=list)


class ASTGuard:
    """
    Static invariant validator for autonomous QA test generation.
    """

    def __init__(self, block_private_attribute_assertions: bool = False) -> None:
        self.block_private_assertions = block_private_attribute_assertions

    def validate_test_code(
        self,
        test_code: str,
        target_component_name: str,
        module_name: Optional[str] = None,
    ) -> ASTValidationResult:
        """
        Parses and verifies agent-generated test code.
        """
        # 1. Parse Python AST
        try:
            tree = ast.parse(test_code)
        except SyntaxError as syn_err:
            return ASTValidationResult(
                valid=False,
                violation_type=ASTViolationType.SYNTAX_ERROR,
                reason=f"SyntaxError on line {syn_err.lineno}: {syn_err.msg}",
                remediation_instruction=(
                    f"CRITICAL SYNTAX ERROR: The generated test code has a SyntaxError on line {syn_err.lineno}: {syn_err.msg}. "
                    "Ensure valid Python syntax, proper indentation, and closed brackets."
                ),
            )
        except Exception as exc:
            return ASTValidationResult(
                valid=False,
                violation_type=ASTViolationType.INVALID_STRUCTURE,
                reason=f"Failed to parse AST: {exc}",
                remediation_instruction="The test code could not be parsed into valid Python AST. Provide clean, well-formed Python code.",
            )

        # 2. Inspect Class Definitions
        target_norm = target_component_name.strip().lower()
        declared_classes: List[str] = []
        contaminated_classes: List[str] = []

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                cls_name = node.name
                declared_classes.append(cls_name)
                # Check for direct or fuzzy class redeclaration
                is_exact_match = cls_name.lower() == target_norm
                is_partial_component = (
                    target_norm in cls_name.lower()
                    and not cls_name.startswith("Test")
                    and not cls_name.endswith("Test")
                    and not cls_name.endswith("Fixture")
                )
                is_non_test_class = not (
                    cls_name.startswith("Test") or cls_name.endswith("Test") or cls_name.endswith("Fixture")
                )

                if is_exact_match or is_partial_component:
                    contaminated_classes.append(cls_name)
                elif is_non_test_class and not cls_name.startswith("_"):
                    # Any non-test class declared in a test file is suspicious
                    contaminated_classes.append(cls_name)

        if contaminated_classes:
            bad_classes_str = ", ".join(f"`class {c}`" for c in contaminated_classes)
            return ASTValidationResult(
                valid=False,
                violation_type=ASTViolationType.TEST_ORACLE_CONTAMINATION,
                reason=f"Test file declares production/mock classes: {bad_classes_str}",
                remediation_instruction=(
                    f"CRITICAL TEST ORACLE CONTAMINATION: You declared {bad_classes_str} inside the test file! "
                    f"DO NOT redeclare, mock, or reimplement `{target_component_name}`. "
                    f"The class `{target_component_name}` is already provided by the system. "
                    f"Write ONLY test functions starting with `test_` that instantiate `{target_component_name}` directly. "
                    f"Remove all `class {target_component_name}` definitions immediately."
                ),
                declared_classes=declared_classes,
            )

        # 3. Inspect Test Functions
        test_functions: List[str] = []
        for node in ast.iter_child_nodes(tree):
            # Top-level test functions
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("test_") or node.name.startswith("test"):
                    test_functions.append(node.name)
            # Test classes containing methods
            elif isinstance(node, ast.ClassDef) and (node.name.startswith("Test") or node.name.endswith("Test")):
                for member in node.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if member.name.startswith("test_") or member.name.startswith("test"):
                            test_functions.append(f"{node.name}.{member.name}")

        if not test_functions:
            return ASTValidationResult(
                valid=False,
                violation_type=ASTViolationType.EMPTY_TEST_SUITE,
                reason="No test functions (def test_*) found in test file.",
                remediation_instruction=(
                    "CRITICAL EMPTY TEST SUITE: The test file contains 0 test functions starting with `def test_`! "
                    "Pytest will exit with error code 5 (NO_TESTS_COLLECTED). "
                    f"You MUST define at least 3-5 pytest test functions (e.g. `def test_basic_operation():`, `def test_edge_cases():`) "
                    f"testing the public behavior of `{target_component_name}`."
                ),
                test_function_count=0,
                declared_classes=declared_classes,
                declared_test_functions=[],
            )

        # 4. Optional: Check for private attribute assertions
        if self.block_private_assertions:
            private_asserts: List[str] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Assert):
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Attribute) and sub.attr.startswith("_") and not sub.attr.startswith("__"):
                            private_asserts.append(sub.attr)
            if private_asserts:
                return ASTValidationResult(
                    valid=False,
                    violation_type=ASTViolationType.INVALID_STRUCTURE,
                    reason=f"Test asserts private attributes: {', '.join(set(private_asserts))}",
                    remediation_instruction=(
                        f"DO NOT assert private attributes ({', '.join(set(private_asserts))}). "
                        "Test ONLY through public methods and properties specified in the directive."
                    ),
                    test_function_count=len(test_functions),
                    declared_classes=declared_classes,
                    declared_test_functions=test_functions,
                )

        return ASTValidationResult(
            valid=True,
            test_function_count=len(test_functions),
            declared_classes=declared_classes,
            declared_test_functions=test_functions,
        )


# Global singleton
ast_guard = ASTGuard()
