# QUANTUMFLEX MOBILE SENTINEL v0.4.0 — DATA PRIVACY IMPACT ASSESSMENT (DPIA / PIA)

**Document Reference:** QF-PIA-2026-v0.4.0  
**Effective Date:** November 7, 2026  
**Software Author:** Rahshaun Chambers (Zero-Telemetry Local Architecture — User is Local Data Controller)  
**Assessing System:** QuantumFlex Mobile Sentinel v0.4.0 (Google Pixel 11 Pro Edge Node & Yoga 7 Mesh Coordinator)  
**Applicable Standards:** EU GDPR Article 35 (Data Protection Impact Assessment), California Consumer Privacy Act / CPRA (Cal. Civ. Code § 1798.100 et seq.), NIST Privacy Framework (NIST CSWP 29), and Pennsylvania Breach Notification Act (Act 7 of 2025).

---

## 1. PURPOSE AND SCOPE OF ASSESSMENT

This Data Privacy Impact Assessment (DPIA) evaluates the personal data collection, telemetry processing, local storage, and cryptographic transport mechanisms utilized by QuantumFlex Mobile Sentinel v0.4.0. The objective is to identify privacy risks associated with edge node telemetry, device attestation, and local AI model inference, establishing technical and operational controls to achieve compliance with domestic and international privacy legislation.

---

## 2. DATA PROCESSING AND TELEMETRY INVENTORY

```text
┌───────────────────────────────────────────────────────────────────────────────┐
│                      DATA COLLECTION & PROCESSING TAXONOMY                    │
├────────────────────┬────────────────────┬─────────────────┬───────────────────┤
│ Data Category      │ Specific Attributes│ Storage Location│ Transmission Path │
├────────────────────┼────────────────────┼─────────────────┼───────────────────┤
│ Cryptographic Keys │ StrongBox EC P-256 │ Android Keystore│ Transmitted to    │
│ & Attestation      │ Public Key & X.509 │ (Hardware Encl) │ Yoga 7 during     │
│                    │ Cert Chain         │                 │ Auth Challenge    │
├────────────────────┼────────────────────┼─────────────────┼───────────────────┤
│ Device Telemetry   │ Battery level,     │ In-memory RAM,  │ Optional heartbeat│
│ & Sensor Discovery │ thermal status,    │ volatile cache  │ payload (Zero     │
│                    │ 37 sensor counts   │                 │ third-party relay)│
├────────────────────┼────────────────────┼─────────────────┼───────────────────┤
│ Immutable Audit    │ Event type, epoch, │ SQLite WAL      │ Local only        │
│ Ledger             │ monotonic elapsed, │ sentinel_audit  │ (Mesh sync upon   │
│                    │ SHA-256 block hash │ .db on flash    │ operator request) │
├────────────────────┼────────────────────┼─────────────────┼───────────────────┤
│ AI Inference I/O   │ User prompt, task  │ Volatile RAM    │ Strictly local on-│
│ (LiteRT-LM)        │ proposal JSON,     │ (No cloud sync) │ device inference  │
│                    │ resource metrics   │                 │ (0 bytes outbound)│
├────────────────────┼────────────────────┼─────────────────┼───────────────────┤
│ Network Identifiers│ Tailscale 100.x IP,│ OS network stack│ Private WireGuard │
│ & Peer Endpoints   │ WireGuard pubkey   │ & routing table │ overlay only      │
└────────────────────┴────────────────────┴─────────────────┴───────────────────┘
```

### Detailed Evaluation of Attributes
1. **Device Public Keys and Attestation Chains:** Under GDPR Recital 30, online identifiers including cryptographic keys that can be persistently linked to a natural person constitute pseudonymous personal data. While the private key never leaves the Pixel 11 Pro StrongBox chip, the public key is permanently bound to the node identity.
2. **Sensor Polling:** In `HardwareAdapter.kt`, the application discovers 37 physical sensors (`SensorManager.getSensorList(Sensor.TYPE_ALL)`). Under CCPA § 1798.140(o)(1)(E), biometric or sensory data (accelerometers, gyroscopes, light sensors) can reveal physical activity or room presence if recorded continuously.
3. **Local Audit Database:** Stored in `/data/data/com.quantumflex.sentinel/databases/sentinel_audit.db`. Every decision (`ALLOW`, `DENY`, `UNKNOWN`) is stamped with unix epoch and chained via SHA-256.

---

## 3. LEGAL BASIS FOR PROCESSING (GDPR ART. 6 & CCPA)

