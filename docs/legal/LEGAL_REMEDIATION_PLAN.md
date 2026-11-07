# QUANTUMFLEX MOBILE SENTINEL v0.4.0 — LEGAL & COMPLIANCE REMEDIATION PLAN

**Document Reference:** QF-REMED-PLAN-2026-v0.4.0  
**Effective Date:** November 7, 2026  
**Target Completion Date:** Prior to Commercial Deployment / Customer Onboarding  
**Entity:** Rahshaun Chambers (Creator & Chief Architect, QuantumFlex Open-Source Project)  
**Author:** Rahshaun Chambers Compliance Engineering

---

## 1. PURPOSE & REMEDIATION HIERARCHY

This Remediation Plan translates the statutory findings of the Comprehensive Legal Audit (`LEGAL_AUDIT.md`), Privacy Assessment (`PRIVACY_IMPACT_ASSESSMENT.md`), License Audit (`THIRD_PARTY_LICENSE_AUDIT.md`), and Claims Review (`SECURITY_CLAIMS_REVIEW.md`) into prioritized, actionable engineering and organizational tasks.

Remediation tasks are categorized into three severity tiers:
* **Priority P0 (Blockers for Commercial Launch):** Must be resolved before offering the application to third parties, commercial customers, or releasing publicly.
* **Priority P1 (Operational Hardening — 60-Day Target):** Required for corporate hygiene, risk limitation, and defensibility against administrative audits.
* **Priority P2 (International & Enterprise Maturity — 180-Day Target):** Required for European Union expansion, institutional investor diligence, and long-term PQC agility.

---

## 2. REMEDIATION ACTION MATRIX

```text
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 PRIORITIZED REMEDIATION ACTION MATRIX                            │
├────┬────────┬───────────────────────────────┬──────────────────────────────┬─────────────────────┤
│ ID │ Pri.   │ Remediation Task Description  │ Target Component / File      │ Statutory Authority │
├────┼────────┼───────────────────────────────┼──────────────────────────────┼─────────────────────┤
│R-01│ **P0** │ Embed In-App Privacy Notice & │ `MainActivity.kt` /          │ CCPA § 1798.100,    │
│    │        │ Terms Acceptance Modal        │ UI Layout                    │ GDPR Art. 13        │
├────┼────────┼───────────────────────────────┼──────────────────────────────┼─────────────────────┤
│R-02│ **P0** │ Bundle Third-Party License &  │ `app/src/main/assets/`       │ Apache-2.0 § 4,     │
│    │        │ Gemma Attribution Text in APK │ `OPEN_SOURCE_LICENSES.txt`   │ BSD-3-Clause        │
├────┼────────┼───────────────────────────────┼──────────────────────────────┼─────────────────────┤
│R-03│ **P0** │ Integrate Statutory Warranty  │ Terms of Use / Mobile UI     │ UCC § 2-316,        │
│    │        │ Disclaimer & Liability Caps   │ & Documentation              │ PA 73 P.S. § 201    │
├────┼────────┼───────────────────────────────┼──────────────────────────────┼─────────────────────┤
│R-04│ **P0** │ Redline All Marketing & UI    │ `MainActivity.kt`, Readmes,  │ FTC Act § 5,        │
│    │        │ Strings (Purge "Unhackable")  │ Documentation                │ Lanham Act § 43(a)  │
├────┼────────┼───────────────────────────────┼──────────────────────────────┼─────────────────────┤
│R-05│ **P0** │ Inventory Crypto & Determine  │ Codebase Cryptographic Tree  │ 15 C.F.R. § 734.3(b), │
│    │        │ EAR § 742.15(b) Applicability │ (Hold submission pending rev)│ 15 C.F.R. § 742.15(b) │
├────┼────────┼───────────────────────────────┼──────────────────────────────┼─────────────────────┤
│R-06│ **CLOSED**│ Direct Individual Copyright  │ 17 U.S.C. § 201(a) Authorship │ N/A (Sole Author)   │
│    │        │ Vesting in Rahshaun Chambers  │ (Zero Corporate Transfer)    │                     │
├────┼────────┼───────────────────────────────┼──────────────────────────────┼─────────────────────┤
│R-07│ **P1** │ Implement SQLite WAL Audit    │ `DurableAuditLedger.kt`      │ GDPR Art. 5(1)(e),  │
│    │        │ Retention & Checkpoint SOP    │ (90-day pruning daemon)      │ Android CDD § 9     │
├────┼────────┼───────────────────────────────┼──────────────────────────────┼─────────────────────┤
│R-08│ **P1** │ Establish Node Revocation &   │ `api_node/main.py`,          │ GDPR Art. 17,       │
│    │        │ Data Erasure Procedure        │ Runbook Documentation        │ CCPA § 1798.105     │
├────┼────────┼───────────────────────────────┼──────────────────────────────┼─────────────────────┤
│R-09│ **P2** │ EU AI Act Article 50 / GPAI   │ AI Transparency File /       │ EU AI Act (Reg.     │
│    │        │ Technical Documentation Dossier│ `AI_GOVERNANCE.md`          │ 2024/1689) Art. 50  │
├────┼────────┼───────────────────────────────┼──────────────────────────────┼─────────────────────┤
│R-10│ **P2** │ Post-Quantum Cryptography     │ `rust-core/src/lib.rs`       │ NIST FIPS 203/204,  │
│    │        │ (PQC) Agility Migration Spec  │ (Hybrid ML-KEM / ML-DSA)     │ CISA PQC Roadmap    │
└────┴────────┴───────────────────────────────┴──────────────────────────────┴─────────────────────┘
```

