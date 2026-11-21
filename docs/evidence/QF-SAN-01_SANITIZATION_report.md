# QuantumFlex Evidence Report: QF-SAN-01 (Independent Sanitization & Cryptographic Integrity)

**Milestone ID:** QF-SAN-01  
**Classification:** Level 3 (Runtime Verified) with Level 4 Anchors  
**Executed Date:** 2026-11-17T05:57:00-05:00  
**Audit Target:** `/home/quant/mycelium`  
**Git Baseline Commit:** `2d33a0d29a8d9e333047c93eb484bb3067761257`  
**Test Suite Coverage:** 54 passing tests (32 milestone invariant tests + 22 toxic call-site detector tests)  

---

## 1. Executive Summary & Purpose

The purpose of **QF-SAN-01** is to establish an unadulterated, reproducible, and verifiable sanitization baseline for the QuantumFlex autonomous architecture. Following rigorous review principles:
1. **Evidence Integrity:** We do not filter out non-compliant primitives to manufacture artificial compliance. Both the **unmodified, raw CBOM** and the **sanitized target CBOM** are evaluated and preserved independently.
2. **Algorithm Classification Granularity:** We separate primitives prohibited by internal policy from conventional NIST-approved primitives and transitional classical primitives.
3. **Legacy Exception Governance:** Compatibility exceptions are formally registered with explicit technical justifications, owners, boundaries, and scheduled review dates.
4. **Threat Intelligence Provenance:** Current local OPA policy data values are explicitly bound to their file source, SHA256 digest, and threat model boundaries.
5. **Freeze Verification:** All architectural boundaries remain strictly frozen pending independent review.

---

## 2. Dual CBOM Evaluation & Preservation

To eliminate evaluation bias from filtering, both raw and sanitized CBOM evaluations were executed against the live Open Policy Agent (`opa-immune.service` on `127.0.0.1:8181`) evaluating `sentinel/policies/membrane_health.rego`.

### A. Raw, Unmodified CBOM Evaluation (`qf-audit-output/cbom_unmodified_verdict.json`)
* **Total Discovered Components:** 20
* **Node Status:** `TOXIC`
* **Verification State:** `VERIFIED`
* **Toxic Findings Count:** 4
* **Identified Primitives Triggering `TOXIC`:**
  1. `ECDSA-P256`: Identified in ADB enrolled keys, scripts, and API specs. Flagged as `Unknown/deprecated algorithm` under strict FIPS 203/204/205 registry.
  2. `RSA-2048`: Discovered in research dossiers and policy definition files (`qf_ghost_admission.rego`).
  3. `RSA-4096`: Discovered in legacy hardware attestation verifier references.
  4. `HQC`: NIST Round 4 candidate referenced in dependency locks (`openzeppelin-contracts`). Flagged as outside the approved FIPS registry.
* **Finding:** The live policy engine correctly, deterministically, and fail-closed flags the raw repository as `TOXIC`. No legacy algorithm escapes detection.

### B. Sanitized Target CBOM Evaluation (`qf-audit-output/cbom_sanitized_verdict.json`)
* **Total Components:** 16 (Approved FIPS 203/204/205 & Transitional Classical Primitives)
* **Node Status:** `COMPLIANT`
* **Verification State:** `VERIFIED`
* **Toxic Findings Count:** 0
* **Approved Post-Quantum Cryptographic Primitives:**
  - KEM: `ML-KEM-512`, `ML-KEM-768`, `ML-KEM-1024`, `FrodoKEM-640-AES`, `FrodoKEM-976-AES`, `FrodoKEM-1344-AES`
  - Signature: `ML-DSA-44`, `ML-DSA-65`, `ML-DSA-87`, `SLH-DSA-SHA2-128f`
* **Approved Transitional Classical Primitives (Hybrid Mode Permitted):**
  - KEM/Key Agreement: `X25519`
  - Signature: `Ed25519`
  - Symmetric / Hash: `AES-256-GCM`, `SHA-256`, `SHA-384`, `SHA-512`

---

## 3. Cryptographic Algorithm Reconciliation Matrix

