# Flint PQC: Final System Architecture & Implementation Specification

**Document Identifier:** `FLINT-ARCH-2026-V1-RATIFIED`  
**Classification:** Standalone Public Cryptographic Testing System  
**Strategic Boundary Rule:** `D-01 / D-02 Architecture Firewall` (Strict Sovereign Separation)  
**Primary Development OS:** **Ubuntu 24.04 LTS**  
**Primary CI/CD Platform:** **CircleCI**  
**Public Repository:** `flint-pqc`  
**Licensing:** Apache-2.0  
**Status:** **RATIFIED**  
**Effective Date:** `2026-11-09`  

---

## 1. Foundational Separation Invariants

```text
FLINT-INVARIANT-001 (Architectural Firewall):
Flint PQC is an independent, public cryptographic testing product.
It shall NOT be built inside Mycelium, shall NOT be deployed as an operational 
service on the QuantumFlex home cluster, and shall NOT introduce dependencies 
into the private sovereign mesh.

QuantumFlex remains the private hardware-anchored governance substrate.
Flint PQC remains the public, reproducible post-quantum testing authority.

FLINT-INVARIANT-002 (Independent Reproducibility):
Flint PQC must be able to demonstrate its correctness, detect its own failures, 
and reproduce its findings on a machine that has never had access to QuantumFlex.
```

### Strategic Epistemic Boundaries:
1. **Zero Home-System Bloat:** No new background daemons, databases, or listeners added to `quant-yoga`, `pixel-11-pro-1`, or `qfx-pavilion`.
2. **Uncompromising Public Credibility:** Flint's credibility stems entirely from independently reproducible mathematical and empirical evidence, not claims about the creator's private infrastructure.
3. **PQC Audit Authority:** Public findings (KAT, differential, negative, and bare-metal timing) establish verifiable authority as an independent post-quantum testing lab.

---

## 2. Final Stack Specification

| Layer | Standard | Decision & Operational Rationale |
| :--- | :--- | :--- |
| **Development OS** | **Ubuntu 24.04 LTS** | Long-term maintenance, stable toolchains, matches recovery baseline ISO. |
| **CI/CD Platform** | **CircleCI** | Native container executors, reproducible Linux environments. |
| **Repository** | `flint-pqc` | Clean, public standalone repository with zero Mycelium history. |
| **Core Implementation** | **Rust stable** | Memory-safe, zero-cost abstractions, deterministic CLI harness. |
| **JavaScript Adapter** | **TypeScript + Node.js LTS** | Evaluates `@noble/post-quantum` browser/runtime semantics. |
| **Go Adapter** | **Go 1.26+** | Evaluates `crypto/mldsa` and `golang.org/x/crypto`. |
| **Reference Implementation** | **OpenSSL 3.5+** | Differential reference (not sole infallible oracle). |
| **Test Protocol** | **Crucible JSONL** | Line-delimited JSON over stdio for crash/panic isolation. |
| **Negative Testing** | **Rust-based harness** | Evaluates truncated, malformed, non-canonical inputs & Bernstein bug classes. |
| **Timing Analysis** | **dudect on Bare Metal** | Cycle-accurate Welch's t-test ($|t| < 4.5$), isolated in Environment C. |
| **Secret Scanning** | **Gitleaks** | Automated pre-commit and CI boundary scanning. |
| **SBOM** | **CycloneDX v1.5** | Cryptographic and software bill of materials generation. |
| **Release Signing** | **Sigstore Cosign** | OIDC-backed detached cryptographic release signatures. |
| **Licensing** | **Apache-2.0** | Open-source permissive license with patent grant. |
| **Home Cluster Access** | **NONE** | Strict firewall: No Tailscale, no SSH keys, no internal APIs. |

---

## 3. The Five Technical Corrections (Codified)

### Correction A: Separate the Reference Oracle from the Target
OpenSSL 3.5+ is **not** treated as an infallible single source of truth. Flint PQC relies on tripartite evidence:
1. **NIST ACVP / FIPS 203 & FIPS 204 Vectors:** Canonical mathematical vectors.
2. **OpenSSL 3.5+ Differential Reference:** Independent reference implementation.
3. **Cross-Implementation Comparisons:** Multi-way verification across RustCrypto, Noble, Libcrux, and Go.

> **Principle:** A discrepancy between a target and OpenSSL produces a **finding**, not an automatic declaration that either the target or OpenSSL is defective.

### Correction B: Do Not Run dudect as an Ordinary CircleCI Gate
CircleCI and cloud virtualized runners introduce non-deterministic CPU scheduling, hypervisor preemption, frequency scaling governors, and shared-resource contention that invalidate statistical timing analysis.
- **CircleCI (Environment B):** Dedicated strictly to deterministic algorithmic correctness, KAT vectors, negative input rejection, and differential equivalence.
- **Bare-Metal Lab (Environment C):** Dedicated physical bare-metal hardware with locked CPU frequencies for `dudect` constant-time measurement.
- **Rule:** A passing `dudect` run indicates absence of observable timing leakage under measured conditions; it must **never** be represented as absolute mathematical proof of constant-time execution.

### Correction C: Pin Every Dependency
To ensure repeatable verification and prevent silent drift as PQC libraries rapidly evolve:
- Exact Rust crate versions in `Cargo.lock` (`--locked`).
- Exact npm package versions in `package-lock.json` (`npm ci`).
- Exact Go toolchain and module versions in `go.mod` / `go.sum`.
- OpenSSL version pinning (`libcrypto >= 3.5.0`).
- Pinned container image digests in CI workflows.
- Reproducible build metadata.

### Correction D: Separate Vulnerability Discovery from Publication
All findings are classified under a 3-tier truth model:

