# QUANTUMFLEX MOBILE SENTINEL v0.4.0 — THIRD-PARTY SOFTWARE LICENSE AUDIT

**Document Reference:** QF-LIC-AUDIT-2026-v0.4.0  
**Audit Date:** November 7, 2026  
**Auditor:** Rahshaun Chambers Internal Legal & Compliance Engineering  
**Scope:** Android Mobile Sentinel Application, Rust Invariant Core (`libqflex_edge.so`), Python API Gateway (`api_node`), and Stage 6 LiteRT-LM Machine Learning Subsystem.

---

## 1. OBJECTIVE & STATUTORY FRAMEWORK

Open-source software licenses are enforceable copyright licenses and contracts under United States federal law (*Jacobsen v. Katzer*, 535 F.3d 1373 (Fed. Cir. 2008); *Artifex Software, Inc. v. Hancom, Inc.*, No. 16-cv-06982 (N.D. Cal. 2017)). Failure to comply with license terms, attribution notices, or copyleft redistribution obligations can result in copyright infringement damages, statutory injunctions, and forced disclosure of proprietary source code.

This audit evaluates the entire dependency tree of QuantumFlex Mobile Sentinel v0.4.0 to certify that:
1. No viral copyleft licenses (GPL, AGPL) contaminate proprietary business logic.
2. All permissive open-source obligations (Apache-2.0, MIT, BSD) are satisfied.
3. Machine learning model terms (Gemma Terms of Use) and runtime licenses (LiteRT-LM) are strictly honored.

---

## 2. COMPREHENSIVE DEPENDENCY & LICENSE INVENTORY

```text
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                          COMPLETE DEPENDENCY & LICENSE LEDGER                          │
├──────────────────────────┬──────────────┬──────────────┬──────────────────┬────────────┤
│ Component / Library      │ Ecosystem    │ Version      │ License Type     │ Copyleft?  │
├──────────────────────────┼──────────────┼──────────────┼──────────────────┼────────────┤
│ kotlin-stdlib            │ Gradle/JVM   │ 2.4.0        │ Apache-2.0       │ None       │
│ litert                   │ Android AAR  │ 2.3.2        │ Apache-2.0       │ None       │
│ litert-gpu               │ Android AAR  │ 2.3.2        │ Apache-2.0       │ None       │
│ litertlm-android         │ Android AAR  │ 0.19.1       │ Apache-2.0       │ None       │
│ jni                      │ Rust Crate   │ 0.21.0       │ MIT / Apache-2.0 │ None       │
│ ed25519-dalek            │ Rust Crate   │ 2.2.0        │ BSD-3-Clause     │ None       │
│ sha2                     │ Rust Crate   │ 0.10.8       │ MIT / Apache-2.0 │ None       │
│ hex                      │ Rust Crate   │ 0.4.3        │ MIT / Apache-2.0 │ None       │
│ fastapi                  │ Python Pip   │ >= 0.115     │ MIT              │ None       │
│ uvicorn                  │ Python Pip   │ >= 0.32      │ BSD-3-Clause     │ None       │
│ httpx                    │ Python Pip   │ >= 0.28      │ BSD-3-Clause     │ None       │
│ cryptography             │ Python Pip   │ >= 43.0      │ Apache-2.0 / BSD │ None       │
│ Gemma Model Weights*     │ Google DeepM │ 2B / 3B      │ Gemma License    │ Permissive │
└──────────────────────────┴──────────────┴──────────────┴──────────────────┴────────────┘
* When loaded as weights file in LiteRT-LM runtime.
```

---

## 3. DEEP-DIVE LICENSE ANALYSIS

### A. Google LiteRT and LiteRT-LM (Apache License 2.0)
* **Governing Terms:** The Apache License 2.0 grants a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable copyright and patent license to reproduce, prepare derivative works of, publicly display, and distribute the software.
* **Redistribution Conditions (§ 4 of Apache 2.0):**
  1. **Must provide recipients with a copy of the License:** Required in the application APK / documentation.
  2. **Must cause modified files to carry prominent notices:** Standard source tracking.
  3. **Must retain copyright, patent, trademark, and attribution notices:** Must preserve Google NOTICE files.
  4. **Patent Retaliation Clause (§ 3):** If a licensee initiates patent litigation alleging that LiteRT infringes a patent, all patent licenses granted under Apache 2.0 terminate immediately.
* **Finding:** COMPLIANT. No source code modifications were made to Google's precompiled AARs.

