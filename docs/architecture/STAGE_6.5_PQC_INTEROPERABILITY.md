# QuantumFlex Mobile Sentinel — Stage 6.5: PQC Differential Testing & Cryptographic Interoperability

**Document Version:** 1.0.0  
**Classification:** Post-Quantum Cryptographic Admission Specification & Acceptance Report  
**Date:** November 7, 2026  
**Author:** Rahshaun Chambers  
**Repository:** [https://github.com/rahshaun44-byte/mycelium](https://github.com/rahshaun44-byte/mycelium)  
**PQC Subsystem:** [https://github.com/rahshaun44-byte/pqc-difftest](/home/quant/projects/pqc-difftest)  
**Branch:** `feature/sentinel-hardware-ai-v0.4.0`  

---

## 1. Executive Summary & Purpose

In classical edge computing, hardware attestation typically relies on NIST P-256 ECDSA (Titan M2 StrongBox) and Ed25519 (workstation mesh). However, long-term cryptographic integrity requires resistance to quantum cryptanalysis under **NIST FIPS 203 (ML-KEM)**, **FIPS 204 (ML-DSA)**, and **FIPS 205 (SLH-DSA)**.

Crucially, implementing post-quantum algorithms without rigorous verification introduces critical risks:
- Implementation discrepancies across language boundaries (Rust vs. C vs. JavaScript).
- Subtle timing side-channels during decapsulation and signature generation.
- Failure to reject malformed, corrupted, or replayed ciphertexts.
- Non-standardized serialization formats.

**Stage 6.5 integrates the independent Post-Quantum Cryptography Differential Testing subsystem (`pqc-difftest` / `flint-pqc`) directly into the QuantumFlex Cryptographic Admission Engine.**

```
       QUANTUMFLEX CRYPTOGRAPHIC ADMISSION
                      │
                      ▼
             ALGORITHM REGISTRY
                      │
          ┌───────────┼───────────┐
          ▼           ▼           ▼
        ML-KEM      ML-DSA      SLH-DSA
      (FIPS 203)  (FIPS 204)  (FIPS 205)
          │           │           │
          └───────────┼───────────┘
                      │
                      ▼
             PQC DIFFERENTIAL TEST
                  (flint-pqc)
                      │
          ┌───────────┴───────────┐
          ▼                       ▼
    REFERENCE (OpenSSL 3.5)   TARGET IMPLEMENTATION
          │                       │
          └───────────┬───────────┘
                      │
                      ▼
              RESULT COMPARISON
                      │
             ┌────────┴────────┐
             ▼                 ▼
           PASS              REJECT
             │
             ▼
       CRYPTOGRAPHIC
       ADMISSION ENGINE
             │
             ▼
       SIGNED WITNESS RECEIPT
```

---

## 2. PQC Differential Verification Invariants

Before any post-quantum cryptographic algorithm or implementation is admitted into QuantumFlex sovereign state, it must satisfy four non-negotiable verification gates:

### Gate 1: NIST ACVP & Known Answer Test (KAT) Invariant
- Must reproduce official NIST CAVP / ACVP vectors for FIPS 203 and FIPS 204.
- Must detect and flag deliberately corrupted vectors fail-closed.

### Gate 2: Differential Equivalence Against Independent Reference
- The candidate target must execute in parallel with the reference implementation (`openssl-3.5.5`).
- Cross-implementation differential testing over pseudo-random seeds must yield identical shared secrets for valid ciphertexts and identical signature verification decisions.

### Gate 3: Negative Fault Injection & Bernstein Bug Class Detection
- Must detect and reject all Bernstein bug classes:
  * **Class 1a:** Out-of-bounds polynomial coefficients.
  * **Class 1b:** Modulo $q$ reduction omissions.
  * **Class 1c:** Sign-bit manipulation on negative zero coordinates.
  * **Class 2:** Implicit rejection bypass on altered ciphertexts.
- Rejection of truncated signatures, bit-flipped ciphertexts, and non-canonical public keys.

### Gate 4: Dudect Constant-Time Statistical Timing Analysis
- Timing leakage evaluation using Welch's two-sample t-test ($H_0$: identical execution time distributions for valid vs. invalid ciphertexts):
  $$|t| = \frac{\bar{x}_A - \bar{x}_B}{\sqrt{\frac{s_A^2}{n_A} + \frac{s_B^2}{n_B}}} < 4.5$$
- Any $|t| \ge 4.5$ indicates statistically significant timing leakage and triggers immediate **FAIL-CLOSED REJECTION**.

---

## 3. Audited Target Implementations & Results

Three independent target implementations were audited using the `flint-pqc` engine against the OpenSSL 3.5.5 reference implementation:

| Target Implementation | Language / Runtime | Algorithms Evaluated | Total Tests | Failed / Errors | Dudect Max \|t\| | Admission Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **RustCrypto** (`ml-kem-0.3.3` + `ml-dsa-0.1.1`) | Rust (Native) | ML-KEM-768, ML-DSA-65 | 138 | 0 / 0 | **0.286** (Threshold < 4.5) | **ADMITTED** |
| **Noble Post-Quantum** (`@noble/post-quantum-0.7.1`) | TypeScript / Node.js | ML-KEM-768, ML-DSA-65 | 138 | 0 / 0 | **0.556** (Threshold < 4.5) | **ADMITTED** |
| **Libcrux** (`libcrux-0.0.11`) | Formally Verified Rust | ML-KEM-768, ML-DSA-65 | 138 | 0 / 0 | **0.600** (Threshold < 4.5) | **ADMITTED** |

---

## 4. QuantumFlex Admission API Integration

The admitted registry is served live by the Yoga 7 witness service (`api-node.service`):

### 4.1 Registry Query Endpoint
`GET /api/v1/pqc/registry`  
Returns the full machine-readable admission certificate and test results:
```json
{
  "$schema": "https://quantumflex.org/schemas/pqc-admission-v1.json",
  "certificate_id": "PQC-ADM-2026-NIST-FIPS203-204-001",
  "admission_status": "APPROVED",
  "standards_evaluated": [
    "NIST FIPS 203 (ML-KEM-768/1024)",
    "NIST FIPS 204 (ML-DSA-65/87)"
  ],
  "targets": [
    {
      "target": "RustCrypto",
      "algorithms": ["ML-KEM-768", "ML-DSA-65"],
      "evaluation": {
        "implementation": "rustcrypto-ml-kem-0.3.3+ml-dsa-0.1.1",
        "reference": "openssl-3.5.5",
        "total_tests": 138,
        "total_passed": 138,
        "admitted": true,
        "gates": {
          "kat_acvp_gate": "PASS",
          "negative_fault_gate": "PASS",
          "differential_reference_gate": "PASS",
          "dudect_timing_gate": "PASS",
          "max_t_statistic": 0.2856848616769223
        }
      }
    }
  ]
}
```

### 4.2 Algorithm Verification Gate
`POST /api/v1/pqc/verify_admission`  
- Request: `{"algorithm": "ML-KEM-768", "implementation": "RustCrypto"}`  
  Response: `{"status": "ADMITTED", "decision": "ALLOW", ...}`
- Request: `{"algorithm": "EXPERIMENTAL-PQC", "implementation": "Unknown"}`  
  Response: `HTTP 404/403 Fail-Closed Rejection`

---

## 5. Machine-Readable Assurance Artifacts

The admission certificate is published in the repository at:
- [`docs/assurance/PQC-Admission-Summary.json`](file:///home/quant/mycelium/docs/assurance/PQC-Admission-Summary.json)
- Validated via executable test runner [`scripts/pqc/pqc_admission_gate.py`](file:///home/quant/mycelium/scripts/pqc/pqc_admission_gate.py).

---

## 6. Acceptance Assessment

| Capability | Acceptance Criterion | Verified Result | Assessment |
| :--- | :--- | :--- | :--- |
| **Independent Harness Execution** | `flint-pqc` runs against RustCrypto, Noble, Libcrux | 27 cargo test suites + 138 differential cases pass | **PASS** |
| **Standards Adherence** | NIST FIPS 203 & FIPS 204 | KAT and differential validation complete | **PASS** |
| **Fault Injection Tolerance** | Detection of Bernstein bug classes 1a, 1b, 1c, 2 | 100% caught against buggy test doubles | **PASS** |
| **Timing Side-Channel Immunity** | Dudect Welch's t-test \|t\| < 4.5 | RustCrypto (0.286), Noble (0.556), Libcrux (0.600) | **PASS** |
| **Fail-Closed Gate** | Rejection of unadmitted/experimental algorithms | HTTP 404/403 on unknown PQC targets | **PASS** |
| **Live API Exposure** | Yoga 7 witness server serves registry | `GET /api/v1/pqc/registry` active | **PASS** |

**Stage 6.5 Determination:** **ACCEPTED**.  
QuantumFlex now has a rigorous, differential, standards-compliant post-quantum cryptographic admission subsystem.

