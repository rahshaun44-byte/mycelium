# Milestone M7: Independent Verification & Assurance Audit (Priorities 0–4)

**System**: QuantumFlex — A Formally Verified Security Decision Engine with Runtime Integrity and Hardware-Anchored Assurance  
**Audit Scope**: Feature-frozen assurance review of Formal Core v2 (`formal/QuantumFlex_Core_v2.fst`), KaRaMeL C11 extraction (`src/core/generated_v2/`), C11 reference (`src/core/verified_core_v2.c`), and Python FFI bridge (`pqc-immune-daemon/verified_core_bridge.py`).  
**Submission Boundary**: Zero modifications to the 7 pinned October 31, 2026 NLnet submission corpus files or the 15 QF-A5 provenance-sealed release artifacts.

---

## 1. Trusted Computing Base (TCB) & Assurance Boundaries

To avoid overstating what formal verification or differential testing establishes, QuantumFlex explicitly separates **deductive proof**, **empirical testing**, and **unverified TCB assumptions**:

| Layer | Assurance Mechanism | What It Establishes | What Remains in the TCB / Out of Scope |
| :--- | :--- | :--- | :--- |
| **Formal Model** (`QuantumFlex_Core_v2.fst`) | F\* 2026.09.27 + Z3 SMT (`0` admits, `0` axioms) | Deductive proof of Theorems 1–22 over the mathematical state-machine, authorization combinator, crypto policy, and wire-stream model. | F\* typechecker, Z3 SMT solver, and upstream cryptographic signature verification feeding `sig1_valid` / `sig2_valid`. |
| **Machine Extraction** (`QuantumFlex_Core_v2.c`) | KaRaMeL (`9abbb865...`) + manual correspondence audit | Translation of F\* Low\* subset to C11 compiled under `-std=c11 -Wall -Wextra -Werror -pedantic`. | KaRaMeL compiler, GCC C11 compiler/optimizer, libc, and CPU microarchitecture. |
| **Differential Testing** (`test_differential_v2.c`, `test_differential_v2.py`) | 260,638 invariant vectors + 60,083 cross-implementation vectors | **Empirical evidence of behavioral agreement across the tested inputs** between KaRaMeL C11, independent C11 reference, and Python bridge. | Testing cannot prove absence of undefined behavior or compiler miscompilation across all untested execution paths. |
| **FFI & ABI Boundary** (`check_abi_v2.c`, `test_m7_abi_and_provenance.py`) | Automated C11 `sizeof`/`offsetof` vs. Python `ctypes` parity check + Python enum bounds validation | Exact struct layout parity across all 8 FFI structs on host ABI; out-of-range enum tags rejected before entering C. | Python runtime (`ctypes` / `libffi`) and OS dynamic loader (`ld.so`). |
| **Binary Provenance** (`verified_core_bridge.py`) | Descriptor-bound `/proc/self/fd/<fd>` loading (`O_NOFOLLOW`) + Ed25519-signed manifest verification against external public trust anchor | Authenticity and TOCTOU-resistant integrity of `libquantumflex_core_v2.so` even under dual-file replacement (`.so` + manifest). | Confidentiality of the offline Ed25519 signing key and read-only protection of the public trust anchor on host. |

---

## 2. Audit Findings Discovered & Remediated During M7

| Finding ID | Audit Track | Description | Remediation & Regression Test |
| :--- | :--- | :--- | :--- |
| **M7-1** | Extraction Audit (Priority 2) | `src/core/verified_core_v2.c::qf_v2_ref_eval_wire_bounds` diverged from `QuantumFlex_Core_v2.fst` on invalid frame reason codes (`1..6` vs. `3`) and `max_sequence_id` comparison (`>` vs. `>=`), masked because M6 wire tests only exercised valid frames. | Aligned `verified_core_v2.c` to match F\* v2 exactly and added 500 boundary/invalid `wire_frame_meta` differential vectors to `tools/test_differential_v2.c`. |
| **M7-2** | Extraction Audit (Priority 2) | `qf_v2_ref_eval_wire_stream_step` checked anti-replay (`reason 8`) before in-reassembly continuity (`reason 9`), opposite to `QuantumFlex_Core_v2.fst`. | Reordered check in `verified_core_v2.c` to match F\* v2 and added an explicit in-reassembly mismatch precedence vector to `tools/test_differential_v2.c`. |
| **M7-3** | Extraction / ABI Audit (Priorities 2 & 3) | KaRaMeL emits `KRML_HOST_EXIT(253U)` on out-of-range `uint8_t` enum tags. Calling `step_fsm` or `eval_crypto_asset` from Python with an invalid integer would terminate the daemon process. | Added strict enum and `uint16_t` range validation in `VerifiedCoreV2Bridge` raising `ValueError` before FFI entry; verified in `test_m7_enum_bounds_validation_prevents_krml_abort`. |
| **M7-4** | Binary Provenance Audit (Priority 4) | Unsigned local `.sha256` pin (`libquantumflex_core_v2.so.sha256`) in the same writable workspace does not defend against dual-file replacement (`.so` + `.sha256`). | Added Ed25519-signed manifest verification (`ED25519_SIGNED_MANIFEST` mode) against a separately protected public trust anchor in `VerifiedCoreV2Bridge`, tested against dual-file replacement, rogue signers, missing anchors, and symlinks (`O_NOFOLLOW`). |