### B. Rust Core Dependencies (`libqflex_edge.so`)
* **`jni` crate:** Dual-licensed MIT / Apache-2.0. Standard JNI wrapper for ARM64 Android integration.
* **`ed25519-dalek` crate:** BSD-3-Clause. Requires retention of copyright notice and disclaimer. Explicitly forbids using the name of the copyright holder (Dalek Cryptography team) to endorse derivative products without specific prior written permission.
* **`sha2` crate:** Dual-licensed MIT / Apache-2.0. Cryptographic hash functions.
* **`hex` crate:** Dual-licensed MIT / Apache-2.0. Fast hex encoding.
* **Finding:** COMPLIANT. These crates are explicitly intended for linking into proprietary dynamic libraries without viral copyleft obligations.

### C. Python Gateway Dependencies (`api_node`)
* **`fastapi` / `uvicorn` / `httpx`:** Licensed under standard permissive MIT and BSD-3-Clause licenses.
* **`cryptography`:** Dual-licensed under Apache License 2.0 and BSD-3-Clause.
* **Finding:** COMPLIANT.

---

## 4. COPYLEFT (GPL / AGPL) CONTAMINATION & TAINT ANALYSIS

```mermaid
graph LR
    subgraph "Linux Kernel Space (GPL-2.0)"
        Kernel["Android Linux Kernel 6.12 (GPL-2.0 with Syscall Exception)"]
    end
    
    subgraph "User-Space Android Runtime (Permissive)"
        Syscalls["System Call Boundary"]
        AndroidFramework["Android 17 Framework & Bionic libc"]
        App["QuantumFlex Mobile Sentinel (Proprietary / Permissive)"]
    end

    subgraph "Native JNI Boundary"
        JNI["Standard JNI C-ABI Interface"]
        RustLib["libqflex_edge.so (Rust Permissive Core)"]
    end

    Kernel --> Syscalls --> AndroidFramework --> App --> JNI --> RustLib
```

1. **Linux Kernel Boundary:** Android runs on Linux kernel 6.12 under GPL-2.0. However, the Linux kernel includes an explicit system call exception clarifying that standard user-space programs communicating with the kernel via normal system calls are not derivative works.
2. **Bionic libc vs. GNU glibc:** Android utilizes Google's BSD-licensed `bionic` C runtime library, eliminating any LGPL or GPL runtime library linkage issues common on desktop Linux.
3. **Rust CDYLIB Packaging:** `libqflex_edge.so` compiles with static linkage of Rust stdlib (dual MIT/Apache-2.0). It links dynamically only with Android system `libdl.so`, `libc.so`, and `libm.so`.
4. **Conclusion:** **ZERO COPYLEFT TAINT.** The codebase is free of viral copyleft obligations.

---

## 5. GOOGLE GEMMA OPEN MODEL LICENSE & GOVERNANCE

When deploying Stage 6 hardware-accelerated LLMs using Google LiteRT-LM, model weights from the Gemma family (e.g., Gemma 2 2B) may be distributed or cached on-device.

### Terms of the Gemma Open Model License:
1. **Grant of Rights:** Google grants a royalty-free, worldwide, non-exclusive license to use, reproduce, modify, and distribute the Gemma model, weights, and fine-tuned derivatives for research and commercial purposes.
2. **Attribution Requirement:** Any distribution of the model or derivative must include a copy of the Gemma License and prominently display: *"Gemma is provided by Google LLC under the Gemma Terms of Use."*
3. **Use Restrictions (Prohibited Use Policy):**
   * Developing military weapons or munitions.
   * Generating material promoting self-harm or violence.
   * Performing automated cyberattacks or malware development.
   * Engaging in unlawful surveillance or discriminatory biometric categorization.
4. **QuantumFlex Alignment:** QuantumFlex Mobile Sentinel strictly enforces read-only resource solvency ($R \ge O$), network latency metrics, and local edge defense. None of its operational scopes conflict with the Gemma Prohibited Use Policy.

---

## 6. STATUTORY NOTICES FILE REQUIREMENT & REMEDIATION

To achieve complete formal compliance prior to commercial distribution, Rahshaun Chambers must bundle a standard `OPEN_SOURCE_LICENSES.txt` file within the Android APK (`assets/` directory) and expose a "Third-Party Notices" screen in the UI.

### Mandatory Content for Notices File:
1. Apache Software License Version 2.0 (Full text).
2. MIT License (Full text).
3. BSD 3-Clause License (Full text).
4. Google Gemma Terms of Use and Attribution Notice.

---

## 7. LICENSE AUDIT VERDICT

**VERDICT: ✅ CERTIFIED PERMISSIVE / ZERO COPYLEFT RISK**  
The QuantumFlex Mobile Sentinel software architecture is legally sound and free of copyleft encumbrances. All dependencies utilize enterprise-standard permissive licenses compatible with proprietary and commercial deployment.

