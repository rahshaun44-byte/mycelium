# QuantumFlex v3.6.1 — 30-Task Forensic Autopsy & Autonomous Intelligence Optimization Plan

## 1. Empirical Root-Cause Autopsy (`v3_4_three_run_certification_telemetry.json`)

Deterministic replay and static inspection via [`agent_failure_analyzer.py`](../mcp_layer/providers/agent_failure_analyzer.py) across all 30 historical task executions (3 independent runs × 10 unfamiliar tasks `T01`–`T10`, reading `.worktrees/qf-agent-r*` read-only and replaying immutable hidden tests) establishes the exact bottleneck distribution:

| Metric | Observed Value | Diagnostic Significance |
| :--- | :--- | :--- |
| **Task-level hidden pass rate** | `2 / 30` (**6.67%**) | Runs 1 & 3 `PrefixTrie` passed `3/3` hidden invariants each. |
| **Individual hidden invariant pass rate** | `12 / 108` (**11.11%**) | `r3-t01` passed `4/5`, `r2-t01` passed `2/5`, `r1-t03` & `r3-t03` passed `3/3`. |
| **Gate B Oracle pre-validation aborts** | `24 / 30` (**80.0%**) | 80% of runs never executed Developer tests against generated code. |
| **Commits passing public tests & Amara** | `6 / 30` (**20.0%**) | Whenever Gate B passed, Developer + Rework converged cleanly (`100.0%` public recovery). |
| **False acceptance rate among commits** | `4 / 6` (**66.67%**) | Public tests & Amara approved buggy implementations in 4 of 6 committed tasks. |
| **Rework recovery rate (when entered)** | `5 / 5` (**100.0%**) | Every task entering rework passed its public suite after 2–3 iterations. |

### Exact Failure Categories (`30` total runs)
- **`TEST_GENERATION_ORACLE_ABORT` — 24 / 30 (80.0%):**
  `TokenBucketRateLimiter` (3/3), `RingBuffer` (3/3), `MerkleTree` (3/3), `DAGResolver` (3/3), `StateMachine` (3/3), `PriorityWorkloadQueue` (3/3), `IntervalSet` (2/3), `BloomFilter` (2/3), `LRUCache` (1/3), `PrefixTrie` (1/3). QA test synthesis (`qwen2.5-coder:7b`) failed AST Guard or `ReferenceOracle` across all 3 remediation tries before implementation testing began (~350–715s per task).
- **`VERIFICATION_FALSE_ACCEPTANCE` — 4 / 30 (13.33% of runs; 66.67% of commits):**
  - `r2-bench-t01-lru-cache` (`2/5` hidden invariants): All 4 generated tests only instantiated `LRUCache(-1)` and `LRUCache(0)`—positive capacity eviction was never tested, masking `self._insert(node)` arity mismatch and missing `from typing import Any`.
  - `r3-bench-t01-lru-cache` (`4/5` hidden invariants): Only `1` generated test ran; missed eviction/update edge case.
  - `r1-bench-t06-interval-set` (`0/3` hidden invariants): `1` generated test omitted `get_intervals()` and `contains()`; implementation returned `list[list]` instead of `list[tuple[float, float]]`.
  - `r1-bench-t08-bloom-filter` (`0/3` hidden invariants): `1` generated test used `expected_elements=10`, missing that `int(-1 / (expected_elements * math.log(1 - fpr)))` evaluates to `0` (`ZeroDivisionError`) at `expected_elements >= 50` and repeats `hash(item)` 10x without independent salting.
- **`VERIFIED_PASS` — 2 / 30 (6.67%):** `r1-bench-t03-prefix-trie` (`3/3`) and `r3-bench-t03-prefix-trie` (`3/3`).

---

## 2. Model Diversity & Hardware Constraint Findings

- **Model Weight Homogeneity ([`model_diversity_analyzer.py`](../mcp_layer/providers/model_diversity_analyzer.py)):**
  On `qfx-yoga`, `amara:latest`, `amara:workstation`, and `quantumflex-partner:latest` all report `parent_model: "qwen2.5-coder:7b"` (`4.68 GB`, `family="qwen2"`, `parameter_size="7.6B"`, digest `e669cc3c48b11217`), while `athena:latest` derives from `qwen2.5-coder:1.5b`. Verification against `qwen2.5-coder:7b` currently has **zero base-weight diversity** (`severity="CRITICAL"`).
- **Hardware Feasibility ([`local_model_selector.py`](../mcp_layer/providers/local_model_selector.py)):**
  `qfx-yoga` has `14.28 GiB` total RAM (~`8.24 GiB` available, safe single-model peak RSS budget `~6.74 GiB`). Sequential role execution (`OLLAMA_MAX_LOADED_MODELS=1`) is mandatory; `14B–30B` Q4_K_M models exceed safe single-model RAM bounds without swap/headroom pressure (`RAM_RISK_OVERSIZED`), whereas distinct verifier families like `gemma3:4b` (~`4.5 GiB` peak RSS) and `llama3.1:8b` (~`6.5 GiB` peak RSS) fit within sequential budgets.

---

## 3. Five v3.6.1 Deliverables & Controlled Experiment Path

1. [`scripts/benchmark_v3_6_sovereign_evaluation.py`](../scripts/benchmark_v3_6_sovereign_evaluation.py) — Evaluates Experiments A–D (`exp_a_qwen7b_baseline`, `exp_b_improved_coder`, `exp_c_diverse_verifier`, `exp_d_heterogeneous_swarm`) with per-run floors, per-invariant hidden survival, rework recovery, false acceptance rate, and 4-gate certification enforcement.
2. [`mcp_layer/providers/model_diversity_analyzer.py`](../mcp_layer/providers/model_diversity_analyzer.py) — Verifies GGUF digest, `parent_model`, family, and parameter independence across roles.
3. [`mcp_layer/providers/agent_failure_analyzer.py`](../mcp_layer/providers/agent_failure_analyzer.py) — Produces deterministic 30-task forensic categorization and static/test-coverage defect diagnostics.
4. [`mcp_layer/providers/local_model_selector.py`](../mcp_layer/providers/local_model_selector.py) — Enforces host RAM/disk/KV budgets before recommending or pulling candidate models.
5. [`tests/test_v3_6_release_certification.py`](../tests/test_v3_6_release_certification.py) — Enforces all 4 release gates, including zero concealed failing runs and optional weight-diversity gate.

### Key Actionable Optimization Targets Before Running the 30-Task Controlled Campaign
1. **Eliminate QA Trivial-Test Collapse at Gate B (`24/30` aborts + `4/6` shallow suites):** Enforce minimum public API method coverage and multi-case boundary requirements on generated QA tests (so `oracle_repair` cannot prune positive-case assertions down to `LRUCache(-1)` or 1 test) and diagnose why `ReferenceOracle` repairs fail to converge on algorithmic specs.
2. **Enforce Heterogeneous Verifier Architecture (`Model A/B != Model C`):** Replace `amara:latest` (`qwen2.5-coder:7b` fork) in verification/auditing with a genuinely distinct local model family (`gemma3` / `llama`) plus ASTGuard & deterministic checks.
3. **Evaluate Candidate Coders Empirically Under `qfx-yoga` RAM Constraints:** Benchmark candidate coders only via [`benchmark_v3_6_sovereign_evaluation.py`](../scripts/benchmark_v3_6_sovereign_evaluation.py) (`Experiments A–D`, 10 tasks × 3 runs each) against immutable hidden tests without tuning to hidden assertions.
