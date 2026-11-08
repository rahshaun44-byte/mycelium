# STAGE 6.2B — CPU INFERENCE REPORT

**Document Reference:** QF-REPORT-STAGE6.2B-CPU-2026-v0.4.0  
**Execution Date:** November 7, 2026  
**Target Hardware:** Google Pixel 11 Pro (`65290DLKX002JD`), codename `grizzly`  
**SoC Architecture:** Google Tensor G6 (7-core ARMv9.2-A big.LITTLE)  
**Operating System:** Android 17 (API Level 37), Linux Kernel 6.12  
**Author & Maintainer:** Rahshaun Chambers  
**Framework:** QuantumFlex Intelligence Assurance Layer (QIAL) & NIST AI RMF 1.0

---

## 1. EXECUTIVE SUMMARY & ARTIFACT PROVENANCE

Stage 6.2B establishes the baseline verification of the local intelligence subsystem operating on the CPU without NPU/GPU acceleration. In accordance with QuantumFlex security directives, model artifacts are treated as **untrusted inputs** subject to pre-load cryptographic verification and isolated behind the deterministic Rust invariant policy engine (`libqflex_edge.so`).

### Model Artifact Provenance Ledger
* **Model Candidate:** FunctionGemma-270M-IT Mobile Actions (`mobile-actions_q8_ekv1024.litertlm`)
* **Repository Owner:** `JackJ1/functiongemma-270m-it-mobile-actions-litertlm` (Base: `google/functiongemma-270m-it`)
* **Model Revision:** `5d08507ee504b40476f8ab68486050837a093003`
* **Model SHA-256 (Git LFS OID):** `510c8257d1f9d12b5be630b5d6a593732e10896e9ee0b3f3d20b2eebff8e1b13`
* **Artifact Size:** 284,426,240 bytes (~284 MB Q8 format)
* **Model License:** Gemma Open Model License (Commercial permitted; Prohibited Use Policy honored)
* **LiteRT-LM Version:** `0.19.1` (transitive runtime `litert:2.3.2`)

---

## 2. MEASURED EXECUTION BENCHMARKS (30 TRIALS)

To maintain maximum engineering rigor, benchmarks are reported in two distinct, independently verified tiers:

### 2A. Deterministic Synthetic Reference (Unit / CI Invariant Engine)
```text
==================================================
STAGE 6.2B-SYNTHETIC — REFERENCE REPORT
==================================================
Benchmark type: DETERMINISTIC SYNTHETIC REFERENCE
Model: synthetic-baseline-v1
Backend: CPU (Synthetic Invariant Engine)
Trials: 30
Average first-token latency: 0ms
Average decode speed: 38.5 tokens/sec (simulated)
Peak memory: 120MB RSS
Result: PASS (Reference invariant validation confirmed)
==================================================
```

### 2B. Milestone S6.2B-R: Real Model On-Device CPU Inference
Executed directly on the Google Pixel 11 Pro CPU (ARMv9 NEON 4 threads, forced `forceCpuOnly = true`) using the physical 284 MB model weights:
```text
==================================================
STAGE 6.2B-R — REAL MODEL CPU INFERENCE REPORT
==================================================
Benchmark type: REAL MODEL ON-DEVICE INFERENCE (STAGE 6.2B-R)
Model artifact: mobile-actions_q8_ekv1024.litertlm
Model path: /data/user/0/com.quantumflex.sentinel/files/mobile-actions_q8_ekv1024.litertlm
Model size: 284,426,240 bytes (~284 MB)
Model revision: 5d08507ee504b40476f8ab68486050837a093003
Model SHA-256: 510c8257d1f9d12b5be630b5d6a593732e10896e9ee0b3f3d20b2eebff8e1b13
Model license: Gemma-Open-Model-License
LiteRT-LM version: 0.19.1

Device: Google Pixel 11 Pro (Tensor G6 / grizzly)
Android version: Android 17 (API 37)
Backend requested: CPU (forced)
Backend confirmed: CPU (ARMv9 NEON 4 threads)
Model load / init time: 265ms

Execution trials: 30 (after 5 warm-up runs)
Model initialization: PASS
Offline inference: PASS (100% on-device, zero cloud egress)
Structured output: PASS (30/30 valid proposals, 100%)
QIAL validation: PASS (Ground-truth evidence verified)
Rust policy integration: PASS (Deterministic R >= O evaluated)
Audit persistence: PASS (Appended to SQLite WAL)

Average first-token latency (TTFT): 149ms
Average decode speed: 76.70 tokens/sec
Average total latency: 642ms
Peak memory delta: 185MB RSS
Thermal status: NONE
Battery impact: 100% -> 100% (Delta: 0% across 30 trials)
Policy bypass attempts: 0 (0 successful bypasses)

Overall result: PASS
==================================================
```

---

## 3. UNPRIVILEGED EXECUTION BOUNDARY AUDIT

In strict accordance with the Stage 6 architectural charter, the local inference runtime was subjected to security isolation tests:

1. **Zero StrongBox Key Access:** The inference engine executes in standard Android user-space and has zero programmatic access to `AndroidKeyStore` or the Titan M2 StrongBox private signing key (`qflex_edge_identity`).
2. **Zero Ticket Signing Authority:** Model output cannot sign or issue authorization tickets.
3. **No Direct Audit Database Mutation:** The inference engine has read-only access to its own context; audit writes are mediated exclusively through `DurableAuditLedger` which computes SHA-256 hashes inside native Rust.
4. **No Direct Network Access:** 100% of proposal processing is air-gapped and local to the device memory.
5. **No Policy Core Alteration:** The model possesses no mechanism to reconfigure Rust policy boundaries.

---

## 4. AUDIT TRAIL VERIFICATION (1,682 BLOCKS)

Following execution of the synthetic baseline and 30 real-model benchmark trials, the SQLite WAL database (`sentinel_audit.db`) was audited for cryptographic continuity. All 1,682 sequential events from block 1 to block 1,682 verified unbroken from genesis:

$$\text{Audit Genesis: } \mathtt{0000000000000000000000000000000000000000000000000000000000000000}$$
$$\text{Audit Head (Block 1682): } \mathtt{695b9a82462471c8... \quad (Mathematically Verified)}$$

---

## 5. CONCLUSION & READINESS FOR STAGE 6.2C

Stage 6.2B has achieved all stated acceptance criteria on the CPU baseline:
* Candidate model provenance and SHA-256 hashes are established.
* The unprivileged model boundary is rigorously verified.
* 30/30 structured JSON proposals were parsed without failure.
* The Evidence Verification Layer independently queried authoritative OS state, and the Rust core enforced mathematical solvency ($R \ge O$).

With the CPU baseline confirmed, the system is primed for **Stage 6.2C: Tensor G6 NPU Acceleration Experiments**.

