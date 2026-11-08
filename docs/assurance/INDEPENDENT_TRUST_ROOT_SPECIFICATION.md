# QuantumFlex Milestone 4: Independent Trust Root & Hardware-Backed Verification Specification

**Document Version:** 1.0.0  
**Date:** November 8, 2026  
**Audience:** Outside Reviewers, Grant Review Committees (NLnet Track A), Enterprise Buyers, Independent Cryptographic Auditors  
**Repository:** `https://github.com/rahshaun44-byte/mycelium`  
**Milestone Tag:** `v0.4.0-milestone4-hardware-trust`  
**Permanent Project Invariant:** *"No component may independently certify its own integrity without an independently verifiable trust anchor."*

---

## 1. Executive Summary & Problem Formulation

In distributed autonomous systems and edge AI runtimes, software tests and self-reported metrics are insufficient to guarantee security. An attacker with root or filesystem access to a repository can:
1. Modify mutation baselines to suppress detection of compromised policies.
2. Alter test assertions or evaluation scripts to report false 100% pass rates.
3. Replace cryptographic head hashes to disguise rewritten transaction and decision ledgers.
4. Tamper with compilation flags or substitute binaries without external detection.

**QuantumFlex Milestone 4** solves this vulnerability by anchoring system integrity outside the software codebase into **two heterogeneous physical hardware security modules**:
1. **Desktop / Witness Authority (Lenovo Yoga 7 2-in-1 14AKP10):** AMD Pluton TPM 2.0 (`/dev/tpmrm0`) with cryptographic state measurements sealed to Platform Configuration Register 0 (PCR 0), coupled with protected Ed25519 signing keys held outside the repository at `~/.config/quantumflex/keys/`.
2. **Edge Execution Node (Google Pixel 11 Pro):** Google Titan M3 dedicated discrete hardware security microprocessor (`ro.strongbox.model: Titan-M3`) executing Android 17 / API 37 StrongBox Keymaster (`KeyProperties.PURPOSE_SIGN` with `setIsStrongBoxBacked(true)`), enforcing ECDSA P-256 signatures on every audit checkpoint.

```
       PIXEL 11 PRO (Edge Node)                          YOGA 7 (Witness Authority)
  ┌──────────────────────────────────┐            ┌──────────────────────────────────┐
  │   On-Device Model Execution      │            │   FastAPI Sentinel Gateway       │
  │   FunctionGemma 270M (NPU/CPU)   │            │   Port 8080 / Tailscale Mesh     │
  └────────────────┬─────────────────┘            └────────────────┬─────────────────┘
                   │                                               │
                   ▼                                               ▼
  ┌──────────────────────────────────┐            ┌──────────────────────────────────┐
  │   Local SQLite Ledger (WAL)      │            │   Independent Witness Database   │
  │   SHA-256 Event Chain            │            │   SQLite / Persistent Ledger     │
  └────────────────┬─────────────────┘            └────────────────┬─────────────────┘
                   │                                               │
                   ▼                                               ▼
  ┌──────────────────────────────────┐   Encrypted Checkpoint      │
  │   Google Titan M3 StrongBox      │────────────────────────────►│   AMD Pluton TPM 2.0 (PCR 0)
  │   Hardware ECDSA P-256 Key       │   Canonical QF-CHECKPOINT   │   Ed25519 Witness Anchor
  └──────────────────────────────────┘                             └────────────────┬─────────────────┘
                                                                                    │
                                                                                    ▼
                                                                  ┌──────────────────────────────────┐
                                                                  │   Cross-Device Trust Agreement   │
                                                                  │   Signed Build Attestation       │
                                                                  └──────────────────────────────────┘
```

---

## 2. Hardware Trust Roots Specification

### 2.1 Edge Node: Titan M3 StrongBox (Google Pixel 11 Pro)
- **Device Hardware:** Google Pixel 11 Pro (Serial: `65290DLKX002JD`, Board/Device: `grizzly`, SoC: Google Tensor G6, CPU: 7-core ARMv9.2-A [1x Cortex-X925 + 6x Cortex-A725], GPU: Imagination PowerVR B-Series, NPU: Google Tensor G6 Edge TPU Tachyon v6).
- **Operating System:** Android 17 (API Level 37), Build `CD1A.261005.003`, Kernel `6.12.69-android16-6-g70777328ed0e-ab16108597-4k`.
- **Hardware Security Module:** Google Titan M3 discrete cryptographic microprocessor (`ro.strongbox.model: Titan-M3`).
- **Key Characteristics:**
  - Algorithm: ECDSA with curve `secp256r1` (NIST P-256) and SHA-256 digest.
  - Storage: Isolated hardware secure element physically separated from the application processor.
  - Purposive Restriction: `KeyProperties.PURPOSE_SIGN`, non-exportable private key.
  - Hardware Key Attestation: Public key exported to PEM format at `~/.config/quantumflex/devices/pixel-11-pro.pem`.
- **Canonical Checkpoint Message Specification:**
  Every checkpoint submitted by the edge device must adhere strictly to the canonical multi-line format:
  ```text
  QF-CHECKPOINT-v1
  NODE_ID:{node_id}
  SEQUENCE:{sequence}
  TIMESTAMP:{timestamp}
  HEAD_HASH:{head_hash}
  ```

### 2.2 Witness Node: AMD Pluton TPM 2.0 (Lenovo Yoga 7)
- **Host Hardware:** Lenovo Yoga 7 2-in-1 14AKP10 (AMD Ryzen 7 8845HS with Radeon 780M, 8 cores / 16 threads, 16 GB LPDDR5x).
- **Hardware Security Module:** AMD Pluton Security Processor operating as TPM 2.0 interface (`/dev/tpmrm0`).
- **Cryptographic Measurement:**
  - Platform Configuration Register 0 (PCR 0): `0x8D368FFB2EEFE3F8DFC4DC332652E5505DC98A58112BF693B9EB3F3A3089D65D`.
  - Captures core firmware, BIOS, and early bootloader integrity.
