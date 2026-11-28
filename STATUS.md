# QuantumFlex: Evaluator Status & External Verification Dashboard

> **QuantumFlex** is a high-assurance security architecture combining formally verified security-state-machine logic, verified C extraction, runtime binary provenance, differential implementation testing, cryptographic authorization, and TPM-backed local hardware anchoring.

**Grant Reference**: NLnet Foundation NGI Assure / Core Application `2026-11-4af` (`pqc-immune-daemon`)  
**Repository**: [rahshaun44-byte/mycelium](https://github.com/rahshaun44-byte/mycelium)  
**Submission Pinned Commit**: `4af5302f741d401362e6eebfd69cf36fc8328c38` (2026-10-31T04:22:27Z)  
**Verification Baseline**: Feature-frozen for external scrutiny. All 9 gates pass under a stripped environment (`env -i`); M7 Independent Assurance Review (Priorities 0–6) complete.

---

## 1. Quick Verification Command (One-Step Reproduction)

An evaluator can independently execute the full 9-gate verification suite from repository root (see [`docs/assurance/EXTERNAL_REPRODUCTION_GUIDE.md`](docs/assurance/EXTERNAL_REPRODUCTION_GUIDE.md) and [`Dockerfile.repro`](Dockerfile.repro) for clean-room setup):

```bash
env -i HOME="${HOME}" PATH="${HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin" ./scripts/verify_all.sh
```

This script verifies:
1. **QF-A5 Release Provenance Seal**: All 15 release artifacts verified against `release/release_signing_key.pub`.
2. **NLnet Submitted Corpus Drift Guard**: All 7 submitted baseline files match their October 31 SHA-256 hashes bit-for-bit.
3. **Formal Core v1 (QF-A3/A4)**: F\* 2026.09 + KaRaMeL C11 + 10,670 differential test vectors.
4. **Formal Core v2 (M2–M5 Hardened)**: F\* 2026.09 + Z3 deductive proofs (`0` admits, `0` axioms) + KaRaMeL C11 + 260,638 empirical invariant/trace vectors.
5. **M6/M7 Differential, ABI & Provenance Suite**: 60,083 empirical cross-implementation vectors (0 divergence) + C11/`ctypes` layout parity across all 8 exported structs + Ed25519 trust-anchor adversarial matrix.
6. **pqc-immune-daemon Invariants**: 19 pytest security tests including descriptor-bound verified core bridge and attested recovery.
7. **Open Policy Agent (OPA) Rego Suites**: 132 automated policy unit tests (15 daemon + 117 sentinel).
8. **Runtime Admission & Anti-TOCTOU**: 18 adversarial tests for descriptor-bound loading and fail-closed security.
9. **Offline Research Dossier Verifier**: 7 assurance checks executed offline.

> **Assurance Boundaries & Qualifications**:
> - **Formal vs. Empirical**: F\* + Z3 deductively proves invariants over the formal specification (`0` admits, `0` axioms). Differential and invariant vectors provide **empirical evidence of behavioral agreement across the tested inputs**—testing cannot rule out compiler bugs or untested undefined behavior.
> - **ABI Parity**: `check_abi_v2` establishes `sizeof`/`offsetof` agreement for the 8 exported structs on the host ABI; it does not automatically prove every possible FFI interaction safe.
> - **Hardware Scope**: Current hardware integration demonstrates **TPM-backed local hardware anchoring** (live TPM 2.0 NVRAM `0x1c00010` & PCR 12 reads), not remote EK/AK-certified TPM Quote attestation (scoped separately in [`docs/architecture/M8_REMOTE_TPM_ATTESTATION_RFC.md`](docs/architecture/M8_REMOTE_TPM_ATTESTATION_RFC.md)).
> - **Reproducibility Scope**: Bit-identical rebuilding of `libquantumflex_core_v2.so` under `env -i` has been demonstrated on one reference Linux x86_64 host; cross-platform reproducibility requires running [`Dockerfile.repro`](Dockerfile.repro) or [`EXTERNAL_REPRODUCTION_GUIDE.md`](docs/assurance/EXTERNAL_REPRODUCTION_GUIDE.md) on an independent machine or VM.

---

## 2. Milestone Execution Status

| Milestone | Deliverable | Status | Verification Evidence |
| :--- | :--- | :---: | :--- |
| **M1: Submission Baseline** | Oct 31 Corpus Preservation | **VERIFIED** | [`docs/nlnet_evidence/SUBMITTED_BASELINE.md`](docs/nlnet_evidence/SUBMITTED_BASELINE.md) |
| **M2: Hardened Invariants** | Unconditional Toxic Collapse & Bound `<= 3` | **VERIFIED** | [`formal/QuantumFlex_Core_v2.fst`](formal/QuantumFlex_Core_v2.fst) (Theorems 5, 5g, 10–12) |
| **M3: Explicit Authorization** | Attested State Transitions & Anti-Collision | **VERIFIED** | [`formal/QuantumFlex_Core_v2.fst`](formal/QuantumFlex_Core_v2.fst) (Theorems 13–18) |
| **M4: Multi-Step Inductive Trace** | Permanent Terminal Collapse & Recovery Invariants | **VERIFIED** | [`formal/QuantumFlex_Core_v2.fst`](formal/QuantumFlex_Core_v2.fst) (Theorems 19–22) |
| **M5: KaRaMeL C11 Bridge** | Fail-Closed ctypes Bridge (`O_NOFOLLOW`, Ed25519 Trust Anchor) | **VERIFIED** | [`pqc-immune-daemon/verified_core_bridge.py`](pqc-immune-daemon/verified_core_bridge.py) |
| **M6: 4-Way Differential Testing** | F\* vs C11 Ref vs KaRaMeL C11 vs Python | **VERIFIED** | [`tests/test_differential_v2.py`](tests/test_differential_v2.py) (60,083 vectors) |
| **M7: Independent Assurance Review** | TCB Boundary, F\* & Extraction Audit, ABI Parity, Ed25519 Trust Anchor, TPM & Clean-Room Audit | **VERIFIED (P0–P6)** | [`docs/assurance/M7_ASSURANCE_AUDIT.md`](docs/assurance/M7_ASSURANCE_AUDIT.md) & [`docs/assurance/M7_TPM_AND_REPRODUCIBILITY_AUDIT.md`](docs/assurance/M7_TPM_AND_REPRODUCIBILITY_AUDIT.md) |
| **M8: Remote TPM 2.0 Attestation** | Standalone TCG TPM 2.0 Quote Verifier (Deferred / Feature-Frozen) | **RFC SCOPED** | [`docs/architecture/M8_REMOTE_TPM_ATTESTATION_RFC.md`](docs/architecture/M8_REMOTE_TPM_ATTESTATION_RFC.md) |

---

## 3. Documentation Navigation

- **External Clean-Room Reproduction Guide**: [`docs/assurance/EXTERNAL_REPRODUCTION_GUIDE.md`](docs/assurance/EXTERNAL_REPRODUCTION_GUIDE.md) & [`Dockerfile.repro`](Dockerfile.repro)
- **Evaluator Handoff & TCB Boundaries**: [`HANDOFF.md`](HANDOFF.md)
- **M7 Assurance Audit (F\*, Extraction, ABI, Provenance)**: [`docs/assurance/M7_ASSURANCE_AUDIT.md`](docs/assurance/M7_ASSURANCE_AUDIT.md)
- **M7 TPM & Clean-Room Reproducibility Audit**: [`docs/assurance/M7_TPM_AND_REPRODUCIBILITY_AUDIT.md`](docs/assurance/M7_TPM_AND_REPRODUCIBILITY_AUDIT.md)
- **M8 Remote TPM 2.0 Attestation RFC (Deferred)**: [`docs/architecture/M8_REMOTE_TPM_ATTESTATION_RFC.md`](docs/architecture/M8_REMOTE_TPM_ATTESTATION_RFC.md)
- **Submitted Baseline Hashes & Merkle Root**: [`docs/nlnet_evidence/SUBMITTED_BASELINE.md`](docs/nlnet_evidence/SUBMITTED_BASELINE.md)
- **Current Verification Results & Toolchain Versions**: [`docs/nlnet_evidence/CURRENT_VERIFICATION.md`](docs/nlnet_evidence/CURRENT_VERIFICATION.md)
- **Post-Submission Changes Audit Trail**: [`docs/nlnet_evidence/POST_SUBMISSION_CHANGES.md`](docs/nlnet_evidence/POST_SUBMISSION_CHANGES.md)
- **Daemon Implementation Guide**: [`pqc-immune-daemon/PROJECT_HANDOFF.md`](pqc-immune-daemon/PROJECT_HANDOFF.md)
- **Formal Specification v2**: [`formal/QuantumFlex_Core_v2.fst`](formal/QuantumFlex_Core_v2.fst)
