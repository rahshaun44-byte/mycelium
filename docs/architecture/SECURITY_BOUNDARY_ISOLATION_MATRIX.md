# QuantumFlex Security Boundary & Subsystem Isolation Matrix

**Document Version:** 1.0.0  
**Date:** November 8, 2026  
**Status:** ACTIVE & ENFORCED (Milestone 3 / Priority 5)  
**Author:** Rahshaun Chambers (Rocky)  
**Repository:** `https://github.com/rahshaun44-byte/mycelium`  
**Guiding Invariant:** *No subsystem inherits trust merely because another subsystem is trusted.*

---

## 1. System-Wide Boundary Map

```
  +---------------------------------------------------------------------------------+
  |                             PUBLIC COMMONS BOUNDARY                             |
  |  (NLnet Track A: pqc-immune-daemon, Rego policies, open-source verification)   |
  +---------------------------------------------------------------------------------+
          |                                                       |
          | HTTP 503 Fail-Closed Gate                             | Strict Input Sanitization
          v                                                       v
  +-------------------------------+                       +-------------------------------+
  |   COMMERCIAL SETTLEMENT       |                       |   POLICY ADMISSION ENGINE     |
  |  (Circle Arc L1 / USDC)       |                       |  (7 Hardened Rego Policies)   |
  |  ENABLE_COMMERCIAL_SETTLE=1   |                       |  Pinned OPA v0.68.0 SHA-256   |
  +-------------------------------+                       +-------------------------------+
                                                                  |
          +-------------------------------------------------------+
          |
          v
  +-------------------------------+       Tailscale E2E   +-------------------------------+
  |   MOBILE EDGE NODE            |<=====================>|   INDEPENDENT WITNESS         |
  |  (Pixel 11 Pro, Tensor G6)    |      WireGuard Mesh   |  (Yoga 7, Ubuntu 24.04 LTS)   |
  |  Titan M2 StrongBox Key       |                       |  Pluton TPM 2.0 Identity      |
  |  Local SQLite WAL Head        |                       |  Checkpoints & Rollback Guard |
  +-------------------------------+                       +-------------------------------+
          |                                                       |
          | Fail-Closed Hardware Gate                             | Append-Only Commit
          v                                                       v
  +-------------------------------+                       +-------------------------------+
  |   PHYSICAL QUANTUM EVIDENCE   |                       |   IMMUTABLE EVIDENCE STORAGE  |
  |  (IBM Heron r2 QPU Telemetry) |                       |  (SHA-256 Chained WAL Blocks) |
  |  0.0 credit on UCB95 > 0      |                       |  StrongBox ECDSA Signatures   |
  +-------------------------------+                       +-------------------------------+
```

---

## 2. Comprehensive Security Boundary Isolation Matrix

| Boundary Pair | Authentication | Authorization | Integrity | Availability / Fail-Safe | Isolation | Auditability |
|---|---|---|---|---|---|---|
| **1. Public Commons $\leftrightarrow$ Commercial Settlement** | Service API key required (`verify_api_node_auth`) | Explicit feature flag `ENABLE_COMMERCIAL_SETTLEMENT=1` | RFC 9562 deterministic idempotency prevents double spend | Default inactive: returns `HTTP 503 Service Unavailable` | Module unimported when disabled; zero bytecode leakage | Every attempt logged with client IP, timestamp, and decision |
| **2. Policy Admission $\leftrightarrow$ Untrusted Input** | Token / attester cryptographic identity | Policy evaluation against hardened Rego AST | SHA-256 digest of OPA compiler (`dfd5081f...`) pinned | Malformed, empty, or type-mismatched input fails closed to `deny` | Evaluated in sandboxed temporary runtimes | Decision, evaluation time, and input digest recorded |
| **3. Quantum Evidence $\leftrightarrow$ Entropy Credit** | IBM Quantum QPU cryptostat job certificate (`dbl33e56...`) | NIST SP 800-90B health tests & stabilizer threshold | Raw JSON SHA-256 hashed immediately upon receipt | $UCB_{95} > 0$ automatically awards **0.0 bits** entropy | Experimental telemetry cannot bypass entropy conditioning | Entry recorded in immutable evidence ledger |
| **4. Local Hardware $\leftrightarrow$ Host Operating System** | Hardware Root of Trust (AMD Pluton TPM 2.0) | Systemd user service isolation with restricted file modes | Kernel-enforced memory separation (6.8 LTS) | Service auto-restart with exponential backoff on crash | Dedicated user permissions (`quant`), rootless podman | Syslog, journald, and local append-only event logs |
| **5. Mobile Edge $\leftrightarrow$ Workstation Witness** | Titan M2 StrongBox ECDSA-P256 private key | Pinned node registry (`pixel-11-pro.pem`) | Non-monotonic sequence counter + SHA-256 block hash | Network drop queues local WAL; replays upon reconnect | Private Tailscale WireGuard overlay (`100.64.0.0/10`) | Checkpoint sequence and signature committed to witness |
| **6. Local Edge Storage $\leftrightarrow$ External Witness** | Hardware-backed key signature per checkpoint | Sequence monotonically increasing ($S_{n} = S_{n-1} + 1$) | Chain head hash matched against out-of-band anchor | Fork or rollback rejected with `HTTP 409 Conflict` | Storage on separate physical devices (Pixel vs Yoga) | Independent verifier checks full chain against anchor |
| **7. Test Harness $\leftrightarrow$ Production Enforcement** | Committed cryptographic baseline attestation | Explicit approval via `authorize_mutation_baseline.py` | SHA-256 digest of `mutation_baseline.json` pinned | Tampered baseline halts execution with code `2` | Test mocks run in isolated temporary sandboxes | Attestation record committed to Git version control |

---

## 3. Subsystem Trust Decoupling Rules

1. **No Implicit Trust:** Telemetry originating from a known device is not trusted without a valid cryptographic signature matching the hardware-backed key.
2. **No Upstream Trust:** The policy engine does not trust the OPA compiler on the system PATH; it asserts the compiler's SHA-256 binary hash before execution.
3. **No Downstream Trust:** The independent witness does not accept local database assertions of integrity; it verifies the raw signature against the sequence counter.
4. **No Commercial Contamination:** The public commons repository contains no commercial blockchain private keys, gas funds, or un-gated settlement loops.

