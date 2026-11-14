# QF-GHOST-01 — Deterministic Anomaly Isolation & Recovery Specification

**Subsystem ID:** `QF-GHOST-01`  
**Status:** IMPLEMENTED & VERIFIED  
**Repository:** `rahshaun44-byte/mycelium`  

---

## 1. Purpose & Scientific Grounding

`QF-GHOST-01` ensures that suspicious, malformed, or unverified external inputs cannot contaminate trusted QuantumFlex components—including **A.T.H.E.N.A.**, **AMARA**, **PostgreSQL**, and the local host execution environment—and can never trigger financial settlement in `QuantumFlexUSDCSettler.sol`.

### Scientific & Cryptographic Corrections Enforced
1. **Landauer's Principle & Forensic Retention:** Landauer's Principle ($E \ge k_B T \ln 2$) describes the minimum thermodynamic cost of logically irreversible information erasure; it does not require retaining or routing malicious packets. `QF-GHOST-01` preserves selected forensic metadata and SHA-256 digests (`METADATA_AND_HASH_ONLY`) while zero-wiping and purging raw anomalous payloads immediately upon sandbox inspection, enforcing strict storage capacity and TTL retention limits.
2. **Post-Quantum Cryptography (ML-KEM vs. Classical X25519):** Classical `X25519` is elliptic-curve Diffie-Hellman, not post-quantum cryptography. `QF-ADMISSION-01` rejects standalone `X25519` as non-PQC and requires hybrid or pure PQC key establishment (`X25519MLKEM768`, `ML-KEM-768`, `ML-KEM-1024`, or `FrodoKEM-976+X25519`) attested directly by the trusted TLS terminator (`evidence_source == "trusted_tls_terminator"`), never from a cipher-suite string supplied by an incoming packet.

---

## 2. Subsystem Architecture

```text
                  EXTERNAL INPUT
                        |
                        v
              QF-INGRESS-01
              Boundary Adapter
                        |
                        v
                STRUCTURAL CHECK
              Size / Schema / Hash
                        |
                        v
                 OPA POLICY ENGINE
                quantum.admission
          + operating_constitution.wasm
                        |
               +--------+--------+
               |                 |
             VALID             ANOMALY
               |                 |
               v                 v
         TRUSTED MESH       QF-GHOST-01
               |            QUARANTINE
               |                 |
               |           Metadata Only
               |          (Raw Zero-Wiped)
               |                 |
               |           Hash + Evidence
               |                 |
               +--------+--------+
                        |
                        v
                 QF-EVIDENCE-01
               Append-only Ledger
                        |
                        v
                RECONCILIATION
                        |
                        v
               VERIFIED SYSTEM STATE
```

---

## 3. Implemented Components & Codebase Mapping

| Component | Implementation Artifact | Verification Coverage |
|---|---|---|
| **QF-INGRESS-01** | `scripts/qf_ghost_subsystem.py` (`AsyncIngressBoundaryAdapter`) | Async boundary inspection, Wasm constitution check, zero contamination routing |
| **QF-ADMISSION-01** | `sentinel/policies/qf_ghost_admission.rego` (`package quantum.admission`) & `sentinel/policies/qf_ghost_admission_test.rego` | 11/11 OPA Rego unit tests + fail-closed missing-OPA handling |
| **QF-GHOST-01** | `scripts/qf_ghost_subsystem.py` (`RootlessPodmanQuarantine`) | Rootless Podman `--network=none`, `--read-only`, `--cap-drop=ALL`, raw payload zero-wipe |
| **QF-EVIDENCE-01** | `sentinel/intelligence/ghost_evidence_engine.py` (`EvidenceLedger`) | SQLite WAL ledger with `BEFORE UPDATE` / `BEFORE DELETE` abort triggers & SHA-256 hash chain |
| **QF-RECOVERY-01** | `sentinel/intelligence/ghost_evidence_engine.py` (`QuarantineRecoveryController`) | Non-LLM Ed25519 signature verification + fresh structural/OPA validation |
| **QF-HOMEOSTASIS-01** | `sentinel/intelligence/ghost_evidence_engine.py` (`HomeostasisMonitor`) | Live CPU, RAM, disk, process count, quarantine byte cap, and TTL eviction |
| **QF-ASSURANCE-01** | `tests/test_qf_ghost_01_subsystem.py` | 9 end-to-end adversarial & regression test vectors |

---

## 4. Enforced Security Invariants

1. **No Unverified Input Reaches Trusted Components:** Every payload is structurally validated and evaluated against both `quantum.admission` and `operating_constitution.wasm` before reaching `trusted_mesh_inbox`.
2. **Zero Contamination of A.T.H.E.N.A. & AMARA:** Quarantined inputs are strictly isolated from cognitive memory, vector stores, and PostgreSQL tables.
3. **Zero Outbound Network in Ghost Node:** The Podman quarantine container runs with `--network=none` (loopback `lo` only).
4. **Strict Quarantine Capacity & Retention Limits:** `HomeostasisMonitor` enforces both byte capacity (`max_quarantine_bytes`), record count (`max_records`), and TTL expiration (`retention_ttl_seconds`), storing only `.metadata.json` receipts.
5. **Reproducible Evidence Ledger:** Every admission, quarantine, and recovery decision is recorded in `qf_evidence_ledger` with canonical JSON SHA-256 hash chaining from Genesis (`0000...0000`).
6. **Fail-Closed on Missing OPA:** If the OPA binary, Rego policy, or evaluation output is missing or malformed, `OPAAdmissionEvaluator` returns `allow: False, verdict: "DENY"`.
7. **Cryptographic Verification Outside the LLM:** Ed25519 detached signatures and SHA-256 digests are verified deterministically via Python `cryptography` and `hashlib` primitives.
8. **Controlled Recovery & Financial Separation:** `QuarantineRecoveryController` requires explicit operator authorization (`rahshaun_chambers` or `qf-operator-key`), verified Ed25519 signature, and fresh validation, and permanently blocks any target or flag referencing `QuantumFlexUSDCSettler.sol`.