| Processing Activity | GDPR Lawful Basis | CCPA Business Purpose | Notes |
|---|---|---|---|
| StrongBox Authentication | Art. 6(1)(b) Contract Performance & Art. 6(1)(f) Legitimate Interest (Security) | § 1798.140(e)(2) Security & Integrity | Necessary to prevent impersonation and fraud |
| Hardware Telemetry & Health | Art. 6(1)(f) Legitimate Interests (System Stability) | § 1798.140(e)(4) Debugging & Repair | Verification of device physical capabilities |
| SQLite WAL Tamper Auditing | Art. 6(1)(f) Legitimate Interests & Art. 6(1)(c) Legal Obligation | § 1798.140(e)(8) Audit logging | Defense of legal claims and proof of non-repudiation |
| LiteRT-LM Local Inference | Art. 6(1)(b) Performance of User-Requested Task | § 1798.140(e)(1) Performing Services | User-initiated computational optimization |

---

## 4. DATA SUBJECT RIGHTS & COMPLIANCE MECHANISMS

```mermaid
flowchart TD
    DSR["Data Subject Request (DSR)"] --> Triage{"Request Type"}
    Triage -->|Right to Access / Export| Export["Generate JSON Export from SQLite WAL & Keystore Identity"]
    Triage -->|Right to Erasure / RTBF| Erasure{"Target Entity"}
    Erasure -->|Yoga 7 Server| Revoke["Add Pubkey to node_revocations.sqlite & purge server logs"]
    Erasure -->|Mobile Device| Wipe["Clear Application Data (am clear com.quantumflex.sentinel)"]
    Triage -->|Opt-Out of Sale / Share| OptOut["Affirmative: Zero Data Sold / Zero Third-Party Trackers"]
```

### 1. Right to Erasure vs. Immutable Audit Ledgers (GDPR Art. 17 vs. Recital 65)
* **Conflict Analysis:** Cryptographic hash chains (such as `sentinel_audit.db`) are inherently tamper-evident; deleting an intermediate row invalidates the SHA-256 continuity of all subsequent blocks.
* **Compliance Resolution:** Under GDPR Article 17(3)(e), the right to erasure does not apply where processing is necessary for the establishment, exercise, or defense of legal claims, or for compliance with a legal obligation to maintain security audit records. When an operator leaves the mesh, their public key is revoked in `node_revocations.sqlite`, and their node status marked deactivated. On-device local audit storage can be erased completely by the operator by executing Android Application Data Wipe, without breaking the central server's ledger integrity.

### 2. "Do Not Sell or Share My Personal Information" (CCPA / CPRA)
* **Status:** QuantumFlex **does not sell, rent, release, disclose, disseminate, make available, transfer, or otherwise communicate personal information to any third party for monetary or valuable consideration**.
* A clear "Notice at Collection" and statutory disclosure must nonetheless be published in the user documentation.

---

## 5. TECHNICAL & ORGANIZATIONAL MEASURES (TOMs)

1. **Hardware-Enforced Cryptographic Isolation:** Private keys are generated with `PURPOSE_SIGN` inside Google Pixel 11 Pro StrongBox (Keymaster/Keymint) with hardware attestation. Private key material is physically inaccessible to Android user space, the Linux kernel, or root exploits.
2. **Android Sandboxing & Linux UID Separation:** Application data and databases are restricted to UID `u0_a311` with POSIX permissions `0600` on an ext4/f2fs File-Based Encryption (FBE) partition protected by the device lockscreen passcode.
3. **Zero Third-Party Relays:** The software contains zero Google Firebase Analytics, zero Facebook SDKs, zero advertising identifiers (GAID), and zero crash reporting SaaS daemons. All telemetry flows exclusively across Tailscale encrypted WireGuard tunnels (`100.72.3.123:8080`).
4. **Air-Gapped / Local Inference Sovereignty:** Stage 6 Google LiteRT-LM operates entirely within on-device NPU/GPU/CPU memory. Prompts and inferred JSON proposals are never transmitted to external cloud inference APIs (e.g., Gemini Cloud, OpenAI, or Anthropic), satisfying the most stringent enterprise data residency mandates.

---

## 6. PRIVACY RISK MITIGATION & REMEDIATION MATRIX

| Identified Privacy Risk | Likelihood | Impact | Mitigating Technical Control | Remediation Requirement |
|---|---|---|---|---|
| Persistent Key Linkability | Medium | Low | StrongBox key is unique to application sandbox | Provide operator key rotation procedure |
| Continuous Sensor Ingestion | Low | Medium | Polling occurs on-demand during audit verification | Restrict sensor discovery to active diagnostic runs |
| SQLite Storage Exhaustion | Medium | Low | Local storage quota limits | Implement 90-day WAL checkpointing & rotation |
| Absence of In-App Privacy UI | High | Medium | App operates in trusted testing environment | Add interactive Consent & Privacy Terms modal |

---

## 7. PIA APPROVAL & SIGN-OFF

**Assessment Conclusion:** QuantumFlex Mobile Sentinel v0.4.0 exhibits an industry-leading privacy-by-design posture by virtue of its local-first, zero-cloud architecture. Upon surfacing the in-app Privacy Notice and implementing an audit rotation standard, the system meets the privacy requirements of GDPR, CCPA/CPRA, and Pennsylvania law.

