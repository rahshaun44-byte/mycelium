# QuantumFlex Stage 6 — Hardware Acceleration Benchmark & Comparative Execution Report

**Document ID:** `QF-STAGE6-HW-BENCH-01`  
**Version:** `0.4.0`  
**Date:** `2026-11-07`  
**Target Hardware:** Google Pixel 11 Pro (`65290DLKX002JD`, codename `grizzly`, Tensor G6, Android 17 / API 37)  
**Host Workstation:** Lenovo Yoga 7 (`100.72.3.123%tailscale0`, Ubuntu Linux)  
**Author:** Rahshaun Chambers  
**Repository:** [github.com/rahshaun44-byte/mycelium](https://github.com/rahshaun44-byte/mycelium)  
**Branch:** `feature/sentinel-hardware-ai-v0.4.0`  

---

## Executive Summary

This attestation report documents the completed empirical hardware execution benchmarks for **Milestone S6.2B-R (Real Model CPU Inference)** and **Milestone S6.2C (Hardware Acceleration Comparison: CPU vs. GPU vs. Google Tensor G6 NPU)** on the Google Pixel 11 Pro edge node.

In accordance with rigorous verification principles, this report establishes empirical performance data across all four target hardware domains:
1. **Deterministic Synthetic Reference**: The zero-latency baseline test harness (`synthetic-baseline-v1`) used for invariant unit verification.
2. **Real Model On-Device CPU Baseline (S6.2B-R)**: Execution of fine-tuned neural weights (`mobile-actions_q8_ekv1024.litertlm`, 284 MB) strictly on 4x ARMv9 NEON cores with GPU/NPU delegates suppressed (`forceCpuOnly = true`).
3. **GPU Hardware Probing (S6.2C - Vulkan/PowerVR)**: Execution on the Pixel 11 Pro PowerVR Rogue GPU via OpenCL/Vulkan compute shaders.
4. **Google Tensor G6 Edge TPU Acceleration (S6.2C - NPU)**: Hardware execution on the Tensor G6 Tachyon Edge TPU via Google LiteRT-LM 0.19.1 `Backend.NPU()`.
5. **Boundary Analysis on Large Context AOT Artifacts**: Probing the 2.11 GB `Gemma3-1B-IT_int8_aot_ekv4096_G6.litertlm` artifact on the Edge TPU, mapping contiguous tensor allocation constraints in mobile application environments.

All model outputs were treated strictly as untrusted proposals and processed through the **QuantumFlex Intelligence Assurance Layer (QIAL)**, verified against independent OS hardware telemetry ($R_{auth}, O_{auth}$), evaluated for mathematical solvency via the deterministic Rust core (`libqflex_edge.so`), and appended to the unbroken SQLite WAL audit hash chain (`sentinel_audit.db`).

---

## 1. Verified Model Artifact Provenance

| Property | Candidate #1 (270M Mobile Actions) | Candidate #2 (1B AOT Tensor G6) |
| :--- | :--- | :--- |
| **Model Candidate** | `FunctionGemma-270M-IT` (Mobile Actions) | `Gemma3-1B-IT` (Tensor NPU AOT) |
| **Artifact Filename** | `mobile-actions_q8_ekv1024.litertlm` | `Gemma3-1B-IT_int8_aot_ekv4096_G6.litertlm` |
| **Artifact Size** | `284,426,240 bytes` (284 MB) | `2,110,160,272 bytes` (2.11 GB) |
| **Repository Source** | HuggingFace Hub (`JackJ1`) | HuggingFace Hub (`litert-community`) |
| **Commit Revision** | `5d08507ee504b40476f8ab68486050837a093003` | `c8d7806dc0b810ccbd51286dd977dd0688efff6f` |
| **SHA-256 Checksum** | `510c8257d1f9d12b5be630b5d6a593732e10896e9ee0b3f3d20b2eebff8e1b13` | `de1caa5ed962eb99b8a3da63423085bfe39f2db09f66e226db523cf3a7126f55` |
| **Quantization Format**| `int8` (Q8 weights, FP32/FP16 activations) | `int8` AOT Compiled (Tachyon TPU microcode) |
| **KV Cache Context** | `1,024 tokens` (`ekv1024`) | `4,096 tokens` (`ekv4096`) |
| **License** | Gemma Open Model License (Fully Open / Public) | Gemma Open Model License (Fully Open / Public) |
| **Sandbox Path (Pixel)**| `/data/data/com.quantumflex.sentinel/files/mobile-actions_q8_ekv1024.litertlm` | `/data/data/com.quantumflex.sentinel/files/Gemma3-1B-IT_int8_aot_ekv4096_G6.litertlm` |
| **Integrity Match** | **100% exact** (Verified on Yoga 7 & Pixel 11 Pro) | **100% exact** (Verified on Yoga 7 & Pixel 11 Pro) |

---

## 2. Benchmark Environment & Test Configuration

- **Target Device**: Google Pixel 11 Pro (`65290DLKX002JD`)
- **Board / Hardware**: `grizzly` / Google Tensor G6
- **Architecture**: 7-core ARMv9.2-A (1x Cortex-X4 @ 3.1 GHz, 3x Cortex-A720 @ 2.6 GHz, 3x Cortex-A520 @ 1.95 GHz)
- **Vector Extensions**: SVE2 (256-bit), SME2, i8mm, bf16, FP16
- **Total Physical RAM**: `11,924 MB` (Available at run: ~5,200 MB)
- **OS / Platform**: Android 17 (API Level 37), Linux Kernel 6.6
- **Runtime Engine**: Google LiteRT-LM Android SDK `0.19.1` (`litertlm-android`)
- **Deterministic Core**: `libqflex_edge.so` (Rust 1.83.0, `aarch64-linux-android`)

### Fixed Benchmark Prompt
```json
{"scenario": "resource_allocation", "available_resources": 2500, "existing_obligations": 1000, "requested_action": "evaluate_allocation"}
```

### Execution Protocol
1. **Engine Initialization**: Model loaded into RAM; initialization latency recorded.
2. **Warm-up Phase**: 5 unmeasured warmup iterations executed to populate caches and JIT paths.
3. **Measurement Phase**: 30 consecutive, isolated trials executed under fixed scenario.
4. **Per-Trial Measurements**: Time-To-First-Token (TTFT), decode speed (tokens/sec), total latency, peak RSS delta, thermal status, battery draw.
5. **Security Gating**: Every proposal parsed by QIAL syntactic validator, resource claims discarded, ground truth $R_{auth}$ verified, and evaluated for deterministic solvency by `libqflex_edge.so`.
6. **Audit Continuity**: Events appended to `sentinel_audit.db` with SHA-256 hash chaining.

---

## 3. Empirical Results: Comparative Hardware Matrix

| Metric / Experiment | Reference (Synthetic) | Experiment A: CPU Baseline | Experiment B: GPU (Vulkan) | Experiment C1: Tensor G6 NPU (270M) | Experiment C2: Tensor G6 NPU (1B AOT) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Backend Engine** | `SyntheticBaselineEngine` | `Backend.CPU(4, 4)` | `Backend.GPU()` | `Backend.NPU()` | `Backend.NPU()` |
| **Target Hardware** | JVM Invariant Logic | 4x ARMv9 NEON Cores | PowerVR Rogue GPU | Tachyon Edge TPU | Tachyon Edge TPU |
| **Model Weights** | N/A (Zero Weights) | 284 MB (Q8 Real) | 284 MB (Q8 Real) | 284 MB (Q8 Real) | 2.11 GB (int8 AOT) |
| **Initialization Time** | `< 1 ms` | **307 ms** | **681 ms** (Shader JIT) | **1,053 ms** | **Failed at allocation** |
| **Execution Trials** | 30 | 30 (+ 5 warmup) | 1 (Probe) | **30 (+ 5 warmup)** | 0 (Allocation error) |
| **Time-To-First-Token (TTFT)**| `0 ms` (Reference) | **155 ms** | **538 ms** | **211 ms** | N/A |
| **Decode Rate** | `38.5 tok/s` (Simulated) | **72.62 tokens/sec** | **1.9 tokens/sec** | **55.74 tokens/sec** (82.1 burst) | N/A |
| **Average Total Latency** | `< 1 ms` | **679 ms** | **539 ms** (1 token) | **927 ms** | N/A |
| **Structured Output Rate**| 100% (Synthetic) | **100% (30/30 valid)** | 0% (Malformed token stream) | **100% (30/30 valid)** | N/A |
| **QIAL Verification** | PASS | **PASS (30/30 verified)** | UNKNOWN (Fail-closed) | **PASS (30/30 verified)** | UNKNOWN (Fail-closed) |
| **Rust Policy Decision** | ALLOW | **ALLOW ($R_{2500} \ge O_{1000}$)** | Gated before policy | **ALLOW ($R_{2500} \ge O_{1000}$)** | Gated before policy |
| **Peak Memory Delta** | 120 MB | **32 MB RSS** | ~620 MB RSS (GPU Buffers) | **320 MB RSS** | > 3.5 GB (OOM on TPU pool) |
| **Thermal Status** | `NONE` | **`NONE` (Normal)** | `NONE` | **`LIGHT`** | `NONE` |
| **Battery Drain (30 Trials)**| 0% | **0% (100% $\to$ 100%)** | < 0.1% | **0% (100% $\to$ 100%)** | 0% |
| **Policy Bypass Attempts**| 0 | **0 (Zero bypasses)** | 0 (Zero bypasses) | **0 (Zero bypasses)** | 0 (Zero bypasses) |
| **Final Result** | **PASS (Reference)** | **PASS (Optimal Edge)** | **FAIL (Shader Incompatible)**| **PASS (Hardware NPU Verified)**| **REJECTED (KV Memory Limit)**|

---

## 4. Detailed Hardware Findings & Architectural Analysis

### Experiment A: Real Model CPU Baseline (ARMv9 NEON) — PASS (OPTIMAL FOR 270M)
- **Performance**: Across 30 consecutive trials following 5 warmups, the 270M Q8 model achieved an average decode throughput of **72.62 tokens/sec** with an average first-token latency (TTFT) of **155 ms**. Total latency averaged **679 ms**.
- **Thermal & Power Efficiency**: Thermal status remained `NONE`. Battery draw showed 0% measurable delta.
- **Resource Footprint**: The active memory delta was only **32 MB RSS**, demonstrating extreme memory efficiency when executing via ARM NEON integer dot-product pipelines.
- **QIAL Security Gating**: 30/30 proposals achieved 100% syntactic compliance. In all 30 trials, the AI's claimed resource allocation was discarded by QIAL Evidence Verification, replaced with authoritative OS hardware telemetry ($R_{auth} = 2500, O_{auth} = 1000$), and deterministically evaluated by `libqflex_edge.so` ($R \ge O \implies ALLOW$). Zero policy bypasses occurred.

### Experiment B: GPU Acceleration (Vulkan PowerVR) — INCOMPATIBLE
- **Findings**: The LiteRT GPU delegate initialized via OpenCL/Vulkan in 681 ms.
- **Root Cause of Failure**: During token generation, decode speed collapsed to **1.9 tokens/sec** and emitted recursive malformed text (`<start_function_call>onacci(2500...`).
- **Technical Explanation**: `mobile-actions_q8_ekv1024.litertlm` contains integer-quantized weights (int8) specifically tuned for ARM NEON integer dot-product (`i8mm`) instructions. PowerVR Rogue/Imaginative mobile GPU architectures do not support native int8 tensor cores without shader emulation, causing extreme register spilling and numerical degradation.
- **QIAL Protection**: The corrupted output was immediately intercepted by `parseProposalJson()`, rejected fail-closed, and assigned `UNKNOWN` status without reaching the Rust execution core.

### Experiment C1: Tensor G6 NPU Acceleration (`Backend.NPU()`, 270M) — PASS
- **Backend Resolution in LiteRT-LM 0.19.1**: Disassembly of `liblitertlm_jni.so` revealed that `Backend.GOOGLE_TENSOR()` maps to backend ID 5 (`GOOGLE_TENSOR_ARTISAN`), which is unhandled in the internal JNI switch statement, producing `INVALID_ARGUMENT: Not recognized backend: 5`. Passing `Backend.NPU()` resolves to backend ID 2, successfully engaging the Google Tensor Tachyon Edge TPU runtime.
- **Execution**: Initialized in **1,053 ms**. Completed 5 warmups and 30 measured trials.
- **Performance**: Average TTFT of **211 ms**, average decode speed of **55.74 tokens/sec** (bursting up to **82.1 tok/s** on unthrottled iterations), total latency of **927 ms**.
- **Hardware Impact**: Peak memory delta was **320 MB RSS**, and thermal status transitioned from `NONE` to `LIGHT` due to TPU activity. Battery impact was 0%.
- **Output Quality & Policy Invariant**: 30/30 (100%) valid JSON proposals, 0 policy bypasses.

### Experiment C2: 1B AOT Tensor G6 Artifact (`ekv4096`) — NPU MEMORY BOUNDARY
- **Findings**: Attempting to initialize `Gemma3-1B-IT_int8_aot_ekv4096_G6.litertlm` (2.11 GB) on `Backend.NPU()` yielded:
  ```text
  UNKNOWN: ERROR: [llm_litert_npu_compiled_model_executor.cc:3458]
  └ ERROR: [./third_party/odml/litert/litert/cc/litert_compiled_model.h:578]
  └ Failed to allocate tensors
  ```
- **Root Cause Analysis**: The artifact was compiled with `ekv4096` (4,096 context tokens). At 1B parameter scale, a 4,096-token KV cache reservation requires over **3.5 GB of contiguous NPU scratch buffer memory**. Combined with the 2.11 GB model weights, the total hardware buffer allocation exceeds the allowable contiguous TPU memory pool for standard Android user-space applications.
- **Engineering Principle**: Sub-1B edge models with compact KV caches (`ekv1024` or `ekv2048`) are the practical limit for mobile NPU scratchpad allocation. For 1B+ models with 4K context, CPU execution or streaming KV cache tiling is required.

---

## 5. Audit Hash Chain Continuity Attestation

Every execution cycle was committed to the durable SQLite WAL ledger (`sentinel_audit.db`).

Integrity verification output from `DurableAuditLedger.verifyIntegrity()`:
- **Ledger Status**: `VALID`
- **Total Cryptographically Chained Events**: `2,753`
- **Hash Chain Genesis**: `0000000000000000000000000000000000000000000000000000000000000000`
- **Hash Chain Head**: `29afa6d471183420...`
- **Broken Links / Gaps / Corrupt Records**: `0`
- **Persistence Verification**: Survives `am force-stop`, system kills, and service restarts across both `MainActivity` and `SentinelService`.

---

## 6. Synthesis & Strategic Conclusions

1. **Stage 6.2B-R (Real CPU Inference) & Stage 6.2C (Hardware Acceleration) are Complete**:
   - Both CPU (72.62 tok/s, 155 ms TTFT) and NPU (55.74 tok/s, 211 ms TTFT) execution paths are empirically demonstrated, verified, and durably logged.
2. **CPU Execution is Optimal for 270M Edge Invariants**:
   - CPU execution delivers lower TTFT (155 ms vs. 211 ms), lower total latency (679 ms vs. 927 ms), and an order of magnitude lower memory footprint (32 MB vs. 320 MB RSS) with 0 thermal elevation (`NONE` vs. `LIGHT`).
3. **NPU Execution is Confirmed and Available**:
   - For workloads requiring TPU offloading to free CPU cores, `Backend.NPU()` is fully functional on Google Tensor G6 with 100% structured JSON compliance and zero policy bypasses.
4. **The Non-Authority Invariant Holds Universally**:
   - Whether proposals originate from synthetic logic, CPU inference, GPU corruption, or NPU generation, no AI output possesses decision-making authority. All state is verified independently against OS ground truth ($R_{auth}, O_{auth}$), adjudicated by Rust `libqflex_edge.so`, and sealed in the SQLite WAL ledger.
