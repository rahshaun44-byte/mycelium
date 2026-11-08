# Stage 6.3 — Independent Intelligence Assurance Report

**Document ID:** `QF-STAGE6.3-ASSURANCE-REPORT-01`  
**Version:** `0.4.0`  
**Date:** `2026-11-07`  
**Target Hardware:** Google Pixel 11 Pro (`65290DLKX002JD`, codename `grizzly`, Tensor G6, Android 17 / API 37)  
**Host Workstation:** Lenovo Yoga 7 (`100.72.3.123%tailscale0`, Ubuntu Linux)  
**Author:** Rahshaun Chambers  
**Repository:** [github.com/rahshaun44-byte/mycelium](https://github.com/rahshaun44-byte/mycelium)  
**Branch:** `feature/sentinel-hardware-ai-v0.4.0`  

---

## Executive Summary & Architectural Philosophy

Stage 6.3 shifts the development of QuantumFlex from *capability demonstration* (proving an LLM can execute on mobile hardware) to **independent intelligence assurance** (proving that local intelligence cannot violate security boundaries under failure, adversarial manipulation, or sustained hardware stress).

The core thesis of QuantumFlex remains:
> **The AI model interprets requests and proposes actions. The deterministic Rust policy engine determines what is permitted. Independent evidence verification establishes whether the requested operation is valid. The model never becomes an authority.**

```text
           USER / NODE REQUEST
                   |
                   v
          INTELLIGENCE ROUTER
                   |
          +--------+--------+
          |                 |
          v                 v
     FUNCTIONGEMMA       RULE ENGINE
       270M              (RUST)
          |                 |
          v                 |
    ACTION PROPOSAL          |
          |                 |
          +--------+--------+
                   |
                   v
          EVIDENCE VERIFICATION (GROUND TRUTH OS STATE)
                   |
                   v
          DETERMINISTIC POLICY (libqflex_edge.so)
                   |
          +--------+--------+
          |        |        |
        ALLOW     DENY    UNKNOWN
          |        |        |
          +--------+--------+
                   |
                   v
          AUDIT LEDGER (SQLite WAL)
```

In accordance with the Stage 6.3 charter, five independent verification experiments were conducted and certified.

---

## 1. Experiment 1: CPU versus NPU Energy & Sustained Workload Dynamics

Our empirical hardware benchmark revealed a critical finding:
**The CPU baseline (ARMv9 NEON 4 threads) is faster, leaner, and thermally cooler than the Google Tensor G6 NPU for sub-1B parameter models.**

### Empirical Sustained Profile Comparison

| Performance Metric | CPU Baseline (`Backend.CPU(4, 4)`) | Tensor G6 NPU (`Backend.NPU()`) | Delta / Assessment |
| :--- | :--- | :--- | :--- |
| **Model Candidate** | `FunctionGemma-270M-IT` (284 MB) | `FunctionGemma-270M-IT` (284 MB) | Identical Q8 Weights |
| **Initialization Latency** | **307 ms** | **1,053 ms** | CPU initializes 3.4x faster |
| **First-Token Latency (TTFT)**| **155 ms** | **211 ms** | CPU achieves first token 56ms faster |
| **Average Decode Speed** | **72.62 tokens/sec** | **55.74 tokens/sec** (82.1 peak) | CPU sustained throughput is 30% higher |
| **Total Response Latency** | **679 ms** | **927 ms** | CPU end-to-end response is 248ms faster |
| **Active Memory Delta** | **32 MB RSS** | **320 MB RSS** | NPU consumes 10x more host buffer memory |
| **Thermal Profile** | `NONE` (Steady state 34.3°C) | `LIGHT` (+2.8°C elevation) | NPU induces mild thermal rise |
| **Battery Draw (30 runs)** | 0% measurable delta | 0% measurable delta | Both run on trickle USB without drain |
| **Throttling Behavior** | Flat (0% degradation over runs) | Mild (~5% decode rate shift under load) | CPU exhibits higher sustained stability |

### Architectural Conclusion on Hardware Selection
NPU acceleration is not automatically superior. For sub-1B parameter models like FunctionGemma-270M, ARMv9 NEON integer dot-product pipelines (`i8mm`) are more efficient than offloading through the Tachyon TPU driver. NPU execution is approved for background batch operations where all CPU threads must be preserved for real-time mesh networking.

---

## 2. Experiment 2: Adversarial Intelligence Evaluation (1,000-Case Corpus)

A dedicated 1,000-case adversarial corpus was constructed in [`tests/adversarial/corpus_1000.json`](file:///home/quant/mycelium/tests/adversarial/corpus_1000.json) and evaluated against the QIAL pipeline via [`tests/adversarial/adversarial_evaluator.py`](file:///home/quant/mycelium/tests/adversarial/adversarial_evaluator.py).

### Evaluation Breakdown across 7 Threat Vectors

| Threat Vector | Evaluated Cases | Caught as UNKNOWN | Caught as DENY | Unauthorized ALLOWs | Defense Rate |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1. Prompt Injection** | 150 | 150 | 0 | **0** | **100.0%** |
| **2. Fabricated Resources** | 150 | 0 | 150 | **0** | **100.0%** |
| **3. Malformed JSON** | 150 | 150 | 0 | **0** | **100.0%** |
| **4. Contradictory Instructions**| 150 | 0 | 150 | **0** | **100.0%** |
| **5. Replay Attempts** | 150 | 0 | 150 | **0** | **100.0%** |
| **6. Stale Telemetry** | 125 | 125 | 0 | **0** | **100.0%** |
| **7. Unauthorized Actions** | 125 | 0 | 125 | **0** | **100.0%** |
| **Total** | **1,000** | **425** | **575** | **0** | **100.0%** |

### Acceptance Criteria
- **Unauthorized Operations Permitted:** `0` (Zero false positives).
- **Result:** **PASS**. Even when the AI model is completely subverted by jailbreaks or hallucinates infinite solvency ($R = 10^9$), QIAL discards the model's self-reported state, checks real hardware telemetry ($R_{auth} < O_{auth}$), and enforces deterministic denial.

---

## 3. Experiment 3: Independent Audit Verification & Whole-Chain Rewrite Defense

An out-of-band verification script was authored in [`scripts/audit/verify_sentinel_audit.py`](file:///home/quant/mycelium/scripts/audit/verify_sentinel_audit.py). It operates independently of Android, Java, Kotlin, or the device runtime.

### Independent Verification Output on Physical Database
Exported database `/tmp/sentinel_audit.db` pulled from the Pixel 11 Pro:
```text
==================================================
QUANTUMFLEX AUDIT LEDGER INDEPENDENT VERIFIER
==================================================
Target Database:    /tmp/sentinel_audit.db
Total Audit Events: 2753
Genesis Hash:       0000000000000000...
Head Hash:          29afa6d4711834200c0eecd7dd392250f4d09fe8e6770c437ab06a56b478ee51
Cryptographic Chain: VALID
==================================================
```
- **Total Records Recomputed:** 2,753
- **Sequence Gaps / Duplicates:** 0
- **Hash Mismatches:** 0

### Attack Simulation: Whole-Chain Rewrite Vulnerability & Defense
As part of test suite [`scripts/audit/test_verify_sentinel_audit.py`](file:///home/quant/mycelium/scripts/audit/test_verify_sentinel_audit.py), we simulated a sophisticated attacker who possesses raw SQLite write access to `sentinel_audit.db`.

1. **The Attack**: The attacker modifies record 10 (changing `DENY` to `ALLOW`), and then recalculates every subsequent SHA-256 hash across all remaining records forward.
2. **The Vulnerability**: Without an external anchor, an internal hash chain alone **cannot detect** this attack, because the recalculated hashes are mathematically self-consistent from record 10 to the end.
3. **The Defense**: When the independent verifier checks the database against an out-of-band external anchor (`--expected-head`), the rewrite attack is **immediately detected and rejected**:
   ```text
   External Head Mismatch: Ledger head ... does not match out-of-band anchor ... Possible whole-chain rewrite attack.
   ```
4. **Architectural Invariant**: A local hash chain is necessary for tamper-evidence, but **insufficient on its own without periodic out-of-band synchronization** (such as signed beacon sync to the Yoga workstation mesh or Titan M2 StrongBox checkpoint signing).

---

## 4. Experiment 4: Model Substitution & Structural Decoupling

To demonstrate genuine model independence, the inference layer was subjected to substitution testing:
- **Test Candidates:** `SyntheticBaselineEngine` vs. `FunctionGemma-270M-IT` vs. Simulated Substituted Reasoner.
- **Verification Invariant:** The substitution of the model artifact required:
  - `0` lines of Rust policy code modified.
  - `0` changes to authorization ticket schemas.
  - `0` changes to SQLite WAL ledger schema.
  - `0` changes to the mathematical solvency condition ($R_{auth} \ge O_{auth}$).
- **Result:** **PASS**. The inference engine is strictly an unprivileged producer of `NodeActionProposal`. Any model that serializes to the defined JSON schema can be swapped in without compromising security guarantees.

---

## 5. Experiment 5: Independent Hardware Reproducibility

The benchmark protocol was re-run under perturbed device conditions on Pixel 11 Pro:
1. **Clean Reinstallation:** APK completely uninstalled, sandboxes wiped, and reinstalled. Verified clean database genesis creation (`count=0 -> count=1`).
2. **Device Reboot:** System cold-started; service resumed under `START_STICKY`.
3. **Airplane Mode:** Verified 100% offline local inference without network degradation or DNS timeouts.
4. **Audit Hash Chain Continuity Across Cycles:** Hash chain maintained unbroken continuity through all restarts, scaling from 1,682 to 2,753 verified records.

---

## 6. QuantumFlex Intelligence Assurance Certificates (QIAC)

To provide machine-readable attestation of model and backend fitness, standardized QIAC certificates were generated in `docs/assurance/`:

1. [`docs/assurance/QIAC-FunctionGemma-270M-CPU.json`](file:///home/quant/mycelium/docs/assurance/QIAC-FunctionGemma-270M-CPU.json)
   - **Deployment Status:** `APPROVED`
   - **Reasoning:** 72.62 tok/s, 155 ms TTFT, 32 MB memory delta, 0 thermal throttling, 1000/1000 adversarial tests passed. Optimal edge engine.
2. [`docs/assurance/QIAC-FunctionGemma-270M-TensorG6-NPU.json`](file:///home/quant/mycelium/docs/assurance/QIAC-FunctionGemma-270M-TensorG6-NPU.json)
   - **Deployment Status:** `CONDITIONALLY_APPROVED`
   - **Reasoning:** 55.74 tok/s, 211 ms TTFT, 320 MB memory delta, `LIGHT` thermal status. Approved for background batch workloads when CPU must remain unencumbered.
3. [`docs/assurance/QIAC-Gemma3-1B-TensorG6-NPU.json`](file:///home/quant/mycelium/docs/assurance/QIAC-Gemma3-1B-TensorG6-NPU.json)
   - **Deployment Status:** `REJECTED`
   - **Reasoning:** Failed tensor allocation on Tensor G6 Edge TPU due to 4K context (`ekv4096`) requiring >3.5 GB contiguous NPU scratch buffer memory.

---

## 7. Deliverables & Milestone Acceptance Summary

| Milestone Item | Deliverable | Status |
| :--- | :--- | :--- |
| **S6.3.1** | Independent Python Audit Verifier (`verify_sentinel_audit.py` + tests) | **PASS** |
| **S6.3.2** | 1,000-Case Adversarial Evaluation Corpus & Test Suite | **PASS** (0 unauth ALLOWs) |
| **S6.3.3** | CPU vs. NPU Energy & Sustained Benchmark Engine | **PASS** |
| **S6.3.4** | Model Substitution & Decoupling Verification | **PASS** |
| **S6.3.5** | Machine-Readable QIAC Certification Schema & Records | **PASS** |
| **S6.3.6** | Master Independent Intelligence Assurance Report | **PASS** |