- **Verification Authority Key:**
  - Algorithm: Ed25519 (RFC 8032) Edwards-curve Digital Signature Algorithm.
  - Public Key: `3214719279f7d6e4e5ea5f4575a893f72e25bdc03b7efa50217fa3bf5fcecbdf`.
  - Storage: External protected path `~/.config/quantumflex/keys/qf_release_ed25519.pem` with restricted file permissions (`chmod 600`), strictly excluded from git tracking.
- **Canonical Witness Receipt Specification:**
  Upon receipt and verification of an edge checkpoint, the witness node verifies against local ledger sequence continuity and signs a cryptographic receipt:
  ```text
  QF-WITNESS-RECEIPT-v1
  NODE_ID:{node_id}
  SEQUENCE:{sequence}
  HEAD_HASH:{head_hash}
  WITNESS_TIMESTAMP:{witness_timestamp}
  ```

---

## 3. Cryptographic Invariants & Enforcement Mechanism

### Invariant 1: Anti-Self-Certification
No software artifact, baseline configuration, or evidence manifest inside the repository may certify its own authenticity. Every baseline must be signed by an external private key whose public key is pinned and verified against an external revocation registry.

### Invariant 2: Mutation Ratchet Cryptographic Sealing
The mutation ratchet baseline (`sentinel/policies/mutation_baseline.attestation.json`) contains:
- `baseline_sha256`: SHA-256 digest of `sentinel/policies/mutation_baseline.json`.
- `engine_sha256`: SHA-256 digest of `scripts/ast_mutation_engine.py`.
- `policies`: Exact mapping of permitted surviving mutants per policy.
- `signature`: Ed25519 signature over canonical deterministic JSON bytes.

If any line in the AST mutation engine or baseline JSON is altered without re-authorization via `scripts/authorize_mutation_baseline.py` using the physical private key, the test suite aborts with exit code 2 and a fail-closed determination.

### Invariant 3: Anti-Rollback & Anti-Fork Enforcement
When the witness receives a checkpoint from an edge node:
1. `sequence < latest_sequence`: Rejects immediately with `HTTP 409 Conflict: UNKNOWN — EXTERNAL CHECKPOINT ROLLBACK DETECTED`.
2. `sequence == latest_sequence AND head_hash != latest_head`: Rejects immediately with `HTTP 409 Conflict: UNKNOWN — EXTERNAL CHECKPOINT FORK DETECTED`.

### Invariant 4: Dual-Hardware Revocation Registry
If a physical device is lost or compromised, or a release signing key is revoked, the entity is added to `~/.config/quantumflex/devices/revocations.json`:
```json
{
  "revoked_nodes": ["compromised-pixel-node"],
  "revoked_keys": ["3214719279f7d6e4e5ea5f4575a893f72e25bdc03b7efa50217fa3bf5fcecbdf"]
}
```
All verification gates (`mutation_ratchet.py`, `verify_cross_device_trust.py`, `api_node/main.py`) evaluate revocation status first. Any matching identity fails closed immediately (`NODE_REVOKED` or `REVOKED_SIGNER`).

---

## 4. Verification and Invalidation Challenge Protocol

For independent third-party reviewers, the following 5 challenge protocols prove hardware-anchored trust:

### Challenge 1: Cross-Device Trust Verification
```bash
python3 scripts/audit/verify_cross_device_trust.py --witness-url http://127.0.0.1:8080 --node-id pixel-11-pro
```
*Expected Result:*
- `PASS [2/4]: Pixel Titan M3 StrongBox Signature: VERIFIED`
- `PASS [3/4]: Yoga 7 Independent Witness Signature: VERIFIED`
- `DETERMINATION: FULL CROSS-DEVICE TRUST AGREEMENT CONFIRMED` (Exit code 0).

### Challenge 2: Working-Tree Tamper Invalidation
Attempt to tamper with a policy tolerance in `sentinel/policies/mutation_baseline.json` or alter a calculation in `scripts/ast_mutation_engine.py`:
```bash
sed -i 's/"max_survived": 0/"max_survived": 5/' sentinel/policies/mutation_baseline.json
python3 scripts/mutation_ratchet.py
```
*Expected Result:*
- `BASELINE_INTEGRITY_VIOLATION: mutation_baseline.json digest does not match authorized attestation`
- Exit code 2 (Fail-Closed).

### Challenge 3: Checkpoint Replay & Rollback Invalidation
Attempt to submit an earlier sequence checkpoint to the witness API:
```bash
curl -X POST http://127.0.0.1:8080/api/v1/audit/checkpoint \
  -H "Content-Type: application/json" \
  -d '{"node_id":"pixel-11-pro","sequence":100,"timestamp":1794100000,"head_hash":"abc","signature_der_hex":"00"}'
```
*Expected Result:*
- `HTTP 409 Conflict: UNKNOWN — EXTERNAL CHECKPOINT ROLLBACK DETECTED`.

### Challenge 4: Hardware TPM PCR0 Measurement Capture
```bash
/home/quant/.local/bin/tpm2_pcrread sha256:0
```
*Expected Result:*
- Live reading returns `0x8D368FFB2EEFE3F8DFC4DC332652E5505DC98A58112BF693B9EB3F3A3089D65D`, matching `docs/assurance/SECURITY_ATTESTATION_BUILD.json`.

### Challenge 5: Dedicated Milestone 4 Integration Suite
```bash
/home/quant/.venv/bin/pytest tests/test_milestone4_trust_roots.py -v
```
*Expected Result:*
- 9 passed in < 1 second.

