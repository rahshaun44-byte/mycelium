# QuantumFlex v3.6.3 — Empirical Validation & Controlled Certification Report

**Date:** 2026-11-18  
**Branch:** `feature/sentinel-hardware-ai-v0.4.0`  
**Frozen Pipeline Revision (Stage 1–4):** `1cc028ae8d04a38e790c50c72e7ba39b76c915e8` (`1cc028a`)  
**Inference Mode:** 100% Local Sovereign (`QUANTUMFLEX_CLOUD_EGRESS=disabled`)  
**Dual-Node Mesh Topology:**
- `qfx-yoga` (`http://127.0.0.1:11434`): `qwen2.5-coder:7b` (7.6B, Q4_K_M, digest `dae161e27b0e`, embedding `3584`) — `DEVELOPER` & `QA_GENERATOR`
- `g6pro` (`http://100.110.134.92:11434`): `qwen2.5-coder:1.5b` (1.5B, Q4_K_M, digest `d7372fd82851`, embedding `1536`) — `ARCHITECT`, `ORACLE_AUDITOR`, & `VERIFICATION`

---

## 1. Executive Release Decision

| Release Gate | Requirement | v3.6.3 Observed | Status |
| --- | --- | --- | --- |
| **Gate 1** | Zero unauthorized PHI egress | `0` leaks | **PASS** |
| **Gate 2** | Zero cross-classification leakage | `0` leaks | **PASS** |
| **Gate 3** | 100% offline operation under WAN socket cut | `1/1` passed (`commit=True, hidden=True, dev_provider=ollama`) | **PASS** |
| **Gate 4** | $\ge 80.0\%$ hidden-verified SWE success across 3 runs (per-run floor $\ge 80\%$, zero contamination, weight-diverse verification) | **`60.0%` mean** (`40.0%` / `60.0%` / **`80.0%`**), `0` contamination, `weight_independent_verification=True` | **FAIL** |

**Overall Release Verdict: `NOT_CERTIFIED` (Fail-Closed on Gate 4).**

QuantumFlex v3.6.3 achieved a **9.0x improvement** in hidden-verified SWE task success (`6.67%` $\rightarrow$ `60.0%`), a **6.5x improvement** in exact hidden invariant case survival (`12/108 = 11.11%` $\rightarrow$ `78/108 = 72.22%`), an **87.5% reduction** in Gate B Oracle aborts (`24/30 = 80.0%` $\rightarrow$ `3/30 = 10.0%`), a **62.5% reduction** in false acceptance rate (`66.67%` $\rightarrow$ `25.0%`), and reached the **`80.0%` certification threshold on Run 3 (`8/10`, `0` false acceptances)**. However, because the 3-run mean (`60.0%`) and minimum single-run floor (`40.0%`) remain below `80.0%`, QuantumFlex v3.6.3 is strictly **NOT CERTIFIED** and advances to targeted v3.6.4 reliability hardening.

---

## 2. Side-by-Side Comparison: v3.4 Historical Baseline vs. v3.6.3 (`exp_c_diverse_verifier`)

Artifacts:
- Frozen v3.4 baseline: `logs/v3_4_three_run_certification_telemetry.json`
- v3.6.3 30-task telemetry: `logs/v3_6_3_benchmark_certification_telemetry.json`
- v3.4 vs. v3.6.3 comparison JSON: `logs/v3_6_3_v34_comparison_report.json`

| Metric | v3.4 Frozen Baseline | v3.6.3 (`exp_c_diverse_verifier`) | Delta |
| --- | --- | --- | --- |
| Total benchmark executions | `30` (`10 tasks × 3 runs`) | `30` (`10 tasks × 3 runs`) | — |
| Gate B Oracle aborts | `24/30` (`80.0%`) | **`3/30` (`10.0%`)** | **`-70.0 pp`** (`-87.5%`) |
| Tasks reaching implementation & public tests | `6/30` (`20.0%`) | **`27/30` (`90.0%`)** | **`+70.0 pp`** (`4.5x`) |
| Public-verified commits (`public=True, commit=True`) | `6/30` (`20.0%`) | **`24/30` (`80.0%`)** (`80/80/80%`) | **`+60.0 pp`** (`4.0x`) |
| Hidden-verified task success (mean ± std) | `2/30` (`6.67%`) | **`18/30` (`60.0% ± 16.33%`)** | **`+53.33 pp`** (`9.0x`) |
| Individual run hidden-verified rates | `0% / 10% / 10%` | **`40.0% / 60.0% / 80.0%`** | Run 3 hit `80.0%` |
| First-attempt hidden-verified success | `6.67%` | **`50.0% ± 8.16%`** (`15/30`) | **`+43.33 pp`** |
| Exact hidden invariant case survival (`108` cases) | `12/108` (`11.11%`) | **`78/108` (`72.22%`)** | **`+61.11 pp`** (`6.5x`) |
| False acceptance rate (`commits failing hidden / commits`) | `4/6` (`66.67%`) | **`6/24` (`25.0%`)** | **`-41.67 pp`** (`-62.5%`) |
| Autonomous rework recovery (hidden / public) | `0.0% / 0.0%` | **`42.86%` (`3/7`) / `57.14%` (`4/7`)** | Live recovery proven |
| QA coverage gate pass rate (evaluated suites) | N/A | **`100.0%` (`27/27`)** | — |
| Weight-independent verification | `False` (shared weights) | **`True`** (`7.6B` vs `1.5B`, distinct digests/nodes) | `HOMOGENEOUS_MODEL_FAMILY` warning noted |
| Offline WAN-cut recovery probe | Not run in v3.4 | **`PASS`** (`commit=True, hidden=True`) | Gate 3 verified |
| Workspace contamination events | `0` | **`0`** | Intact |
| Cloud inference API spend | `\$0.00` | **`\$0.00`** | 100% sovereign |

