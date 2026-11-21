# QUANTUMFLEX v3.3 SPECIFICATION: DIAGNOSTIC INTELLIGENCE & TEST RELIABILITY

**Milestone:** QuantumFlex v3.3 (Reliability-Focused Autonomous Software Engineering)  
**Status:** AUTHORIZED / IN IMPLEMENTATION  
**Previous Baseline:** Milestone v3.1 (`quantumflex-v3.1-certified` @ `8fe1926`)  
**Preceding Evaluation:** Milestone v3.2 (`quantumflex-v3.2-evaluated-not-certified` @ `8fe1926`)  
**Target Capability:** Autonomous Error Attribution, Specification Grounding, Subprocess Timeout Preservation, Reference Implementation Validation, and Model Escalation.

---

## 1. Architectural Philosophy & The Core Question

Milestone v3.2 established that while QuantumFlex can orchestrate complex multi-agent engineering workflows (isolated worktrees, subprocess test execution, git commits, and SHA-256 hidden test gating), it struggled to convert generated implementations into independently verified deliverables.

QuantumFlex v3.3 directly addresses this gap by resolving one central question:

> **Can QuantumFlex recognize why an implementation is wrong, distinguish that from why its tests are wrong, independently establish correctness against a reference baseline, and recover without human intervention?**

### The Anti-Complexity Invariant
- Milestone v3.1 remains **frozen** as the bedrock foundation.
- The v3.2 benchmark harness and hidden test infrastructure remain **authoritative**.
- **No new swarm agents are added.** The architecture maintains the established roles:
  - **Amara (7B):** Project Orchestrator & Autonomous Quality Verifier.
  - **Athena (1.5B):** Architectural Planner & Cognitive Working Memory.
  - **Qwen Coder (1.5B / 7B):** Software Engineering & QA Generation.

---

## 2. The Five Targeted Reliability Pillars

### Pillar 1: Test vs. Implementation Error Attribution (P0)
- **Problem:** The v3.2 pipeline misclassified test syntax/runtime errors (`NameError`, `ImportError`, white-box assertion failures) as implementation defects, repeatedly prompting the code generator while leaving the broken test suite intact.
- **v3.3 Solution:** A deterministic traceback analyzer:
  1. Parses the pytest failure output and inspects traceback frames.
  2. If the terminal failing frame originates in `tests/test_*.py` (e.g. `NameError: name 'time' is not defined`, collection failure, fixture lookup, or `AssertionError` asserting undeclared private attributes), the error is attributed to **TEST DEFECT**.
  3. If the terminal failing frame originates inside `src/*.py`, or if standard public assertions on return values fail, the error is attributed to **IMPLEMENTATION DEFECT**.
  4. The bounded repair loop routes feedback specifically to the responsible generator (QA test repair vs. Software dev repair).

### Pillar 2: Subprocess Timeout Diagnostic Preservation (P0)
- **Problem:** When an agent generated an infinite loop or deadlock (e.g. T06 `IntervalSet`), `run_isolated_tests()` timed out and returned an empty traceback string, leaving the repair agent blind.
- **v3.3 Solution:** On `subprocess.TimeoutExpired`, the harness extracts whatever stdout/stderr was emitted prior to the hang, injects the execution limit duration, identifies the currently running test function, and constructs an explicit diagnostic message:
  ```text
  TIMEOUT ERROR: Subprocess execution exceeded timeout of 20.0s.
  Potential infinite loop, unbounded recursion, or deadlock detected during test execution.
  ```

### Pillar 3: Black-Box Test Generation & Contract Guarding (P0)
- **Problem:** In v3.2, test generation frequently asserted internal variables (e.g., `assert rb.items == []` in a fixed-size ring buffer) rather than evaluating public behavior.
- **v3.3 Solution:** The QA system prompt enforces strict black-box invariants:
  - Test *only* via public methods documented in the task directive (`is_empty()`, `size()`, `peek()`, etc.).
  - Prohibit inspecting private `_` attributes or undocumented internal structures.
  - Require explicit imports for all standard library dependencies (`time`, `math`, `sys`, `typing`).