---

## 3. DETAILED IMPLEMENTATION RUNBOOKS

### Runbook R-01: In-App Privacy & Terms Modal (`MainActivity.kt`)
* **Problem:** Application currently initializes foreground services without affirmative user agreement to telemetry collection and sensor polling.
* **Implementation:**
  1. Add `SharedPreferences` boolean check `terms_and_privacy_accepted_v1`.
  2. If false, display an uncancelable `AlertDialog` or dedicated onboarding screen titled: *"QuantumFlex Sentinel Node Agreement & Privacy Notice"*.
  3. Include clickable links to the full Privacy Policy and Terms of Service.
  4. Require explicit "Accept & Initialize Sentinel" button click before starting `SentinelService`.

### Runbook R-02: Third-Party License Asset Bundling
* **Problem:** Apache 2.0 § 4 and BSD-3-Clause require retention of full license texts and attribution notices in binary distributions.
* **Implementation:**
  1. Generate `/app/src/main/assets/OPEN_SOURCE_LICENSES.txt` containing full texts for Apache-2.0, MIT, BSD-3-Clause, and Gemma Terms of Use.
  2. Add an "About / Open Source Licenses" menu option in `MainActivity.kt` displaying the file content in a scrollable text view.

### Runbook R-04: Marketing & Technical String Sanitization
* **Problem:** Unqualified claims of "Unhackable," "Absolute Zero Trust," or "Quantum-Immune" expose the entity to FTC and consumer protection liability.
* **Implementation:**
  1. Scan all Android string resources, Kotlin UI headers, and project documentation.
  2. Replace "Quantum-Safe" with *"Hardware-Rooted StrongBox Cryptography"*.
  3. Replace "Blockchain Immutable" with *"Tamper-Evident SHA-256 Hash Chain"*.
  4. Replace "Autonomous AI Decision Engine" with *"Deterministic Rust-Gated AI Proposal Engine"*.

### Runbook R-05: Cryptographic Inventory & EAR § 742.15(b) Assessment (ON HOLD)
* **Status:** HOLD EMAIL NOTIFICATION PENDING CODEBASE INVENTORY.
* **Legal Standard:** 
  1. Under 15 C.F.R. § 734.3(b)(3), publicly available open-source software published without restrictions is generally not subject to the EAR.
  2. Under 15 C.F.R. § 742.15(b)(2), email notification to BIS (`crypt@bis.doc.gov`) and NSA (`enc@nsa.gov`) applies specifically to qualifying publicly available source code implementing **non-standard cryptography**. Standard cryptographic algorithms (e.g., FIPS-approved algorithms like SHA-256, NIST P-256, or standard Ed25519) and standard public repositories do not automatically require affirmative notification unless non-standard or proprietary cryptographic primitives are executed.
  3. Furthermore, public source code and compiled binary packages (.apk) receive distinct regulatory treatment under BIS guidelines.
* **Action Steps:**
  1. Complete a thorough codebase audit of all active, quarantined, and legacy cryptographic primitives in `mycelium` and `quantumflex-mobile-sentinel`.
  2. Verify whether ML-KEM, FrodoKEM, or experimental post-quantum modules are compiled in production binaries or quarantined.
  3. Formally determine if any non-standard cryptography is present before transmitting any government classification or notification. Do not submit unverified ECCN claims under individual authorship.

### Task R-06: Individual IP Vesting (Closed / Sole Author)
* **Status:** CLOSED / N/A.
* Under 17 U.S.C. § 201(a), copyright vests directly in Rahshaun Chambers as sole creator and principal investigator. All corporate assignment requirements are eliminated.

### Runbook R-07: SQLite WAL Storage Quota & Retention Policy
* **Problem:** Indefinite append-only logging on mobile flash storage risks storage exhaustion, application crash, or flash memory endurance wear.
* **Implementation:**
  1. Configure `sentinel_audit.db` to checkpoint WAL logs periodically (`PRAGMA wal_checkpoint(TRUNCATE)`).
  2. Establish a 90-day retention pruning protocol: archive verified monthly SHA-256 head hashes into a compact `audit_milestones` table and prune individual event rows older than 90 days.

---

## 4. REMEDIATION GOVERNANCE & SIGN-OFF

The completion of Priority P0 items is a mandatory prerequisite for releasing QuantumFlex Mobile Sentinel outside internal laboratory test environments. Completion of P1 and P2 items ensures institutional-grade compliance and investor readiness.

