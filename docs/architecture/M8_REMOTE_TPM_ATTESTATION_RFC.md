# RFC: Milestone M8 — Standalone Remote TPM 2.0 Hardware Attestation

**Status**: Deferred / Design RFC (Core codebase is feature-frozen pending external M7 reproduction)  
**Normative Reference**: [Trusted Computing Group (TCG) TPM 2.0 Library Specification](https://trustedcomputinggroup.org/resource/tpm-library-specification/)  
**Architectural Constraint**: Implemented as a **separate verification component** outside `formal/QuantumFlex_Core_v2.fst` so remote attestation complexity never compromises the simplicity or proof stability of the formally verified decision core.

---

## 1. Motivation & Boundary Separation

Milestone M7 established a clear distinction between:
- **Local Hardware Anchoring (Implemented & Verified)**: Local reads of TPM 2.0 PCR 12 and NVRAM `0x1c00010` via `/dev/tpmrm0` (`sentinel/hardware/tpm_anchor.py`).
- **Remote Hardware Attestation (Scoped Here for M8)**: Cryptographic proof to an independent remote verifier that a node's boot chain, runtime binary provenance, and PCR state match policy—signed by a hardware-resident Attestation Key (AK) over a fresh verifier-issued challenge nonce.

---

## 2. Target Architecture

```text
QUANTUMFLEX NODE
  │
  ▼
TPM 2.0 Hardware (/dev/tpmrm0)
  │  (EK + Provisioned AK + PCR Bank SHA-256)
  ▼
TPM2_Quote(AK, qualifyingData = verifier_nonce, pcrSelect = [0, 7, 12])
  │
  ▼
Signed Attestation Bundle (TPMS_ATTEST + TPMT_SIGNATURE + Event Log + AK Pub/Cert)
  │
  ▼
Remote Attestation Verifier (Standalone Service)
  ├── 1. Nonce freshness & single-use replay check
  ├── 2. EK certificate chain & AK MakeCredential/ActivateCredential trust binding
  ├── 3. TPMS_ATTEST magic/type/signer/nonce & signature verification
  ├── 4. Event-log replay vs. quoted PCR digest equality
  └── 5. PCR policy evaluation against expected baseline
  │
  ├───────────────────────┐
  ▼ VALID                 ▼ INVALID (any failure)
ADMISSION               QUARANTINE / DENY (fail-closed)
(Feeds VerdictCompliant  (Feeds VerdictDegraded / VerdictToxic
 into Core v2 FSM)        into Core v2 FSM)
```

---

## 3. Core Component Requirements (TCG TPM 2.0 Aligned)

1. **Attestation Key (AK) Provisioning & Trust Establishment**:
   - Provision a restricted signing AK (`TPM2_Create` / `TPM2_EvictControl`) bound to the TPM's Endorsement Key (EK).
   - Verify EK certificate chain against manufacturer root/intermediate CAs where available, and bind AK public key to EK via `TPM2_MakeCredential` / `TPM2_ActivateCredential` during node enrollment.
2. **Fresh Nonce Challenge-Response & Replay Protection**:
   - Remote verifier issues a 256-bit cryptographically random nonce with a strict TTL (e.g., 30 seconds) and single-use consumption store.
   - Node passes the nonce in `qualifyingData` to `TPM2_Quote`; verifier rejects missing, expired, mismatched, or replayed nonces.
3. **Quote Structure & Signature Verification**:
   - Parse `TPMS_ATTEST` strictly: verify `TPM_GENERATED_VALUE` (`0xff544347`), `type == TPM_ST_ATTEST_QUOTE`, `extraData == nonce`, and `attested.quote.pcrDigest`.
   - Verify `TPMT_SIGNATURE` over `TPMS_ATTEST` using the enrolled AK public key.
4. **Event-Log Replay & PCR Policy Evaluation**:
   - Recompute expected SHA-256 PCR values from the measured boot / QuantumFlex checkpoint event log and assert exact equality with `pcrDigest` in the signed quote.
   - Evaluate resulting PCR values against an explicit, signed PCR allowlist policy.
5. **Fail-Closed Integration with Core v2**:
   - The remote verifier emits a signed policy verdict (`VerdictCompliant`, `VerdictDegraded`, or `VerdictToxic`) consumed by `QuantumFlex_Core_v2` without modifying any existing F\* theorem or C11 ABI.
   - Any parse error, unreachable verifier, invalid signature, stale nonce, or PCR mismatch fails closed to `QUARANTINE` or `COLLAPSED`.
6. **Testing Strategy**:
   - Deterministic CI matrix using `/usr/bin/swtpm` (virtual TPM 2.0 simulator) covering valid quotes, forged signatures, replayed nonces, PCR drift, and truncated event logs—clearly labeled as `swtpm`-tested alongside optional live-hardware smoke tests.
