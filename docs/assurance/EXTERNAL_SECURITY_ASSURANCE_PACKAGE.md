# QuantumFlex External Security Assurance Package

**Document Version:** 1.0.0  
**Date:** November 8, 2026  
**Audience:** Outside Reviewers, NLnet Foundation (Track A), Enterprise Architecture Reviewers, Independent Cryptographic Auditors  
**Author:** Rahshaun Chambers (Rocky)  
**Repository:** `https://github.com/rahshaun44-byte/mycelium`  
**Baseline Git Commit:** `9b3927b9efca76b9f142d72c105378a9d3805f79`  
**Classification:** **INTERNAL AUDIT & INDEPENDENT REPRODUCIBILITY PASS** *(Not a Third-Party Certification)*

---

## 1. Architecture & Trust Boundaries

QuantumFlex operates as an asymmetric, hardware-anchored edge-to-witness mesh:
* **Edge Node (`qfx-pixel`):** Physical Google Pixel 11 Pro (`65290DLKX002JD`), running Android 17 / API 37 with Google Tensor G6 (`grizzly`). The hardware root of trust is an **Android Titan M2 StrongBox Keymaster** storing private signing key `qflex_edge_identity`.
* **Witness Node (`qfx-yoga`):** Physical Lenovo Yoga 7 2-in-1 14AKP10, running Ubuntu 24.04 LTS (AMD Ryzen 7 8845HS) with **Microsoft Pluton TPM 2.0**.
* **Transport Plane:** End-to-end encrypted WireGuard overlay via Tailscale (`100.64.0.0/10`). All local Wi-Fi and public IP interfaces are closed to inbound traffic.
* **Separation of Concerns:** The public-commons core (NLnet Track A grant scope) is strictly isolated from commercial Web3 micro-settlement routes behind `ENABLE_COMMERCIAL_SETTLEMENT=1`.

---

## 2. Threat Model

We assume an active, capable adversary with the following capabilities:
1. **Compromised Edge OS / Root Access:** The adversary gains root permissions on the Android device and attempts to alter local SQLite WAL records, forge action decisions, or replay old state.
2. **Untrusted Local Network:** The local Wi-Fi LAN (TP-Link Archer BE3600) and ISP upstream (Astound Broadband) are considered hostile, subject to sniffing, packet injection, and DNS spoofing.
3. **Malicious / Hallucinated LLM Actions:** On-device models (FunctionGemma 270M) may hallucinate unauthorized shell executions, file exfiltration, or privileged service calls.
4. **Compiler Supply-Chain Tampering:** An adversary replaces or alters the local Open Policy Agent compiler binary to inject false allowances.
5. **Mutation Baseline Weakening:** An insider or compromised script silently relaxes test baselines to conceal regression in security policies.

---

## 3. Security Assumptions

1. **Hardware Enclave Integrity:** The physical Titan M2 StrongBox (Pixel) and Microsoft Pluton TPM (Yoga) resist non-destructive side-channel key extraction.
2. **Cryptographic Primitives:** SHA-256, Ed25519, NIST FIPS 203 (ML-KEM), and NIST FIPS 204 (ML-DSA) remain mathematically sound against classical attacks.
3. **Differential Reference Validity:** OpenSSL 3.5.5 reference implementation correctly computes FIPS 203/204 test vectors for KAT differential testing.
4. **Isolated Test Execution:** Python `tempfile.TemporaryDirectory` provides effective filesystem isolation for AST mutant sandboxes.

---

## 4. Mutation-Testing Methodology