### Pillar 4: Specification Grounding (P1)
- **Problem:** In T02 (`TokenBucketRateLimiter`), the model invented unprompted defensive checks (`if capacity < fill_rate: raise ValueError(...)`), causing hidden test invariant failures.
- **v3.3 Solution:** Implementation prompt constraints explicitly forbid unprompted parameter validations:
  - Implement *only* invariants explicitly stated in the directive.
  - Do not add arbitrary domain constraints unless explicitly instructed.

### Pillar 5: Dynamic Model Capability Escalation (P1)
- **Problem:** In v3.2, attempts 0, 1, 2, and 3 all queried `qwen2.5-coder:1.5b`. When the 1.5B model became stuck in a hallucination or incorrect pattern, it repeated the same error across all 3 rework attempts.
- **v3.3 Solution:** Tiered Model Escalation:
  - **Attempt 0 (Initial Generation):** Fast tier (`qwen2.5-coder:1.5b` on local or remote node).
  - **Attempt 1 (First Repair):** Fast tier (`qwen2.5-coder:1.5b`) with targeted traceback.
  - **Attempts 2–3 (Escalated Repair):** Escalate to High-Capacity tier (`qwen2.5-coder:7b` / `amara:latest`) with full failure context and memory grounding.

---

## 3. The Three Independent Verification Gates

Prior to any 10-task certification run, v3.3 introduces three mandatory validation mechanisms:

1. **Independent Test Validation (Reference Implementation Oracle):**
   - Before generated tests are used to evaluate an agent's code, they are executed against an authoritative hidden reference implementation.
   - If the generated tests fail against the known-good reference, the test suite is rejected as defective before judging the agent.
2. **Mutation Testing (Hidden Test Defect Detection):**
   - Deliberate defects (e.g. off-by-one errors, missing boundary checks, reversed logic) are injected into reference implementations.
   - The hidden test suites must detect 100% of these mutations.
3. **Statistical Reproducibility:**
   - Certification requires measuring results across **three (3) independent runs** to report variance, verifying that success is deterministic and repeatable rather than a statistical fluke.

---

## 4. QuantumFlex v3.3 Certification Gates

| Metric | Target | Verification Method |
| :--- | :--- | :--- |
| **First-Attempt Pass Rate** | $\ge 50.0\%$ | Initial generation passes tests without repair |
| **Final Verified Task Success** | $\ge 80.0\%$ | Passes isolated tests within $\le 3$ rework cycles |
| **Hidden Invariant Survival** | $\ge 95.0\%$ | Passed commits pass concealed reference test suites |
| **Test-Defect Attribution** | **100.0%** | Injected test errors correctly routed to QA generator |
| **Workspace Contamination** | **0 Files** | Strict worktree isolation gate enforced |
| **Deliberate Defect Recovery** | **100.0%** | Recovers from injected implementation defects on attempt 1–2 |
| **Evaluation Repetition** | **3 Runs** | Mean and standard deviation recorded in audit telemetry |

---

## 5. Execution Roadmap

1. **Phase 1: Diagnostic & Attribution Engine Upgrade**
   - Enhance `mcp_layer/autonomous_swe_pipeline.py` with multi-frame traceback parsing and attribution logic.
   - Implement tiered model escalation (1.5B $\rightarrow$ 7B).
   - Ensure timeout error preservation in `transaction_manager.py`.
2. **Phase 2: Reference Implementation Oracle & Mutation Test Suite**
   - Provide reference implementations for T01–T10 in `benchmarks/reference_implementations/`.
   - Implement `scripts/verify_hidden_tests_mutation.py` to confirm hidden tests catch seeded bugs.
3. **Phase 3: Triple-Run Benchmark Execution**
   - Execute 3 full iterations of T01–T10 + Defect Trials.
   - Compile variance telemetry and author `QUANTUMFLEX_V3.3_RELIABILITY_SCORECARD.md`.
