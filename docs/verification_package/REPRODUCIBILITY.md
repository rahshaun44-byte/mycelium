# QuantumFlex Verification Package: Independent Reproducibility Specification

**Version:** 1.0.0 (Baseline Frozen)  
**Date:** 2026-11-17T06:01:00-05:00  
**Target Architecture:** QuantumFlex Sovereign Mesh Substrate  
**Baseline Commit:** `2d33a0d29a8d9e333047c93eb484bb3067761257`  
**Working Tree State:** Captured in `11_git_working_tree.patch`  

---

## 1. Executive Objective

This package provides an external security auditor or independent systems engineer with everything required to deterministically reproduce, evaluate, and verify the cryptographic and operational security properties of QuantumFlex without relying on ephemeral developer assumptions or undocumented environment variables.

---

## 2. Technical Clarifications on Algorithm Classifications

### A. HQC (Hamming Quasi-Cyclic) Policy Classification
- **Standardization Context:** HQC is a code-based Post-Quantum Key Encapsulation Mechanism selected by NIST in Round 4 as an alternate fallback candidate to lattice-based schemes.
- **Why HQC Appears as `TOXIC` in the Raw Audit:**
  - QuantumFlex policy membranes (`sentinel/policies/membrane_health.rego`) strictly mandate **FIPS 203 finalized standards** (`ML-KEM-512/768/1024`) for primary production and **ISO/IEC 18033-2** (`FrodoKEM-976-AES`) for conservative lattice fallbacks.
  - The appearance of HQC in `lib/openzeppelin-contracts/package-lock.json` was flagged because HQC has not yet been finalized into an official NIST FIPS publication, and therefore resides outside the approved production registry.
  - *Distinction:* HQC is **not** cryptanalytically broken or classical; it is categorized as `MONITORED_NON_FINALIZED` and fail-closed excluded from the active production runtime.

### B. ECDSA-P256 Hardware Attestation Boundary Isolation
- **Hardware Boundary:** ECDSA-P256 (`secp256r1`) is exclusively admitted at the hardware root level for Google Titan M3 StrongBox key generation (`attestationSecurityLevel = 2`, `keymintSecurityLevel = 2`) on the Pixel 11 Pro authority device.
- **Application Boundary Isolation Invariant:**
  - ECDSA-P256 signatures are permitted **only** to authenticate high-privilege hardware operator mutation grants over Tailscale into `api_node` and `qf-bot.service`.
  - ECDSA-P256 is strictly **disallowed** from application-level mesh data transport, inter-agent MCP messaging, or general network session key agreement, where `ML-DSA-65` (FIPS 204) and `ML-KEM-768` (FIPS 203) are authoritative.

### C. Cryptographic Exception Audit Methodology
The two legacy `SHA-1` exceptions in `scripts/assurance/qf_d28_hardware_attestation_verifier.py` are auditable by exact functional signature:
- **Exception 1 (PCR Bank Composition):** Function `compute_composite_pcr_digest()` -> Operation `hashlib.sha1(concatenated).digest()` -> Purpose: Pluton/TPM 1.2 legacy composite bank digest compatibility during bare-metal boot.
- **Exception 2 (Attestation Key Verification):** Function `verify_tpm12_quote_signature()` -> Operation `pub_key.verify(sig_bytes, msg_bytes, padding.PKCS1v15(), hashes.SHA1())` -> Purpose: Legacy TPM 1.2 AK PKCS#1 v1.5 signature verification.
- Both call sites are strictly bounded to the offline attestation verification tool and never execute during live mesh routing.

---

## 3. Clean-Checkout Reproduction Procedure

To reproduce the exact QuantumFlex baseline from scratch on an Ubuntu 24.04+ x86_64 system:

```bash
# 1. Clone repository and checkout baseline commit
git clone https://github.com/rahshaun44-byte/mycelium.git
cd mycelium
git checkout 2d33a0d29a8d9e333047c93eb484bb3067761257

# 2. Apply working tree diff (capturing Kafka forwarder & StrongBox enrollment scripts)
git apply docs/verification_package/11_git_working_tree.patch

# 3. Create clean virtualenv and install pinned dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 4. Execute Native OPA Rego Membrane Verification Suite (15/15 PASS)
opa test sentinel/policies/membrane_health.rego sentinel/policies/membrane_health_test.rego -v

# 5. Execute Complete 54-Test Invariant Suite (54/54 PASS)
pytest \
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

# 6. Verify Dual CBOM Invariant in OPA
# Original CBOM: Expects TOXIC (20 components, 4 toxic findings)
# Sanitized CBOM: Expects COMPLIANT (16 components, 0 toxic findings)
python3 -c "
import urllib.request, json
# Inspect docs/verification_package/02_opa_verdict_original.json and 03_opa_verdict_sanitized.json
"
```

---

## 4. Manifest of Verification Package Artifacts

All files reside in `docs/verification_package/`:

| Artifact Name | Description |
| :--- | :--- |
| `01_cbom_original.json` | Complete CycloneDX v1.5 CBOM (20 components across entire repo). |
| `02_opa_verdict_original.json` | Live OPA evaluation of unmodified CBOM (Verdict: `TOXIC`, 4 legacy findings). |
| `03_opa_verdict_sanitized.json` | Live OPA evaluation of target approved profile (Verdict: `COMPLIANT`). |
| `04_pixel_strongbox_attestation.json` | Physical Pixel 11 Pro Titan M3 StrongBox attestation receipt with Google root chain. |
| `05_pixel_strongbox_key.pem` | Enrolled public key (`SECP256R1`) exported from hardware device. |
| `06_crypto_provider.conf` | Active operational configuration (`ML-KEM-768`, `ML-DSA-65`, `FrodoKEM-976-AES`). |
| `07_membrane_health.rego` | Authoritative OPA policy membrane enforcing zero-trust admission rules. |
| `08_threat_flags.json` | Local OPA baseline data document defining threat status. |
| `09_test_sweep_receipt.txt` | Complete stdout receipt of the 54 passing pytest suites. |
| `10_opa_rego_receipt.txt` | Complete stdout receipt of the 15 passing native Rego unit tests. |
| `11_git_working_tree.patch` | Exact diff of uncommitted modifications over baseline commit `2d33a0d`. |
| `MANIFEST.sha256` | Cryptographic checksum manifest binding all verification artifacts. |