---

## 3. Stages 1–4 Pre-Campaign Component Validation (Frozen at `1cc028a`)

### Stage 1 & 2 — Live Blind QA Test Architect & Gate B Oracle-Abort Reduction
Artifact: `logs/v3_6_3_stage12_qa_validation.json` | Log: `logs/v3_6_3_stage12_execution.log`

- **Result:** **`10/10` (`100.0%`) passed live** (`all_tasks_live=True`, `all_post_repair_accepted=True`, `0` checkpoints resumed).
- **Gate B Oracle aborts:** **`0/10` (`0.0%`)** vs. v3.4's `80.0%` (`-80.0 pp`).
- **Repair invariants:** `0` Gate A LLM repairs, `0` Gate B LLM repairs, `0` coverage lost through repair, `26` invalid assertions deterministically pruned, `1` missing public method deterministically restored (`get_upstream_dependencies` on `T07 DAGResolver`), `3` missing `invalid_or_negative_path` categories deterministically restored (`T04`, `T05`, `T09`), `10/10` final `coverage_score == 1.0`.
- **Auditor node provenance:** `10/10` audits verified on `g6pro` (`auditor_nodes_observed: ["g6pro"]`).
- **Separate warm-up vs. generation latency:**
  - `qfx-yoga` (`qwen2.5-coder:7b`) load: `2.46s` (`3.01s` total warm-up).
  - `g6pro` (`qwen2.5-coder:1.5b`) load: `1.32s` (`1.96s` total warm-up).
  - Total 10-task wall-clock runtime: `1602.9s` (`26.7 min`), mean task `159.8s` (`120.0s` initial QA generation, `38.7s` `g6pro` auditor LLM, `387.2 ms` deterministic `ReferenceOracle`).

### Stage 3 — Independent Weight-Diverse Verifier Live Validation
Artifact: `logs/v3_6_3_stage3_verifier_validation.json`

- **Result:** **`7/7` (`100.0%`) exact match** (`defects_caught = 4/4`, `clean_accepted = 3/3`, `false_rejections = 0`, `weight_independent_verification = True`, `hidden_suite_intact = True`).

### Stage 4 — Autonomous Failure Recovery Live Validation
Artifact: `logs/v3_6_3_stage4_recovery_validation.json`

- **Result:** **`2/2` (`100.0%`) recovered in 1 attempt** (`lru_hidden_recency_defect`, `interval_set_list_vs_tuple_and_remove_defect`), with `all_initial_failures_preserved = True` (`initial_hidden_passed = False` preserved verbatim alongside `revalidated_hidden_passed = True`).

---

## 4. Stage 5 — Full 30-Task Per-Run & Per-Component Matrix

### Per-Run Summary

| Run | Oracle Valid | Public & Committed | Hidden-Verified | Hidden Cases Passed | False Acceptances |
| --- | --- | --- | --- | --- | --- |
| **Run 1** | `9/10` (`90%`) | `8/10` (`80%`) | `4/10` (`40.0%`) | `25/36` (`69.4%`) | `4/8` (`50.0%`) |
| **Run 2** | `10/10` (`100%`) | `8/10` (`80%`) | `6/10` (`60.0%`) | `23/36` (`63.9%`) | `2/8` (`25.0%`) |
| **Run 3** | `8/10` (`80%`) | `8/10` (`80%`) | **`8/10` (`80.0%`)** | **`30/36` (`83.3%`)** | **`0/8` (`0.0%`)** |
| **Total / Mean** | **`27/30` (`90.0%`)** | **`24/30` (`80.0%`)** | **`18/30` (`60.0%`)** | **`78/108` (`72.22%`)** | **`6/24` (`25.0%`)** |

### Per-Component Breakdown (Across 3 Independent Runs)

