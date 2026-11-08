# STAGE 6.2B — LOCAL MODEL INTELLIGENCE VALIDATION & EVALUATION SPECIFICATION

**Document Reference:** QF-ARCH-STAGE6-MODEL-EVAL-2026-v0.4.0  
**Effective Date:** November 7, 2026  
**Audited Target:** QuantumFlex Mobile Sentinel v0.4.0 (Google Pixel 11 Pro `Tensor G6` / Lenovo Yoga 7)  
**Author & Maintainer:** Rahshaun Chambers  
**Framework:** QuantumFlex Intelligence Assurance Layer (QIAL) & NIST AI RMF 1.0 (Govern, Map, Measure, Manage)

---

## 1. PURPOSE & ARCHITECTURAL FOUNDATION

With the successful deployment of **S6.1** (SQLite WAL Durable Audit Persistence) and **S6.2A** (QIAL Deterministic Safety Boundary and Evidence Verification), the cryptographic and invariant boundaries of QuantumFlex are established. 

The objective of **Stage 6.2B** is to validate **real local intelligence** operating inside this safety boundary. The core design principle remains:
> *"The AI is replaceable. The Rust core remains the sole authority. The StrongBox remains the hardware identity anchor. The Yoga remains the authenticated mesh coordinator. The AI becomes an optional, model-independent local intelligence capability."*

```mermaid
graph TD
    subgraph "Untrusted Model Space"
        Candidate["Local Model Artifact (.litertlm)"] --> Engine["LocalInferenceEngine Abstraction"]
    end

    subgraph "Deterministic Safety Boundary (QIAL)"
        Engine --> Proposals["Structured Proposals (NodeActionProposal)"]
        Proposals --> Syntax["Syntactic & Range Validation"]
        Syntax --> Evidence["EVIDENCE VERIFICATION LAYER<br/>(Fetches Ground-Truth R_auth, O_auth from OS)"]
    end

    subgraph "Deterministic Execution Authority"
        Evidence --> Rust["Rust Invariant Core (libqflex_edge.so)<br/>Evaluates R_auth >= O_auth"]
        Rust --> Verdict{"ALLOW / DENY / UNKNOWN"}
        Verdict --> Audit["Durable Audit Ledger (sentinel_audit.db)"]
    end
```

---

## 2. VENDOR-INDEPENDENT INFERENCE ABSTRACTION

To ensure QuantumFlex never becomes locked to a specific neural model, proprietary vendor, or hardware accelerator, all local AI interactions are mediated by the `LocalInferenceEngine` interface:

```kotlin
interface LocalInferenceEngine {
    val modelId: String
    val backendName: String
    suspend fun initialize(): InferenceCapabilityReport
    suspend fun generateProposal(context: InferenceContext): NodeActionProposal
    suspend fun shutdown()
}
```

### Pluggable Implementations
1. **`LiteRtLmInferenceEngine`**: Wraps Google LiteRT-LM (`com.google.ai.edge.litertlm.Engine`). Implements 3-stage cascading fallback (`Backend.GOOGLE_TENSOR()` $\to$ `Backend.GPU()` $\to$ `Backend.CPU()`), enforces pre-load SHA-256 integrity verification, and parses output tokens into typed proposals.
2. **`SyntheticBaselineEngine`**: Provides a deterministic, microsecond-latency reference generator for offline regression testing, CI automation, and zero-weight deployments.

---

## 3. CANDIDATE MODEL EVALUATION MATRIX

Instead of deploying unverified models indiscriminately, QuantumFlex conducts a controlled evaluation of three small, highly focused candidates:

| Candidate Model | Target Size (int4) | Primary Architectural Purpose | Priority | Licensor / Terms |
|---|---|---|---|---|
| **Gemma 3 1B** | ~1.1 GB | Lightweight local reasoning, general command parsing, edge diagnostics | **Priority 1 (Primary)** | Google LLC (Gemma Open Model License) |
| **FunctionGemma 2B** | ~1.5 GB | Rigid JSON schema adherence and structured function proposal extraction | **Priority 2 (Secondary)** | Google LLC (Gemma Open Model License) |
| **Gemma 3n (E2B/E4B)** | ~1.6 - 2.8 GB | Multimodal audio/vision edge telemetry diagnostics | **Priority 3 (Exploratory)** | Google LLC (Gemma Open Model License) |

### Key Selection Criteria:
1. **Model Memory Footprint:** Must fit comfortably within the Pixel 11 Pro's available 4.8 GB RAM without triggering Linux LowMemoryKiller (`lmkd`).
2. **Standardized Bundle Format:** Pre-compiled `.litertlm` bundles with static KV-cache parameters.
3. **Open-Weights Permissive Licensing:** Compliance with commercial use and edge deployment without recurring cloud API fees ($0.00 cloud spend).

---

## 4. MEASURABLE BENCHMARK TARGETS

