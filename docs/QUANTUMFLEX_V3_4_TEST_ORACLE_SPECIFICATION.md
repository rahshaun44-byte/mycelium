# docs/QUANTUMFLEX_V3_4_TEST_ORACLE_SPECIFICATION.md
"""
QuantumFlex Milestone v3.4 Architectural Specification: Test Oracle Pre-Validation & AST Guarding
===================================================================================================
Authoritative specification for resolving Test Oracle Contamination and Multi-Step Oscillation.
"""

# QuantumFlex Milestone v3.4 Specification
**Milestone:** QuantumFlex v3.4 (Test Oracle Pre-Validation & AST Invariant Guarding)  
**Status:** DRAFTED / ARCHITECTURAL BASELINE  
**Frozen Baseline:** Milestone v3.1 (`quantumflex-v3.1-certified` @ `8fe1926`)  
**Preceding Milestone:** Milestone v3.3 (`quantumflex-v3.3-evaluated-not-certified` @ `8fe1926`)  

---

## 1. The Core Engineering Challenge

Milestone v3.3 established that:
1. QuantumFlex can maintain 100% diagnostic attribution precision across test vs. implementation defects.
2. QuantumFlex can achieve 100% hidden-invariant passes on genuinely converged code (`PriorityWorkloadQueue` and `TokenBucketRateLimiter`).
3. However, final verified success stabilized at **10.00% across 30 tasks** due to two specific failure modes:
   - **Test Oracle Contamination:** The QA agent redeclares target classes inside test files, asserting internal mocks rather than testing the real implementation.
   - **Multi-Step Oscillation:** Flawed test assertions force developer agents into impossible rewrites, exhausting the rework budget.

---

## 2. The Two Targeted Architectural Solutions

### Priority 1: AST Test Guarding (`ASTGuard`)
Before writing or running any test file:
1. Parse the AST of the generated test code (`ast.parse(test_code)`).
2. Inspect all `ClassDef` and `FunctionDef` nodes.
3. If the test file declares `class <TargetComponent>` (e.g., `class LRUCache` or `class TokenBucketRateLimiter`):
   - Reject immediately with status `TEST_ORACLE_CONTAMINATION`.
   - Prevent execution against the worktree.
   - Force regeneration with explicit instruction: `"DO NOT redeclare <TargetComponent>; import it from the source module."`
4. Inspect that at least one `def test_*` function exists. If count == 0, reject immediately before running pytest.

### Priority 2: Reference Oracle Pre-Validation (`ReferenceOracle`)
Before allowing agent-generated tests to judge the agent's worktree:
1. Execute the generated test suite in a clean, temporary sandbox against the **known-good reference implementation** in `benchmarks/reference_implementations/`.
2. If the generated tests fail against the reference implementation:
   - The test suite is definitively defective (it asserts invalid expectations, wrong signatures, or impossible contracts).
   - Route the failure directly back to the QA generator with reference failure context.
   - Do **not** allow the defective tests to prompt or touch the developer agent's code in `src/`.
3. If the generated tests pass against the reference implementation:
   - The test suite is certified as an authoritative, valid black-box specification.
   - Execute the certified tests against the developer agent's worktree.

---

## 3. Success Criteria & Target Certification Gates

| Benchmark Metric | Milestone v3.3 Baseline | Milestone v3.4 Target |
| :--- | :--- | :--- |
| **Total Task Denominator** | 30 Executions (3 Runs) | 30 Executions (3 Runs) |
| **First-Attempt Pass Rate** | 3.33% (± 4.71%) | $\ge 50.0\%$ |
| **Final Verified Task Success** | 10.00% (± 0.00%) | $\ge 80.0\%$ |
| **Hidden Invariant Survival (Committed)**| 66.7% (2/3) | $\ge 95.0\%$ |
| **Test Oracle Contamination Events** | 21 / 30 tasks | **0 Events (100% AST Blocked)** |
| **Workspace Contamination** | 0 Files | **0 Files** |
