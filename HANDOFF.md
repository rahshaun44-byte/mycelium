# QuantumFlex — Evaluator Technical Handoff

This document provides technical background, architectural design, Trusted Computing Base (TCB) boundaries, and unassisted clean-room reproduction instructions for evaluators reviewing the **NLnet Foundation NGI Assure / Core Application `2026-11-4af`** (`pqc-immune-daemon`).

---

## 1. Project Overview

**QuantumFlex** is a high-assurance security architecture combining formally verified security-state-machine logic, verified C extraction, runtime binary provenance, differential implementation testing, cryptographic authorization, and TPM-backed local hardware anchoring. Its `pqc-immune-daemon` supervisor monitors cryptographic health via Open Policy Agent (OPA) and delegates state transitions to the KaRaMeL-extracted C11 decision core.

### Key Architectural Layers

1. **Formal Mathematical Core (`formal/QuantumFlex_Core_v2.fst`)**:
   - Specified in F* 2026.09.27 with proofs discharged via Z3 SMT solver (`0` `admit()` calls, `0` axioms).
   - Deductively proves unconditional toxic collapse (Theorem 5), unconditional retry bound clamping `<= 3` (Theorem 5g), anti-replay sequence monotonicity (Theorems 10–12), explicit two-man authorization combinator semantics (Theorems 13–18), and inductive multi-step trace invariance (Theorems 19–22).

2. **Extracted C11 Shared Library (`src/core/generated_v2/`)**:
   - Machine-extracted via KaRaMeL into C11.
   - Built under strict C11 flags (`-Wall -Wextra -Werror -pedantic -std=c11 -Wl,-z,relro,-z,now`).
   - Verified via descriptor-bound loading (`/proc/self/fd/<fd>`) against either an Ed25519-signed manifest (production trust anchor mode) or a local SHA-256 pin (`libquantumflex_core_v2.so.sha256`).

3. **Pure C Reference Implementation (`src/core/verified_core_v2.c`, `include/quantum-flex/verified_core_v2.h`)**:
   - Independent pure C reference implementation.
   - Tested across 60,083 differential vectors against KaRaMeL C11 with zero divergence, providing empirical evidence of behavioral agreement across the tested inputs.

4. **Python Bridge & Circuit Breaker (`pqc-immune-daemon/verified_core_bridge.py`, `immune_daemon.py`)**:
   - Opens the shared library with `O_RDONLY | O_NOFOLLOW | O_CLOEXEC`, verifies SHA-256 directly on the open file descriptor, and loads `/proc/self/fd/<fd>` via `ctypes.CDLL` to prevent TOCTOU swapping.
   - Supports Ed25519-signed manifest verification (`ED25519_SIGNED_MANIFEST`) against an externally protected public trust anchor to defeat dual-file replacement (`.so` + hash file).
   - Validates C11 ABI constants, enforces Python-side enum bounds before FFI entry, and executes a 4-point Power-On Self-Test (POST). Fails closed (`VerifiedCoreIntegrityError`) with zero unverified Python fallback.

5. **Open Policy Agent (OPA) Rego Membrane (`pqc-immune-daemon/membrane_health.rego`)**:
   - Single source of truth for fallback chains, recovery parameters, and algorithm health verdicts.
   - Covered by 132 automated policy unit tests across the daemon and sentinel suites.

---

## 2. Trusted Computing Base (TCB) & Assurance Boundaries

- **What F\* + Z3 proves**: Deductive invariants over the formal specification (`QuantumFlex_Core_v2.fst`), modulo soundness of the F\* typechecker and Z3 SMT solver. Upstream cryptographic signature checks (`sig1_valid`, `sig2_valid`) are modeled as boolean inputs.
- **What differential testing establishes**: The 260,638 invariant vectors and 60,083 cross-implementation differential vectors provide **empirical evidence of behavioral agreement across the tested inputs**. Testing does not prove absence of compiler miscompilation or untested undefined behavior in GCC, libc, the Linux kernel/loader, Python/`ctypes`, or CPU hardware.
- **ABI parity qualification**: `tools/check_abi_v2.c` + `tests/test_m7_abi_and_provenance.py` establish `sizeof`/`offsetof` layout agreement for the 8 exported structs on the host ABI; they do not automatically prove every possible FFI interaction safe.
- **Hardware anchoring vs. remote attestation**: Current hardware integration demonstrates **TPM-backed local hardware anchoring** (live TPM 2.0 NVRAM `0x1c00010` and PCR 12 reads). Remote EK/AK-certified TPM 2.0 Quote attestation is intentionally deferred to a standalone future component ([`docs/architecture/M8_REMOTE_TPM_ATTESTATION_RFC.md`](docs/architecture/M8_REMOTE_TPM_ATTESTATION_RFC.md)).
- **Reproducibility scope**: `env -i` bit-identical rebuilding is demonstrated on one reference Linux x86_64 host; cross-platform reproducibility requires running [`Dockerfile.repro`](Dockerfile.repro) or [`docs/assurance/EXTERNAL_REPRODUCTION_GUIDE.md`](docs/assurance/EXTERNAL_REPRODUCTION_GUIDE.md) on an independent machine or VM.
- **Full Audit Reports**: See [`docs/assurance/M7_ASSURANCE_AUDIT.md`](docs/assurance/M7_ASSURANCE_AUDIT.md) and [`docs/assurance/M7_TPM_AND_REPRODUCIBILITY_AUDIT.md`](docs/assurance/M7_TPM_AND_REPRODUCIBILITY_AUDIT.md).

---

## 3. Independent Reproduction Steps

### System Prerequisites
- Linux x86_64
- GCC (C11 support)
- Python 3.10+ (with `pytest` and `cryptography`)
- OPA (`opa` CLI)
- F* 2026.09.27 & KaRaMeL (optional for re-extracting; pre-extracted C11 sources are included)

### Step 1: Run the Unified 9-Gate Verification Runner
```bash
./scripts/verify_all.sh
```

### Step 2: Run the M6 Differential & M7 ABI/Provenance Suites
```bash
pytest tests/test_differential_v2.py tests/test_m7_abi_and_provenance.py -v
./scripts/build_differential_v2.sh
```

### Step 3: Run the Daemon & OPA Verification Suites
```bash
pytest pqc-immune-daemon/test_immune_daemon.py -v
opa test pqc-immune-daemon/
```

---

## 4. Evidence Boundary & Submission Integrity

To preserve the exact state submitted to NLnet on October 31, 2026:

1. **Submission Corpus**: The 7 submitted files and 15 QF-A5 provenance-sealed release artifacts remain pinned and unmodified.
2. **Evidence Dossier**:
   - [`docs/nlnet_evidence/SUBMITTED_BASELINE.md`](docs/nlnet_evidence/SUBMITTED_BASELINE.md): Original submitted commit, SHA-256 hashes, Merkle root, and proposal metadata.
   - [`docs/nlnet_evidence/CURRENT_VERIFICATION.md`](docs/nlnet_evidence/CURRENT_VERIFICATION.md): Verification output and toolchain versions.
   - [`docs/nlnet_evidence/POST_SUBMISSION_CHANGES.md`](docs/nlnet_evidence/POST_SUBMISSION_CHANGES.md): Audit trail of versioned post-submission enhancements.
   - [`docs/assurance/M7_ASSURANCE_AUDIT.md`](docs/assurance/M7_ASSURANCE_AUDIT.md): M7 Independent Assurance Audit report.