| Classification | Definition & Operational Gate |
| :--- | :--- |
| **`SUPPORTED`** | Automated differential or negative test evidence indicates a discrepancy or potential defect. |
| **`REPRODUCED`** | Independent manual reproduction completed with minimal standalone reproduction script. |
| **`VERIFIED`** | Technical impact, exploitability bounds, and affected code paths independently confirmed. |

*Coordinated Disclosure Policy:* Suspected vulnerabilities remain strictly private under a 90-day embargo (or upstream's `SECURITY.md`) until an upstream patch is published or the embargo expires.

### Correction E: CircleCI Decoupling & QuantumFlex Firewall
CircleCI execution contexts are strictly firewalled from QuantumFlex:
- **Zero Tailscale credentials** or node enrollment keys.
- **Zero home-cluster SSH keys** or wire-guard endpoints.
- **Zero QuantumFlex API tokens** or database connection strings.
- **Zero shared secrets** between private infrastructure and CI runners.
- The **only** interface between Flint PQC and CircleCI is the public GitHub repository and its exported public artifacts.

---

## 4. Formal Repository Directory Layout

The standalone `flint-pqc` repository is organized as follows:

```text
flint-pqc/
├── adapters/
│   ├── rustcrypto/          # RustCrypto ML-KEM & ML-DSA Crucible adapter
│   ├── noble/               # @noble/post-quantum TypeScript/Node adapter
│   └── golang/              # Go 1.26+ crypto/mldsa adapter
│
├── crates/
│   ├── flint-core/          # Core cryptographic types, seeds, and protocol primitives
│   ├── flint-harness/       # Crucible JSON-line stdio driver & process isolation
│   ├── flint-differential/  # Seeded pseudo-random differential generator (SHAKE-128)
│   └── flint-report/        # JSON findings generator with truth-log classification
│
├── vectors/
│   ├── ml-kem-768/          # NIST ACVP & FIPS 203 test vectors
│   └── ml-dsa-65/           # NIST ACVP & FIPS 204 test vectors
│
├── tests/
│   ├── kat/                 # Known-answer vector execution suites
│   ├── negative/            # Malformed, truncated, non-canonical encoding suites
│   ├── differential/        # Cross-implementation differential test suites
│   └── regression/          # Disclosed upstream defect regression suites
│
├── timing/
│   ├── rust/                # In-process dudect harness for Rust targets
│   ├── javascript/          # In-process dudect harness for JS targets
│   └── golang/              # In-process dudect harness for Go targets
│
├── evidence/
│   ├── reports/             # Machine-readable JSON test reports
│   ├── reproductions/       # Standalone reproduction scripts for findings
│   └── disclosures/         # Coordinated disclosure logs (embargo-cleared only)
│
├── .circleci/
│   └── config.yml           # 7-stage deterministic CI pipeline
│
├── .gitleaks.toml           # Pinned secret detection policy
├── Cargo.lock               # Exact pinned Rust dependency tree
├── Cargo.toml               # Workspace manifest
├── rust-toolchain.toml      # Pinned stable compiler version
├── SECURITY.md              # Vulnerability reporting & embargo policy
├── CONTRIBUTING.md          # Adapter implementation guidelines
├── LICENSE                  # Apache-2.0
└── README.md                # System overview and audit service description
```

---

## 5. Seven-Stage CircleCI Pipeline Architecture

```text
FLINT-PQC CI (CircleCI - Ubuntu 24.04 Environment)
│
├── STAGE 1: SOURCE INTEGRITY
│   ├── Gitleaks Secret Detection
│   ├── Apache-2.0 License Compliance
│   └── Dependency Lock Verification (Cargo.lock, package-lock.json)
│
├── STAGE 2: BUILD MATRIX
│   ├── RustCrypto Adapter (Rust stable)
│   ├── Noble Post-Quantum Adapter (Node.js LTS)
│   └── Go Adapter (Go 1.26+)
│
├── STAGE 3: CORRECTNESS
│   ├── NIST ACVP Known-Answer Vectors
│   ├── FIPS 203 (ML-KEM-768) Verification
│   └── FIPS 204 (ML-DSA-65) Verification
│
├── STAGE 4: NEGATIVE TESTING
│   ├── Malformed Public Keys & Ciphertexts
│   ├── Truncated Signatures & Encodings
│   ├── Non-Canonical Modulus Reductions
│   └── Bernstein Bug Classes (1A, 1B, 1C, 2)
│
├── STAGE 5: DIFFERENTIAL
│   ├── OpenSSL 3.5+ Differential Reference Comparison
│   ├── Cross-Implementation Target Matrix
│   └── 10,000 Seeded Pseudo-Random Test Cases
│
├── STAGE 6: REPORTING
│   ├── Structured JSON Evidence Generation
│   ├── Truth-Log Classification (SUPPORTED / REPRODUCED / VERIFIED)
│   └── Reproduction Metadata Archival
│
└── STAGE 7: SUPPLY CHAIN
    ├── CycloneDX v1.5 SBOM Generation
    ├── SLSA Build Provenance Attestation
    └── Sigstore Cosign Release Signing
```

*(Note: Timing analysis is explicitly decoupled and executed in Environment C on bare-metal physical hardware).*

---

## 6. Bare-Metal Timing Lab (Environment C)

```text
ENVIRONMENT C (Physical Bare-Metal Lab)
│
├── System Isolation: Dedicated CPU cores (isolcpus), disabled hyperthreading
├── Governor Configuration: Fixed scaling governor (performance)
├── Harness Execution: Native in-process cycle counters (RDTSC)
├── Statistical Evaluation: Welch's two-sample t-test ($|t| < 4.5$)
└── Artifacts: Exported timing distributions & leakage reports
```