Unlike line-coverage metrics that measure whether code was executed, QuantumFlex uses AST-aware source mutation ([`scripts/ast_mutation_engine.py`](file:///home/quant/mycelium/scripts/ast_mutation_engine.py)):
1. **Location Resolution:** Parses Rego AST via `opa parse --json-include locations`, mapping expressions to 1-based byte/rune offsets.
2. **Negation & Inversion:** Inverts boolean expressions (`expr` $\leftrightarrow$ `not expr`) while skipping synthetic bodies and default rule definitions.
3. **Sandboxed Isolation:** Each mutant executes inside an ephemeral sandbox; source files are never modified in place.
4. **Strict Error Distinction:** Runtime crashes and type conflicts (`eval_conflict_error`) evaluate strictly to `EXECUTION_ERROR` and are never credited as assertion kills (`KILLED`).
5. **Committed Baseline Attestation:** Baselines (`mutation_baseline.json`) are cryptographically anchored in [`mutation_baseline.attestation.json`](file:///home/quant/mycelium/sentinel/policies/mutation_baseline.attestation.json). Any unauthorized relaxation causes `scripts/mutation_ratchet.py` to abort with exit code `2`.

---

## 5. Fault-Injection Benchmark Results

Subjected to 10 automated failure modes in [`tests/test_edge_fault_injection_benchmark.py`](file:///home/quant/mycelium/tests/test_edge_fault_injection_benchmark.py):

| Test ID | Failure Mode Injected | Expected Behavior | Measured Result | Verdict |
|---|---|---|---|---|
| **FT-01** | Mid-write SIGKILL / Power Loss | SQLite WAL atomic rollback | 50 records verified intact | **PASS** |
| **FT-02** | 1-bit payload flip (Record 25) | SHA-256 chain break detected | `Content tampered at seq 25` | **PASS** |
| **FT-03** | Sequence deletion (Record 30) | Sequence hole detected | `Sequence discontinuity: expected 30` | **PASS** |
| **FT-04** | Timestamp regression (-500ms) | Non-monotonic clock flagged | Backward timestamp detected | **PASS** |
| **FT-05** | Alternate chain / head substitution | External anchor mismatch | `External Head Mismatch` detected | **PASS** |
| **FT-06** | Duplicate sequence injection | SQLite PRIMARY KEY rejection | `sqlite3.IntegrityError` triggered | **PASS** |
| **FT-07** | Invalid genesis hash (Record 1) | Genesis anchor mismatch | `Content tampered at seq 1` detected | **PASS** |
| **FT-08** | Corrupted WAL tail append | Rollback to last clean frame | 40 records verified intact | **PASS** |
| **FT-09** | Manifest substitution attack | SHA-256 digest divergence | Substitution flagged | **PASS** |
| **FT-10** | Stale witness anchor presentation| Sequence regression alert | `External Head Mismatch` detected | **PASS** |

---

## 6. Reproducibility Manifests

Machine-readable provenance records committed to Git:
1. **Security Attestation Build:** [`docs/assurance/SECURITY_ATTESTATION_BUILD.json`](file:///home/quant/mycelium/docs/assurance/SECURITY_ATTESTATION_BUILD.json)
2. **Independent Verification Manifest:** [`docs/assurance/INDEPENDENT_VERIFICATION_MANIFEST_v0.4.0.json`](file:///home/quant/mycelium/docs/assurance/INDEPENDENT_VERIFICATION_MANIFEST_v0.4.0.json)
3. **PQC Admission Summary:** [`docs/assurance/PQC-Admission-Summary.json`](file:///home/quant/mycelium/docs/assurance/PQC-Admission-Summary.json)

---

## 7. Known Limitations

1. **Model Scope:** FunctionGemma 270M IT is optimized for low-latency, structured on-device action proposals (74.86 tok/s decode). It does not possess deep multi-step scientific or broad domain reasoning.
2. **Single Witness Node:** The current QETA implementation anchors the Pixel to one independent workstation witness (`qfx-yoga`). While resilient against local phone compromise, a malicious or offline witness requires failover.
3. **Asynchronous QPU Telemetry:** IBM Quantum execution jobs (`dbl33e56...`) are batch-asynchronous via IBM Quantum Platform cloud API; real-time cryostat execution is subject to remote queue delays.

---

## 8. Independent Verification Instructions

To verify all claims from a fresh environment without trusting developer state:

```bash
# 1. Clone repository
git clone https://github.com/rahshaun44-byte/mycelium /tmp/qf-audit
cd /tmp/qf-audit

# 2. Verify OPA compiler binary hash
sha256sum /home/quant/.local/bin/opa
# Expected: dfd5081fc6f930dfeaf2a225e31e616fc227dc0c7b43019b73d6f8fb8a1de1aa

# 3. Run full verification test battery
/home/quant/.venv/bin/pytest tests/test_policy_adversarial_admission.py \
    tests/test_edge_fault_injection_benchmark.py \
    tests/test_ast_mutation_engine.py \
    tests/test_mutation_ratchet.py \
    scripts/audit/

# 4. Run mutation ratchet gate
python3 scripts/mutation_ratchet.py

# 5. Build fresh machine-readable attestation
python3 scripts/audit/build_security_attestation.py
```

---

## 9. Evidence Provenance

* **Git Tag:** `v0.4.0-milestone2-verified`
* **Release APK:** `app-release.apk` (v2 signed, SHA-256 `c8712abd...`)
* **Native Rust Membrane:** `libqflex_edge.so` (SHA-256 `498a6f77...`)
* **Physical QPU Hardware Runs:**
  * Uncalibrated / Rejected: `db8nsvob3g5c73egl760` (0.0 entropy credit)
  * Calibrated / Certified: `dbl33e56p51s73cnltvg` ($\langle \mathcal{W} \rangle = -0.4355 < 0$, Entry #42)

---

## 10. Outstanding Risks & Forward Roadmap

1. **Stage 7 Distributed Consensus:** Migrate the single witness anchor (`qfx-yoga`) to a multi-node Byzantine fault-tolerant (BFT) witness quorum.
2. **Formal Verification of Rust FFI:** Complete formal verification of the `ctypes` / JNI boundary between Android Java/Kotlin and `libqflex_edge.so`.
3. **Third-Party External Audit:** Commission independent third-party penetration testing and formal cryptographic evaluation prior to any public mainnet token release.