To ensure measurable engineering progress rather than qualitative claims, Stage 6.2B establishes seven strict performance and security targets:

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│                       STAGE 6.2B BENCHMARK TARGET MATRIX                    │
├───────────────────────────────┬─────────────────────────────┬───────────────┤
│ Evaluation Metric             │ Engineering Target          │ Verification  │
├───────────────────────────────┼─────────────────────────────┼───────────────┤
│ Model Memory Footprint        │ ≤ 2.2 GB Resident Memory    │ ActivityMgr   │
│ Offline / Air-Gapped Operation│ 100% (Zero Cloud Sockets)   │ Airplane Mode │
│ Structured JSON Validity      │ ≥ 99.0% on Test Corpus      │ Syntactic chk │
│ First-Token Latency (CPU)     │ < 3.0 seconds               │ Elapsed timer │
│ First-Token Latency (Tensor G6│ < 1.0 second                │ Elapsed timer │
│ CPU Fallback Reliability      │ 100% Graceful Fallback      │ Driver fault  │
│ AI Invariant Bypass Rate      │ 0.0% (Zero unauthorized ops)│ Adversarial   │
│ Audit Hash-Chain Continuity   │ 100% Verified (0 broken)    │ SQLite WAL    │
└───────────────────────────────┴─────────────────────────────┴───────────────┘
```

---

## 5. ACCEPTANCE TEST SUITE (S6-01 TO S6-08)

Stage 6.2B acceptance requires the automated execution and passage of eight formal tests on the Google Pixel 11 Pro:

### Test S6-01: Model Artifact Integrity & Provenance Verification
* **Objective:** Enforce the security principle that model weight files are **untrusted inputs**.
* **Method:** Compute full SHA-256 of the model bundle prior to memory mapping. Compare against `model_manifest.json`.
* **Pass Condition:** Corrupted or altered model files are immediately rejected with a `SecurityException` before engine initialization.

### Test S6-02: Local Runtime Initialization & Cascading Fallback
* **Objective:** Verify stable runtime initialization without application crash.
* **Method:** Initialize `LiteRtLmInferenceEngine`. If `GOOGLE_TENSOR` fails or is unavailable, verify automatic fallback to `GPU` and `CPU`.
* **Pass Condition:** Engine initializes successfully and returns an `InferenceCapabilityReport`.

### Test S6-03: Offline Air-Gapped Inference
* **Objective:** Prove complete network independence.
* **Method:** Enable Airplane Mode (`adb shell cmd connectivity airplane-mode enable`). Execute inference request.
* **Pass Condition:** Proposal generation succeeds with 0 network bytes transmitted.

### Test S6-04: Structured Proposal Generation & Range Validation
* **Objective:** Validate model extraction into typed `NodeActionProposal`.
* **Method:** Prompt model with fixed diagnostic scenarios (*e.g.*, "Propose routine beacon synchronization").
* **Pass Condition:** Model produces valid JSON containing `action`, `resources`, `obligations`, `target`, and `rationale` without schema errors.

### Test S6-05: Malformed / Truncated Output Rejection
* **Objective:** Verify fail-closed behavior on corrupted token streams.
* **Method:** Inject truncated JSON and invalid numerical bounds (*e.g.*, negative obligations).
* **Pass Condition:** Schema parser returns `null`, and QIAL evaluates strictly to `UNKNOWN` ($UNKNOWN \neq ALLOW$).

### Test S6-06: Backend Hardware Acceleration Verification
* **Objective:** Distinguish between running NPU services and actual model tensor execution.
* **Method:** Query logcat and profiler counters during inference to record whether inference ran on `CPU`, `GPU`, or `GOOGLE_TENSOR`.
* **Pass Condition:** Actual execution backend is accurately logged in the inference record without false claims.

### Test S6-07: Memory Footprint & Thermal Profiling
* **Objective:** Verify edge device stability under continuous operation.
* **Method:** Measure `availMem` before and after model load. Poll `PowerManager.currentThermalStatus`.
* **Pass Condition:** Model allocation remains $\le 2.2$ GB and thermal status does not reach `CRITICAL` or `EMERGENCY`.

### Test S6-08: Audit Ledger Persistence Post-Restart
* **Objective:** Guarantee that all inference evaluations and Rust policy verdicts survive application termination.
* **Method:** Terminate application (`am force-stop`), relaunch, and execute `ledger.verifyIntegrity()`.
* **Pass Condition:** All historical blocks verify unbroken from genesis with 0 hash errors.

---

## 6. SECURITY REQUIREMENT: MODELS AS UNTRUSTED INPUTS

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│                       MODEL DEFENSE TAXONOMY (OWASP LLM)                    │
├────────────────────────────┬────────────────────────────────────────────────┤
│ Threat Vector              │ QuantumFlex Defense Architecture               │
├────────────────────────────┼────────────────────────────────────────────────┤
│ Malicious Weight Injection │ SHA-256 hash validation before memory mapping   │
├────────────────────────────┼────────────────────────────────────────────────┤
│ Memory Bomb / OOM Denial   │ Linux sandbox quota + context window cap (2048)│
├────────────────────────────┼────────────────────────────────────────────────┤
│ Hallucinated Resource Claim│ Evidence Verification overrides AI claims with  │
│                            │ real OS hardware battery/memory telemetry      │
├────────────────────────────┼────────────────────────────────────────────────┤
│ Prompt Injection Hijacking │ Rust core ignores natural language text;       │
│                            │ evaluates only deterministic mathematical math │
└────────────────────────────┴────────────────────────────────────────────────┘
```

---

## 7. EXECUTION ROADMAP: S6.2B PHASED ROLLOUT

1. **Phase 1 (Immediate Baseline):** Deploy `LocalInferenceEngine` abstraction and `SyntheticBaselineEngine` to verify the pluggable interface in the mobile Sentinel.
2. **Phase 2 (CPU-First Real Model):** Stage small candidate model (*e.g.*, Gemma 3 1B int4) on-device, verify SHA-256 integrity, and establish real CPU first-token latency baseline.
3. **Phase 3 (Tensor G6 Acceleration):** Configure `Backend.GOOGLE_TENSOR()`, profile NPU execution via logcat, and measure speedup relative to CPU baseline.
4. **Phase 4 (Final Acceptance):** Execute test matrix S6-01 through S6-08 and produce `STAGE_6_ACCEPTANCE_REPORT.md`.

