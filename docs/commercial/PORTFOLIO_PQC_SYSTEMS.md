# Professional Engineering Portfolio: Post-Quantum Cryptography & Systems Architecture

**Engineer:** Rocky  
**Focus:** C++20 Systems Engineering, OpenSSL 3.5 Post-Quantum Cryptography (ML-KEM / ML-DSA), Hardware-Anchored Attestation  
**Education:** B.S. in Computer Science (Southern New Hampshire University, expected 2027)  
**Verification:** 100% local reproducible code, zero unverified credentials.

---

## 1. Core Competencies

- **Post-Quantum Cryptography (NIST FIPS 203 & FIPS 204):**
  - Production integration of **ML-KEM-768/1024** (lattice key encapsulation) and **ML-DSA-65/87** (digital signatures) using OpenSSL 3.5 and liboqs.
  - Hybrid classical/post-quantum mTLS channels (X25519 + ML-KEM-768) compliant with NSA CNSA 2.0 and OMB M-26-15 federal transition requirements.
- **Modern C++20 Systems Programming:**
  - Zero-allocation memory architectures, RAII resource management, POSIX socket IPC, and multi-threaded event pipelines.
  - Hardened cryptographic primitives with constant-time memory wiping and side-channel resistance.
- **Cryptographic Key Management & Attestation:**
  - Shamir's $(k, n)$ Threshold Secret Sharing: Polynomial finite-field splitting over $\text{GF}(256)$ and Lagrange interpolation for distributed key reconstruction.
  - TPM 2.0 & StrongBox Root of Trust: AMD Pluton TPM 2.0 quote attestation, NV index anchoring, and ECDSA signature verification.
- **Compliance & Cryptographic Bill of Materials (CBOM):**
  - Automated static source analysis generating CycloneDX CBOM artifacts and CNSA 2.0 readiness roadmaps for enterprise clients.

---

## 2. Demonstrated Implementations & Code Highlights

### Highlight A: Hybrid Post-Quantum Secure Channel (`src/pqc_secure_channel.cpp`)
- **Technology:** C++20, OpenSSL 3.5 `EVP_PKEY` API.
- **Capabilities:**
  - Implements hybrid KEM handshakes combining classical elliptic-curve Diffie-Hellman with NIST FIPS 203 ML-KEM.
  - Automatic cipher suite negotiation enforcing TLS 1.3 with authenticated encryption (`AES-256-GCM` and `ChaCha20-Poly1305`).
  - Constant-time secret derivation with SHA-384 HKDF expansion.

### Highlight B: Shamir Threshold Secret Sharing (`src/shamir_secret_sharing.cpp`)
- **Technology:** C++20, Cryptographic Galois Field Arithmetic.
- **Capabilities:**
  - 3-of-5 threshold secret splitting allowing sovereign multi-party custody without any single point of failure.
  - Mathematical reconstruction using Lagrange basis polynomials with fail-closed integrity checks.

### Highlight C: Automated CBOM & PQC Readiness Engine (`scripts/qf_pqc_readiness_sprint.py`)
- **Technology:** Python 3.12+, Regularized Static Analysis, CycloneDX 1.6 CBOM schema.
- **Capabilities:**
  - Fast AST and token scanning across enterprise repositories to discover cryptographic primitives.
  - Automatic classification of algorithms as Post-Quantum Compliant, Shor-Vulnerable, Grover-Degraded, or Deprecated.
  - Generates executive audit reports and remediation roadmaps.

---

## 3. Commercial Service Offerings

| Service Package | Scope | Turnaround | Pricing Benchmark |
|---|---|---|---|
| **PQC Readiness Sprint & CBOM** | Full repository cryptographic audit, CycloneDX CBOM JSON, CNSA 2.0 / OMB M-26-15 compliance memo, and remediation plan | 3–5 business days | \$500 – \$2,500 fixed |
| **C++20 / OpenSSL 3.5 ML-KEM Integration** | Implementing hybrid KEM handshakes, upgrading existing mTLS/TLS stacks to post-quantum standards | 1–3 weeks | \$30 – \$75 / hr |
| **Hardware Attestation & TPM 2.0 Anchoring** | TPM 2.0 NVRAM configuration, quote verification, and zero-trust node admission | 1–2 weeks | \$30 – \$75 / hr |

---
*For inquiries or contract engagements, contact through verified channels.*