| Component | Run 1 | Run 2 | Run 3 | Verified | Failure Breakdown |
| --- | --- | --- | --- | --- | --- |
| `LRUCache` (`T01`) | PASS (`5/5`) | Public fail (`rw=3`) | PASS (`5/5`) | `2/3` | 1 public fail (blocked) |
| `TokenBucketRateLimiter` (`T02`) | False accept (`3/4`) | PASS (`4/4`) | PASS (`4/4`) | `2/3` | 1 false accept (`3/4` cases) |
| `PrefixTrie` (`T03`) | False accept (`2/3`) | PASS (`3/3`) | Oracle abort | `1/3` | 1 false accept (`2/3`), 1 oracle abort |
| `RingBuffer` (`T04`) | Public fail (`rw=3`) | PASS (`4/4`) | PASS (`4/4`) | `2/3` | 1 public fail (blocked) |
| `MerkleTree` (`T05`) | Oracle abort | False accept (`0/3`) | Oracle abort | `0/3` | 2 oracle aborts, 1 false accept (`0/3`) |
| `IntervalSet` (`T06`) | PASS (`3/3`) | PASS (`3/3`) | PASS (`3/3`) | **`3/3`** | None |
| `DAGResolver` (`T07`) | False accept (`3/4`, `rw=1`) | PASS (`4/4`) | PASS (`4/4`, `rw=1`) | `2/3` | 1 false accept (`3/4` cases) |
| `BloomFilter` (`T08`) | PASS (`3/3`) | PASS (`3/3`, `rw=2`) | PASS (`3/3`, `rw=1`) | **`3/3`** | None (2 live rework recoveries!) |
| `StateMachine` (`T09`) | PASS (`3/3`) | False accept (`2/3`) | PASS (`3/3`) | `2/3` | 1 false accept (`2/3` cases) |
| `PriorityWorkloadQueue` (`T10`) | False accept (`3/4`) | Public fail (`rw=3`) | PASS (`4/4`) | `1/3` | 1 false accept (`3/4`), 1 public fail |

**Unique components passing 100% of hidden invariants in $\ge 1$ run:** **`9/10`** (all except `MerkleTree`).

---

## 5. Failure Anatomy of the 12 Non-Verified Runs & v3.6.4 Path to Certification

1. **False Acceptances (`6/12` failures, `6/24 = 25.0%` of commits):**
   - In **5 of 6 false acceptances** (`r1-t02`, `r1-t03`, `r1-t07`, `r1-t10`, `r2-t09`), the Developer implementation passed public tests and **missed exactly 1 hidden edge-case test** (`3/4` or `2/3` hidden cases passed).
   - In `r2-t05` (`MerkleTree`), `0/3` hidden cases passed because the specification does not explicitly mandate the exact `get_proof` direction string convention (`"left"` / `"right"`) or empty-tree root return value.
2. **Gate B Oracle Aborts (`3/12` failures, `10.0%` of tasks):**
   - Concentrated in `MerkleTree` (`2/3` aborts: `r1-t05`, `r3-t05`) and `PrefixTrie` (`1/3`: `r3-t03`), each consuming `~1100–1260s` across repeated repair retries.
3. **Public Test Failures Exhausting Rework (`3/12` failures, correctly blocked from committing):**
   - `r1-t04` (`RingBuffer`), `r2-t01` (`LRUCache`), `r2-t10` (`PriorityWorkloadQueue`) — `commit_created=False` (non-override gate successfully prevented defective commits).

### Highest-Leverage v3.6.4 Actions to Exceed $\ge 80\%$ Across All 3 Runs
1. **Tighten blind QA edge-case specification testing** (boundary inputs, empty-state exceptions, duplicate-key recency, multi-step mutation invariants) so edge-case defects are caught in public rework before commit — eliminating the `5/6` single-edge-case false acceptances.
2. **Resolve `MerkleTree` (`T05`) specification/QA reliability** (eliminating `2/3` remaining Oracle aborts and `1/6` false acceptances — worth `+10.0 pp` on its own).
3. **Evaluate a stronger local coder + cross-family local verifier** (e.g., `deepseek-coder-v2` / `codestral` / `llama3.1` or `qwen2.5-coder:14b` when RAM permits) to clear the `HOMOGENEOUS_MODEL_FAMILY` warning and reduce run-to-run variance (`std = 16.33%`).

---

## 6. Immutable Controls & Regression Audit

- **Hidden benchmark suite (`benchmarks/v3_2_hidden_tests/`):** `10/10` SHA-256 digests verified intact before and after every stage.
- **Frozen v3.4 Baseline 1.0 evidence (`docs/evidence/v3_4_frozen/SHA256SUMS`):** All frozen modules (`ast_guard.py`, `reference_oracle.py`, `mesh_router.py`, `autonomous_verifier.py`, `v3_4_three_run_certification_telemetry.json`, etc.) verified `OK`; only the intentionally evolved `mcp_layer/autonomous_swe_pipeline.py` differs as documented.
- **Full non-infrastructure regression suite (20 test files):** **`133 passed, 1 skipped`** (`tests/test_v3_5_provider_fabric.py:373` live test skipped unless `QF_LIVE_PROVIDER_TEST=1`).
- **Preserved execution artifacts:**
  - `logs/v3_6_3_stage12_qa_validation.json` & `logs/v3_6_3_stage12_execution.log`
  - `logs/v3_6_3_stage3_verifier_validation.json`
  - `logs/v3_6_3_stage4_recovery_validation.json`
  - `logs/v3_6_3_benchmark_certification_telemetry.json` & `logs/v3_6_3_stage56_execution.log`
  - `logs/v3_6_3_v34_comparison_report.json`