---

## 3. Priority 1: F\* Theorem & Assumption Audit (`formal/QuantumFlex_Core_v2.fst`)

- **Admits / Axioms / Escape Hatches**: `0` occurrences of `admit`, `assume`, `magic`, `unsafe`, `axiom`, or `--admit_smt_queries`.
- **Theorems Verified (22 total)**:
  - **FSM Safety (Theorems 1–5g)**: `StateCollapsed` absorbing sink; `StateQuarantine` never jumps directly to `StateActive` and never grants permission; `VerdictToxic` unconditionally collapses all 5 states (including `StateUninitialized`); `retries_out <= 3` unconditionally for all `uint16_t` inputs (`0..65535`).
  - **Authorization Combinator (Theorems 13–18)**: `CredTwoManAttestation` requires `sig1_valid`, `sig2_valid`, non-zero distinct signer IDs (`signer1_id <> signer2_id`), and `current_epoch <> 0 /\ attestation_epoch == current_epoch`; same-signer collision under `require_two_man` always evaluates to `CredNone`.
  - **Inductive Multi-Step Traces (Theorems 19–22)**: Structural induction over arbitrary-length `list trace_event` (`decreases events`) proving permanent terminal collapse, global retry bound `<= 3`, mandatory recovery+auth path from `Quarantine` to `Active`, and unauthenticated non-escalation.
  - **Crypto Policy & Wire Stream (Theorems 6–12)**: Revoked asset toxicity, PQC strict rejection of deprecated primitives, wire bounds enforcement, sequence rollover rejection (`seq_id >= 0xFFFFFFFE`), anti-replay/monotonicity (`reason 8`), and multi-chunk continuity (`reason 9`).
- **Explicit Modeling Assumptions**:
  1. `sig1_valid` and `sig2_valid` are boolean attestation inputs produced by an external cryptographic verifier; F\* verifies the authorization policy combinator, not Ed25519/ML-DSA math.
  2. Cold-start `StateUninitialized + VerdictCompliant -> StateActive` does not require an operator credential; operator/two-man attestation is enforced on exiting `StateRecovery`.

---

## 4. Priority 2: KaRaMeL Extraction Correspondence (`QuantumFlex_Core_v2.fst` -> `QuantumFlex_Core_v2.c`)

| Exported Symbol | F\* Source Lines | Extracted C11 Lines | Audit Result |
| :--- | :---: | :---: | :--- |
| `default_max_quarantine_retries` | L84 (`3us`) | L190 (`3U`) | Exact match (`uint16_t`) |
| `step_fsm` | L95–150 | L199–447 | Exact branch parity; `uint16_t` increment guarded by `retries < 3` (no overflow); `default:` aborts via `KRML_HOST_EXIT(253U)` (mitigated by M7-3). |
| `eval_auth_attestation` | L166–176 | L449–466 | Exact short-circuit ternary parity. |
| `step_fsm_attested` | L187–189 | L468–478 | Exact composition of `eval_auth_attestation` + `step_fsm`. |
| `eval_crypto_asset` | L523–532 | L533–554 | Exact revocation & level hierarchy parity. |
| `eval_wire_bounds` | L571–581 | L572–609 | Exact bounds & reason code (`3U`, `7U`) parity. |
| `eval_wire_stream_step` | L605–666 | L611–734 | Exact continuity (`9U`), anti-replay (`8U`), and `next_idx` (`chunk_idx + 1`, guarded by `chunk_idx < total_chunks <= 64`) parity. |

---

## 5. Priority 3 & 4 Automated Verification

Run the M7 ABI and Ed25519 provenance audit suite directly:

```bash
pytest tests/test_m7_abi_and_provenance.py -v
```

Completed follow-on M7 tracks (see [`docs/assurance/M7_TPM_AND_REPRODUCIBILITY_AUDIT.md`](M7_TPM_AND_REPRODUCIBILITY_AUDIT.md)):
- **Priority 5 (TPM / Hardware Attestation Audit)**: **COMPLETE** — Live TPM 2.0 (`MSFT Pluton.TPM.A`, Rev `1.59`) read-only verified; `VirtualTPMState` test boundaries and local-anchoring vs. remote-quote distinction documented (`Finding M7-5`).
- **Priority 6 (Clean-Room Reproducibility Audit)**: **COMPLETE** — Removed hardcoded `/home/quant/` fallback paths (`Finding M7-6`); verified all 9 gates under stripped `env -i` environment with bit-identical `libquantumflex_core_v2.so` SHA-256.