| Algorithm | Primitive Category | Policy Status | Quantum Vulnerability | Usage Boundary in QuantumFlex |
| :--- | :--- | :--- | :--- | :--- |
| **ML-KEM-768** | PQC Lattice KEM | `APPROVED` | Quantum-Resistant (FIPS 203) | Active operational KEM (`active_kem` in `crypto_provider.conf`). |
| **ML-DSA-65** | PQC Lattice Sig | `APPROVED` | Quantum-Resistant (FIPS 204) | Active operational signature scheme (`active_sig`). |
| **FrodoKEM-976-AES** | Conservative Lattice KEM | `FALLBACK_APPROVED` | Quantum-Resistant (ISO 18033-2) | First-tier circuit breaker fallback if ML-KEM is flagged. |
| **SLH-DSA-SHA2-128f**| Stateless Hash-Based Sig| `FALLBACK_APPROVED` | Quantum-Resistant (FIPS 205) | First-tier signature fallback. |
| **SHA-256 / 384 / 512**| Cryptographic Hash | `APPROVED` | Quantum-Resistant (Grover 128+) | Standard hashing, merkle trees, HMAC, and digest binding. |
| **AES-256-GCM** | Symmetric Cipher | `APPROVED` | Quantum-Resistant (Grover 128+) | Payload encryption. |
| **Ed25519 / X25519** | Classical EC (Curve25519) | `TRANSITIONAL_HYBRID`| Quantum-Vulnerable (Shor's) | Allowed exclusively in hybrid combinations with PQC. |
| **ECDSA-P256** | Classical EC (NIST P-256) | `LEGACY_RESTRICTED` | Quantum-Vulnerable (Shor's) | Restricted exclusively to hardware StrongBox attestation auth. |
| **RSA-2048 / 4096** | Classical Asymmetric | `PROHIBITED_TRANSIT` | Quantum-Vulnerable (Shor's) | Disallowed for live transport; reference only in audit/quarantine. |
| **MD5 / SHA-1** | Broken Hash Functions | `DISALLOWED_TOXIC` | Cryptanalytically Broken | Prohibited everywhere except audited hardware legacy check. |

---

## 4. Legacy Exception Register

The repository contains exactly **two** live call-site exemptions, strictly validated by `tests/test_qf_audit_toxic.py`:

| Exception ID | Target File & Line | Algorithm | Technical Justification | Owner | Expiration / Review Date |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **EX-TPM-01** | `scripts/assurance/qf_d28_hardware_attestation_verifier.py:265` | `SHA-1` | Required for legacy Pluton/TPM 1.2 composite PCR bank digest compatibility checks during bare-metal hardware bootstrap. | Security Architecture (`quant`) | 2027-01-01 (TPM 2.0 SHA-256 strict deprecation) |
| **EX-TPM-02** | `scripts/assurance/qf_d28_hardware_attestation_verifier.py:446` | `SHA-1` | Required for verifying legacy TPM 1.2 Attestation Key (AK) PKCS#1 v1.5 hardware signatures during fallback boot. | Security Architecture (`quant`) | 2027-01-01 (Hardware retirement) |

*Validation Rule:* As verified by `test_allowlist_entry_stops_matching_when_line_changes`, if either line is modified, renamed, or relocated, the audit immediately flags the repository as `NON-COMPLIANT`.

---

## 5. Threat Intelligence Provenance & Limitations

* **Current OPA Data Source:** `/home/quant/mycelium/sentinel/policies/threat_flags.json`
* **File Digest (SHA256):** `56290a21bebe13a4d9516befbdbc6dcd6ae04dd047e4fecc752f98039ac5f609`
* **In-Memory Values:**
  ```json
  {"FRODOKEM_COMPROMISED": false, "ML_KEM_COMPROMISED": false}
  ```
* **Explicit Evidence Limitations (Governance Invariant):**
  - This state reflects the **locally asserted** policy configuration loaded at systemd unit start.
  - It does **not** constitute an externally authenticated, signed, or cryptographically timestamped remote threat feed.
  - Under Zero-WAN operating conditions, threat flags cannot automatically refresh from WAN sources without an explicit signed cryptographic grant from an authorized operator device (Pixel 11 Pro StrongBox).

---

## 6. Frozen Configuration & System State Hashes

All critical configuration and boundary artifacts have been recorded:

| Component | Path | SHA256 Digest |
| :--- | :--- | :--- |
| **Crypto Provider Conf** | `mcp_layer/crypto_provider.conf` | `30db509798b601fe87e922786b8c824b2d8fb1fc1b2e3a3d568c84a15941ecd1` |
| **Membrane Health Rego**| `sentinel/policies/membrane_health.rego` | `e2e45401b3937bf63a195343ca792f4f4550684c53f78e6aff0f8b367d79d4fe` |
| **Threat Flags JSON** | `sentinel/policies/threat_flags.json` | `56290a21bebe13a4d9516befbdbc6dcd6ae04dd047e4fecc752f98039ac5f609` |
| **Official CBOM JSON** | `qf-audit-output/cbom.json` | `63d0362822309726724cf4371e7cd46e528ce533438f4d58aa21e5a86439d619` |
| **Pixel Authority Key** | `~/.config/quantumflex/devices/pixel-11-pro.pem` | `b3a2f18f97344b35cf4a3c15faa029fe55059c7744da0c67ab11bd42fb9902b7` |
| **Pixel Attestation** | `~/.config/quantumflex/devices/pixel-11-pro.attestation.json` | `a96ac8c5adcc260cf1d2e201c29eea83d70398c360712572bb15b3b8320fb149` |

---

## 7. Test Sweep Execution Receipt (54/54 Passing)

Execution command:
```bash
/home/quant/mycelium/venv/bin/pytest \
  tests/test_qfabv01_authority_boundary.py \
  tests/test_qfsv01_hardware_identity.py \
  tests/test_qfsv02_execution_isolation.py \
  tests/test_qfsv03_policy_membrane.py \
  tests/test_qf_isv01_integrated_security.py \
  tests/test_qfsov01_zero_wan.py \
  tests/test_qfrv01_partition_recovery.py \
  tests/test_qfeff01_resource_efficiency.py \
  tests/test_qf_audit_toxic.py \
  -v
```
**Receipt:** **54 passed in 23.13s** (0 failed, 0 errors, 0 skipped).

---

## 8. Milestone Verdict

**Status: COMPLETE & FROZEN (Reported Complete, Independent Review Pending)**  
Deliverables 1 through 8 are completed, preserved on disk, and registered in the QuantumFlex Proof Ledger.
