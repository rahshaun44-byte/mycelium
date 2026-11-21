# mcp_layer/providers/autonomous_failure_recovery.py
"""
QuantumFlex v3.6.2 — Component 3: Autonomous Failure Recovery Engine.

Responsibilities:
1. Diagnose public test, independent verifier, or hidden invariant failure modes
   into structured failure categories and actionable root-cause codes.
2. Construct SpecificationContract-aligned targeted Developer repair prompts
   without leaking raw hidden test assertions or PHI into prompts/logs.
3. Trigger COMPLETE public + verifier + hidden suite revalidation after recovery,
   while permanently preserving `initial_hidden_passed` / `initial_public_passed`
   accountability so a rework recovery never rewrites initial-attempt telemetry.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from mcp_layer.providers.agent_failure_analyzer import FailureCategory
from mcp_layer.providers.independent_verifier import IndependentVerificationResult
from mcp_layer.providers.qa_test_architect import SpecificationContract
from mcp_layer.security.data_classification_guard import (
    sanitize_phi_structure,
    sanitize_phi_text,
)

_NAME_ERROR_RE = re.compile(r"NameError:\s+name\s+'([^']+)'\s+is not defined")
_DID_NOT_RAISE_RE = re.compile(r"DID NOT RAISE\s+<class '([^']+)'>|Failed:\s+DID NOT RAISE\s+(\S+)", re.IGNORECASE)
_ATTR_ERROR_RE = re.compile(r"AttributeError:\s+'([^']+)'\s+object has no attribute\s+'([^']+)'")
# The failing comparison as pytest reports it: "E   assert X == Y" or "AssertionError: assert X == Y".
_FAILED_COMPARISON_RE = re.compile(r"(?:^E\s+|AssertionError:\s*)assert (.+?) (?:==|!=) (.+?)\s*$", re.MULTILINE)
_DIFF_OPEN_TUPLE_RE = re.compile(r"^E\s+[-+]\s*\($", re.MULTILINE)
_DIFF_OPEN_LIST_RE = re.compile(r"^E\s+[-+]\s*\[$", re.MULTILINE)
_CONTAINER_TYPE_ERROR_RE = re.compile(
    r"TypeError:.*\b(?:list|tuple)\b|isinstance\(.*\b(?:tuple|list)\b", re.IGNORECASE)


def _bracket_shape(expr: str) -> str:
    return re.sub(r"[^\[\]()]", "", expr)


def container_type_evidence(failure_output: str) -> bool:
    """v3.6.6: True only when the failure itself shows a list/tuple container mismatch.

    Evidence is one of:
    - a failed comparison whose two sides have the same nesting but different brackets,
      e.g. `[[1.0, 5.0]] == [(1.0, 5.0)]` or `[0.0, 3.0] == (0.0, 3.0)`;
    - pytest's diff opening one side with `(` and the other with `[`;
    - a list/tuple TypeError or a failed isinstance check on tuple/list.
    A wrong value such as `[] == [(1.0, 4.0)]` is not evidence. Before v3.6.6, any AssertionError
    on a component whose spec returns tuples was labelled a container mismatch.
    """
    text = failure_output or ""
    for left, right in _FAILED_COMPARISON_RE.findall(text):
        ls, rs = _bracket_shape(left), _bracket_shape(right)
        as_lists = lambda shape: shape.replace("(", "[").replace(")", "]")  # noqa: E731
        if ls and rs and ls != rs and as_lists(ls) == as_lists(rs):
            return True
    if _DIFF_OPEN_TUPLE_RE.search(text) and _DIFF_OPEN_LIST_RE.search(text):
        return True
    return bool(_CONTAINER_TYPE_ERROR_RE.search(text))


@dataclass
class RecoveryDirective:
    task_id: str
    attempt: int
    failure_stage: str  # "public_test" | "independent_verifier" | "hidden_test" | "qa_coverage"
    failure_category: str
    root_cause_codes: List[str]
    summary: str
    targeted_instructions: List[str]
    developer_repair_prompt: str
    requires_complete_revalidation: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_phi_structure(asdict(self))


@dataclass
class RevalidationRecord:
    task_id: str
    initial_public_passed: bool
    initial_hidden_passed: Optional[bool]
    recovery_attempted: bool
    recovery_attempts: int
    revalidated_public_passed: bool
    revalidated_hidden_passed: Optional[bool]
    revalidated_verifier_passed: Optional[bool]
    complete_suite_revalidated: bool
    initial_failure_preserved: bool
    recovery_succeeded: bool
    directives: List[Dict[str, Any]] = field(default_factory=list)
    final_code: str = ""
    revalidation_summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        # Keep summary/directives PHI-safe without printing full source blobs unless small
        return sanitize_phi_structure(data)


def diagnose_failure(
    failure_output: str,
    *,
    failure_stage: str = "public_test",
    verifier_result: Optional[IndependentVerificationResult] = None,
    contract: Optional[SpecificationContract] = None,
    code_text: str = "",
) -> Tuple[str, List[str], List[str], str]:
    """
    Analyzes execution/verifier failure text + SpecificationContract to classify
    the failure category, concrete root-cause codes, and targeted remediation steps.
    """
    clean_output, _ = sanitize_phi_text(failure_output or "")
    out_lower = clean_output.lower()

    root_codes: List[str] = []
    instructions: List[str] = []
    category = FailureCategory.IMPLEMENTATION_DEFECT

    # 1. Verifier QA/AST blocking diagnostics
    if verifier_result is not None and verifier_result.blocking_reasons:
        joined_block = " ".join(verifier_result.blocking_reasons).upper()
        if "QA_COVERAGE_GATE_FAILED" in joined_block or "AST_GUARD_FAILED" in joined_block:
            category = FailureCategory.TEST_GENERATION_DEFECT
            root_codes.append("WEAK_OR_INVALID_QA_TESTS")
            instructions.append(
                "Repair or regenerate public unit tests to cover every contract method, "
                "positive/boundary initialization, invalid paths, and method interactions."
            )
        if "MISSING_CONTRACT_METHODS" in joined_block or "MISSING_COMPONENT_DEFINITION" in joined_block:
            root_codes.append("API_CONTRACT_MISMATCH")
            if contract is not None:
                instructions.append(
                    f"Implement `{contract.component_name}` with exact methods: {contract.method_names()}."
                )
        if "MISSING_RECENCY_UPDATE" in joined_block:
            root_codes.append("RECENCY_OR_STATE_ORDERING")
            instructions.append(
                "In BOTH `get(key)` and existing-key `put(key, value)`, explicitly call `move_to_end(key)` "
                "or `pop(key)` before re-inserting so existing-key updates also mark the key as most recently used."
            )

    # 2. Missing symbol / import (e.g. NameError: name 'Any' is not defined)
    name_m = _NAME_ERROR_RE.search(clean_output)
    if name_m or "nameerror:" in out_lower:
        sym = name_m.group(1) if name_m else "referenced symbol"
        root_codes.append("MISSING_IMPORT_OR_SYMBOL")
        instructions.append(
            f"Ensure `{sym}` (and all typing annotations such as Any, Optional, Tuple, List, Dict) "
            "are explicitly imported at module top before use."
        )

    # 3. Missing attribute / wrong signature
    attr_m = _ATTR_ERROR_RE.search(clean_output)
    if attr_m or "typeerror:" in out_lower and ("positional argument" in out_lower or "keyword argument" in out_lower):
        root_codes.append("API_CONTRACT_MISMATCH")
        if attr_m:
            instructions.append(
                f"Class `{attr_m.group(1)}` is missing required method/attribute `{attr_m.group(2)}`; "
                "implement all methods declared in the specification contract with matching parameters."
            )
        else:
            instructions.append(
                "Verify `__init__` and every public method parameter names, defaults, and arity "
                "against the specification contract."
            )

    # 4. Return container / type mismatch (e.g. list vs tuple in interval/pair APIs), only on
    #    evidence in the failure itself; the spec's return types alone prove nothing (v3.6.6).
    if container_type_evidence(clean_output):
        root_codes.append("TYPE_MISMATCH_RETURN_CONTAINER")
        instructions.append(
            "Verify exact return container types against the specification (for example return "
            "`tuple` / `list[tuple[...]]` rather than `list` / `list[list[...]]`)."
        )

    # 5. LRU / Recency / Eviction ordering defects
    method_names_lower = {m.lower() for m in (contract.method_names() if contract else [])}
    is_cache_or_buffer = (({"get", "put"} & method_names_lower) == {"get", "put"}) or any(
        kw in (contract.component_name.lower() if contract else "")
        for kw in ("lru", "cache", "buffer", "queue", "ring")
    )
    if is_cache_or_buffer and ("assertionerror" in out_lower or "evict" in out_lower or "order" in out_lower or "capacity" in out_lower):
        root_codes.append("RECENCY_OR_STATE_ORDERING")
        instructions.append(
            "Audit state recency and eviction ordering: in BOTH `get(key)` hits AND existing-key "
            "`put(key, value)` updates, explicitly move `key` to the most-recent position "
            "(e.g. call `move_to_end(key)` or `pop(key)` before re-inserting, because "
            "`d[key] = value` on an existing key does NOT update recency order in Python) "
            "before evicting the least-recently-used entry when at capacity."
        )

    # 6. Exception / Negative-path contract defects
    raise_m = _DID_NOT_RAISE_RE.search(clean_output)
    if raise_m or ("valueerror" in out_lower and ("did not raise" in out_lower or "assertionerror" in out_lower)):
        root_codes.append("MISSING_OR_WRONG_EXCEPTION")
        expected_exc = (raise_m.group(1) or raise_m.group(2)) if raise_m else (
            ", ".join(contract.explicit_exceptions) if contract and contract.explicit_exceptions else "ValueError"
        )
        instructions.append(
            f"Enforce strict input validation at `__init__` and mutator boundaries and raise `{expected_exc}` "
            "for invalid/non-positive/out-of-range arguments."
        )

    # 7. Mathematical / Sizing / Boundary formula errors (e.g., negative/zero size calculation)
    if (
        "zerodivisionerror" in out_lower
        or "math domain error" in out_lower
        or "bit_size" in out_lower
        or "false_positive" in out_lower
        or "size == 0" in out_lower
        or " <= 0" in out_lower
        or (contract is not None and contract.expects_positive_capacity_or_size and "assertionerror" in out_lower)
    ):
        root_codes.append("BOUNDARY_OR_FORMULA_DEFECT")
        instructions.append(
            "Verify mathematical formulas, division/logarithm signs, and positive capacity/size clamping "
            "(for example ensure positive size computation and guard edge-case parameters strictly)."
        )

    # 8. Fallback diagnosis
    if not root_codes:
        if "syntaxerror" in out_lower:
            root_codes.append("SYNTAX_ERROR")
            instructions.append("Fix Python syntax errors so the module compiles and imports cleanly.")
        elif "assertionerror" in out_lower or _FAILED_COMPARISON_RE.search(clean_output):
            # v3.6.6: a value assertion with no type evidence is a logic defect.
            root_codes.append("BEHAVIORAL_DEFECT")
            instructions.append(
                "The failing assertion shows a wrong value, not a wrong type. Trace the failing test's "
                "method calls through the implementation in order and fix the logic that produces the "
                "actual value so it matches the expected value."
            )
        else:
            root_codes.append("UNKNOWN_FAILURE")
            instructions.append(
                "The failure did not match a known pattern. Read the failure output and reconcile each "
                "method against the specification contract."
            )

    # Redact abstract summary safely (for hidden failures, avoid copying raw hidden assertion expressions)
    if failure_stage == "hidden_test":
        summary = (
            f"Hidden invariant suite failed with root causes={root_codes}. "
            "Contract-aligned implementation repair and full public+hidden revalidation required."
        )
    else:
        excerpt_lines = [ln.strip() for ln in clean_output.splitlines() if ln.strip()][-6:]
        summary = " | ".join(excerpt_lines)[:400] or f"Failure at {failure_stage}: {root_codes}"

    return category, root_codes, instructions, summary


class AutonomousFailureRecoveryEngine:
    """
    Coordinates root-cause diagnosis, targeted Developer repair prompts, and complete
    public + hidden revalidation while keeping initial failure records immutable.
    """

    def build_recovery_directive(
        self,
        *,
        task_id: str,
        attempt: int,
        directive: str,
        contract: SpecificationContract,
        code_text: str,
        failure_output: str,
        failure_stage: str = "public_test",
        verifier_result: Optional[IndependentVerificationResult] = None,
        redact_hidden_source: bool = True,
    ) -> RecoveryDirective:
        category, root_codes, instructions, summary = diagnose_failure(
            failure_output,
            failure_stage=failure_stage,
            verifier_result=verifier_result,
            contract=contract,
            code_text=code_text,
        )
        clean_directive, _ = sanitize_phi_text(directive)
        clean_code, _ = sanitize_phi_text(code_text)

        contract_lines = [
            f"- Component: `{contract.component_name}` (module `{contract.module_name}`)",
            f"- Constructor: `{contract.constructor_sig or contract.component_name + '()'}`",
            "- Required public methods:",
        ]
        for m in contract.methods:
            contract_lines.append(f"  - `{m.signature}`")
        if contract.explicit_exceptions:
            contract_lines.append(f"- Required exceptions: {', '.join(contract.explicit_exceptions)}")
        if contract.boundary_rules:
            contract_lines.append(f"- Boundary rules: {', '.join(contract.boundary_rules[:5])}")

        diag_block = "\n".join(f"- [{c}]" for c in root_codes)
        steps_block = "\n".join(f"- {step}" for step in instructions)

        # Never leak raw hidden test source code into Developer repair prompts
        if failure_stage == "hidden_test" and redact_hidden_source:
            evidence_block = (
                "HIDDEN INVARIANT FAILURE DETECTED (raw hidden test source withheld by isolation gate).\n"
                f"Diagnosed root causes:\n{diag_block}"
            )
        else:
            clean_err, _ = sanitize_phi_text(failure_output or "")
            evidence_block = f"FAILURE OUTPUT EXCERPT:\n{clean_err[-2000:]}"

        prompt = (
            f"You are fixing `{contract.component_name}` during Autonomous Failure Recovery (Attempt {attempt}).\n"
            "Do NOT introduce stubs, hacks, or partial implementations. Satisfy ALL specification contracts cleanly.\n\n"
            f"ENGINEERING SPECIFICATION:\n{clean_directive}\n\n"
            f"SPECIFICATION CONTRACT:\n" + "\n".join(contract_lines) + "\n\n"
            f"FAILURE DIAGNOSIS ({failure_stage}):\n{diag_block}\n\n"
            f"REQUIRED REMEDIATION ACTIONS:\n{steps_block}\n\n"
            f"{evidence_block}\n\n"
            f"CURRENT IMPLEMENTATION TO REPAIR:\n```python\n{clean_code}\n```\n\n"
            f"Output ONLY the complete corrected Python module for `{contract.module_name}.py` "
            "wrapped in a single ```python ... ``` fence."
        )

        return RecoveryDirective(
            task_id=task_id,
            attempt=attempt,
            failure_stage=failure_stage,
            failure_category=category,
            root_cause_codes=root_codes,
            summary=summary,
            targeted_instructions=instructions,
            developer_repair_prompt=prompt,
            requires_complete_revalidation=True,
        )

    async def revalidate_with_recovery(
        self,
        *,
        task_id: str,
        directive: str,
        contract: SpecificationContract,
        initial_code: str,
        public_test_code: str,
        initial_public_passed: bool,
        initial_public_output: str = "",
        initial_hidden_passed: Optional[bool] = None,
        initial_hidden_output: str = "",
        verifier_result: Optional[IndependentVerificationResult] = None,
        repair_generator: Callable[[RecoveryDirective, str], Awaitable[str]],
        public_runner: Callable[[str, str], Awaitable[Tuple[bool, str]]],
        hidden_runner: Optional[Callable[[str], Awaitable[Tuple[bool, str]]]] = None,
        verifier_runner: Optional[
            Callable[[str, bool, str], Awaitable[IndependentVerificationResult]]
        ] = None,
        max_recovery_attempts: int = 2,
    ) -> RevalidationRecord:
        """
        Executes autonomous recovery when public, verifier, or hidden checks failed,
        revalidates the COMPLETE public suite + verifier + COMPLETE hidden suite, and
        never erases the initial failure accountability (`initial_hidden_passed` / `initial_public_passed`).
        """
        preserved_initial_public = bool(initial_public_passed)
        preserved_initial_hidden = initial_hidden_passed

        verifier_ok_initially = True if verifier_result is None else bool(verifier_result.verified)
        nothing_failed = bool(
            preserved_initial_public
            and verifier_ok_initially
            and (preserved_initial_hidden is not False)
        )
        if nothing_failed:
            return RevalidationRecord(
                task_id=task_id,
                initial_public_passed=preserved_initial_public,
                initial_hidden_passed=preserved_initial_hidden,
                recovery_attempted=False,
                recovery_attempts=0,
                revalidated_public_passed=preserved_initial_public,
                revalidated_hidden_passed=preserved_initial_hidden,
                revalidated_verifier_passed=verifier_ok_initially,
                complete_suite_revalidated=True,
                initial_failure_preserved=True,
                recovery_succeeded=True,
                directives=[],
                final_code=initial_code,
                revalidation_summary="Initial checks passed; no recovery required.",
            )

        current_code = initial_code
        current_pub_ok = preserved_initial_public
        current_pub_out = initial_public_output
        current_hid_ok = preserved_initial_hidden
        current_hid_out = initial_hidden_output
        current_verifier = verifier_result
        current_ver_ok = verifier_ok_initially

        directives: List[Dict[str, Any]] = []
        attempts_used = 0
        complete_revalidated = False

        for attempt in range(1, max(1, int(max_recovery_attempts)) + 1):
            attempts_used = attempt
            if not current_pub_ok:
                stage = "public_test"
                fail_text = current_pub_out
            elif not current_ver_ok and current_verifier is not None:
                stage = "independent_verifier"
                fail_text = "; ".join(current_verifier.blocking_reasons) or current_pub_out
            else:
                stage = "hidden_test"
                fail_text = current_hid_out

            rec_dir = self.build_recovery_directive(
                task_id=task_id,
                attempt=attempt,
                directive=directive,
                contract=contract,
                code_text=current_code,
                failure_output=fail_text,
                failure_stage=stage,
                verifier_result=current_verifier,
                redact_hidden_source=True,
            )
            directives.append(rec_dir.to_dict())

            repaired_code = await repair_generator(rec_dir, current_code)
            if (repaired_code or "").strip():
                current_code = repaired_code

            # Complete public suite revalidation
            current_pub_ok, current_pub_out = await public_runner(current_code, public_test_code)

            # Complete independent verifier revalidation if provided
            if verifier_runner is not None:
                current_verifier = await verifier_runner(current_code, current_pub_ok, current_pub_out)
                current_ver_ok = bool(current_verifier.verified)
            else:
                current_ver_ok = bool(current_pub_ok)

            # Complete hidden suite revalidation whenever hidden_runner is attached
            if hidden_runner is not None:
                current_hid_ok, current_hid_out = await hidden_runner(current_code)
                complete_revalidated = True
            else:
                complete_revalidated = True

            if current_pub_ok and current_ver_ok and (hidden_runner is None or current_hid_ok):
                break

        succeeded = bool(
            current_pub_ok
            and current_ver_ok
            and (hidden_runner is None or current_hid_ok is True)
            and complete_revalidated
        )
        summary = (
            f"Recovery {'succeeded' if succeeded else 'failed'} after {attempts_used} attempt(s): "
            f"initial_public={preserved_initial_public}, initial_hidden={preserved_initial_hidden}, "
            f"revalidated_public={current_pub_ok}, revalidated_verifier={current_ver_ok}, "
            f"revalidated_hidden={current_hid_ok}."
        )
        return RevalidationRecord(
            task_id=task_id,
            initial_public_passed=preserved_initial_public,
            initial_hidden_passed=preserved_initial_hidden,
            recovery_attempted=True,
            recovery_attempts=attempts_used,
            revalidated_public_passed=bool(current_pub_ok),
            revalidated_hidden_passed=current_hid_ok,
            revalidated_verifier_passed=current_ver_ok,
            complete_suite_revalidated=complete_revalidated,
            initial_failure_preserved=True,
            recovery_succeeded=succeeded,
            directives=directives,
            final_code=current_code,
            revalidation_summary=summary,
        )
