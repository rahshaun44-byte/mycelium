# QuantumFlex Device Ownership & Legal Authorization Register

**Policy Document:** `QF-GOV-REG-001`  
**Governance Layer:** QuantumFlex Legal & Operational Assurance Layer (QF-LOAL)  
**Standard:** QF-LEGAL-001 Authorized Operation Invariant  
**Classification:** Controlled / Authoritative Architecture Standard  
**Last Reviewed:** 2026-11-01  

---

## 1. Scope & Foundational Principle

This Register establishes the formal legal ownership, operational controllership, hardware root of trust, and authorization boundaries for every physical and logical device interacting with the QuantumFlex substrate.

> **Foundational Separation Invariant:**  
> **Hardware Identity $\neq$ Cryptographic Possession $\neq$ Legal Authorization.**  
> - A hardware security module proves where a key resides under specified physical assumptions.  
> - A cryptographic signature proves possession of a private key.  
> - **Neither** establishes legal ownership, operational consent, or legal permission to access systems or process data. A device reporting `ACTIVE` in `node_registry` is merely network-reachable; it is **NOT** authorized to execute operations unless explicitly validated against `qf_device_authorization`.

---

## 2. Cluster Trust Invariant (QF-TRUST-INVARIANT-001)

```text
QF-TRUST-INVARIANT-001
Hardware capability does not confer epistemic authority.
Every node is independently admitted according to its
hardware capabilities, software integrity, cryptographic
identity, and assigned operational role.
Nodes lacking hardware-rooted attestation may participate
in restricted compute operations under compensating controls.
No compute worker may independently establish release
provenance, issue governance ratifications, or modify
the cluster trust anchors.
The primary trust authority remains responsible for
admission policy and trust-anchor governance.
All trust decisions remain independently verifiable.
```

---

## 3. Authorized Device Inventory

| Node Identifier | Physical Device Model | Serial / Identity Reference | Hardware Trust Anchor | Designated Owner & Operator | Legal Status | Permitted Purpose & Operational Scope |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`qfx-yoga`** | Lenovo Yoga 7 2-in-1 14AKP10 | Host Machine (`100.72.3.123`) | Microsoft Pluton TPM 2.0 (PCR Quotes) | Rocky (`quant@qfx-yoga`) | `PRIMARY_AUTHORITY` | Primary Host Engine, Pluton Trust Anchor, Truth Equation Gatekeeper, Release Manifest Signer, OPA Policy Engine. |
| **`qfx-pixel`** | Google Pixel 11 Pro (`grizzly`) | Mobile Device (`100.108.225.93`) | Google Titan-M3 StrongBox HSM | Rocky (`rocky@qfx-pixel`) | `AUTHORIZED` | Tactical HUD, Mobile Sentinel, Out-of-Band (OOB) Quorum Signing, Cockpit Access, Telemetry Beaconing. |
| **`qfx-pavilion`** | HP Pavilion Aero 13 | Tailnet Peer (`100.78.1.94`) | Microsoft Pluton TPM 2.0 (QF-A8.3 / QF-A8.5) | Rocky (`rocky@qfx-pavilion`) | `QUARANTINED_WORKER` | Quarantined Remote Compute Worker & Independent Pluton TPM 2.0 Attestation Judge. Strictly isolated in tag:quarantine with zero inbound privileges to Yoga or Pixel. |
| **`g6pro`** | HP ProBook 450 G6 | Tailnet Peer (`100.117.194.89`) | Unattested (Decommissioned / Standby) | Rocky (`rocky@g6pro`) | `SUSPENDED` | Standby Isolation. All streaming duties transferred locally to Yoga. Zero active network permissions. |


---

## 4. Node Lifecycle & Authorization States

Every node recorded in the `qf_device_authorization` database table must occupy exactly one of the following enumerated states:

1. **`PENDING`**: Initial enrollment. Node identity and hardware descriptors recorded, but operator consent, scope definition, or cryptographic validation is incomplete. Privileged operations fail closed (`403 Forbidden`).
2. **`AUTHORIZED`**: Formally admitted. Hardware verified, software provenance validated, owner authorization documented, expiration timestamp active. Privileged operations permitted within `permitted_operations`.
3. **`SUSPENDED`**: Temporarily frozen (e.g. pending OS reinstallation, security anomaly, maintenance, or audit quarantine). All inbound operations rejected.
4. **`REVOKED`**: Permanently or indefinitely decommissioned due to credential breach, physical loss, or decommission. All future cryptographic assertions fail closed.
5. **`EXPIRED`**: Authorization term has lapsed without explicit review. Node retains network reachability but cannot execute privileged operations.

---

## 5. Hardware Attestation Integrity

- **Lenovo Yoga 7 (`qfx-yoga`):** Anchored to Microsoft Pluton TPM 2.0 (`MSFT:Plut`, revision 1.59, PCR quotes for PCR 0/7/12, NVRAM index `0x1c00010`). Primary epistemic authority.
- **Pixel 11 Pro (`qfx-pixel`):** Anchored to Google Titan-M3 StrongBox HSM (`ro.strongbox.model = Titan-M3`, `ro.soc.model = Tensor G6`). Independent custodian for out-of-band quorum authorization.
- **HP Pavilion p7-1010t (`qfx-pavilion`):** Classified under `LEGACY_SOFTWARE_TRUST`. Intel Celeron 450 on Foxconn 2A8C with AMI 6.07 Legacy BIOS. Definitively NO TPM, NO UEFI, and NO Secure Boot. Restricted strictly to software-attested stream processing and Kafka KRaft message bus buffering (`127.0.0.1:9092`). Never permitted to ratify release provenance or administer substrate credentials.
- **HP ProBook (`g6pro`):** Operating system corrupted/missing. Placed in `SUSPENDED` state until physical reinstallation, kernel configuration, and cryptographic re-admission ceremony occur.

---

## 6. Audit & Modification Requirements

Any modification to device ownership, authorization status, or operational scope requires:
1. Verification of Chief Architect authority via hardware-backed signature.
2. An append-only entry written to PostgreSQL table `qf_governance_audit`.
3. Updating the signed provenance manifest.
