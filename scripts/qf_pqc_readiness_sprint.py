#!/usr/bin/env python3
"""scripts/qf_pqc_readiness_sprint.py
===================================
QuantumFlex Automated PQC Readiness & CBOM Sprint Engine (QF-PQC-SPRINT-01).

Generates a commercial client deliverable ($500 - $2,500 value):
  1. Automated Cryptographic Bill of Materials (CBOM) scanning across source trees.
  2. Classification against NIST FIPS 203 (ML-KEM), FIPS 204 (ML-DSA), FIPS 205 (SLH-DSA),
     NSA CNSA 2.0, and OMB M-26-15 federal standards.
  3. Gap analysis identifying quantum-vulnerable algorithms (RSA, ECC, ECDSA, Diffie-Hellman)
     and Grover-degraded symmetric ciphers (AES-128, 3DES).
  4. Exports structured JSON CBOM and an Executive Remediation Memo ready for client delivery.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]

# Crypto pattern signatures
CRYPTO_PATTERNS = [
    # Classical Asymmetric (Quantum-Vulnerable)
    ("RSA", r"\b(RSA[-_]?\d{3,4}|rsa_key|crypto/rsa|import rsa|RSA_generate_key|EVP_PKEY_RSA)\b", "asymmetric_encryption", "VULNERABLE", "Shor's Algorithm breaks RSA discrete log/factorization"),
    ("ECDSA", r"\b(ECDSA|secp256k1|secp256r1|prime256v1|crypto/ecdsa|EVP_PKEY_EC|NIST_P256)\b", "digital_signature", "VULNERABLE", "Shor's Algorithm breaks elliptic curve discrete log"),
    ("Ed25519", r"\b(Ed25519|ed25519|crypto/ed25519|EVP_PKEY_ED25519)\b", "digital_signature", "VULNERABLE", "Shor's Algorithm breaks Curve25519"),
    ("Diffie-Hellman", r"\b(Diffie[-_]?Hellman|DH[-_]?\d+|X25519|EVP_PKEY_DH|EVP_PKEY_X25519)\b", "key_exchange", "VULNERABLE", "Shor's Algorithm breaks DH key exchange"),

    # Post-Quantum NIST Standards (Compliant)
    ("ML-KEM", r"\b(ML[-_]?KEM[-_]?(512|768|1024)|Kyber[-_]?(512|768|1024)|EVP_PKEY_MLKEM|OQS_KEM_alg_mlkem)\b", "key_exchange", "COMPLIANT", "NIST FIPS 203 standardized post-quantum lattice KEM"),
    ("ML-DSA", r"\b(ML[-_]?DSA[-_]?(44|65|87)|Dilithium[-_]?(2|3|5)|EVP_PKEY_MLDSA|OQS_SIG_alg_mldsa)\b", "digital_signature", "COMPLIANT", "NIST FIPS 204 standardized post-quantum lattice signature"),
    ("SLH-DSA", r"\b(SLH[-_]?DSA|SPHINCS\+|EVP_PKEY_SLHDSA|OQS_SIG_alg_slhdsa)\b", "digital_signature", "COMPLIANT", "NIST FIPS 205 standardized stateless hash-based signature"),

    # Symmetric Ciphers
    ("AES-128", r"\b(AES[-_]?128[-_]?(GCM|CBC|CTR)?|aes128)\b", "symmetric_encryption", "DEGRADED", "Grover's Algorithm reduces effective security to 64 bits (below CNSA 2.0 128-bit security ceiling)"),
    ("AES-256", r"\b(AES[-_]?256[-_]?(GCM|CBC|CTR)?|aes256)\b", "symmetric_encryption", "COMPLIANT", "Grover's Algorithm reduces 256 bits to 128 bits (CNSA 2.0 approved)"),
    ("ChaCha20-Poly1305", r"\b(ChaCha20[-_]?Poly1305|chacha20)\b", "symmetric_encryption", "COMPLIANT", "256-bit symmetric stream cipher resistant to Grover acceleration"),

    # Hashes
    ("SHA-1", r"\b(SHA[-_]?1|sha1|EVP_sha1)\b", "hash_function", "DEPRECATED", "Cryptanalytically broken classical collision attacks"),
    ("MD5", r"\b(MD5|md5|EVP_md5)\b", "hash_function", "DEPRECATED", "Cryptanalytically broken classical collision attacks"),
    ("SHA-256", r"\b(SHA[-_]?256|sha256|EVP_sha256)\b", "hash_function", "COMPLIANT", "NIST approved hash function (128-bit quantum collision resistance)"),
    ("SHA-384", r"\b(SHA[-_]?384|sha384|EVP_sha384)\b", "hash_function", "COMPLIANT", "CNSA 2.0 mandatory hash function for top-secret compliance"),
    ("SHA-512", r"\b(SHA[-_]?512|sha512|EVP_sha512)\b", "hash_function", "COMPLIANT", "NIST approved high-security hash function"),
]


@dataclasses.dataclass
class CryptoFinding:
    algorithm: str
    category: str
    quantum_status: str  # "COMPLIANT" | "VULNERABLE" | "DEGRADED" | "DEPRECATED"
    risk_description: str
    file_path: str
    line_number: int
    context_snippet: str


def scan_directory_for_crypto(
    target_dir: Path,
    exclude_dirs: Set[str] = None,
    exclude_extensions: Set[str] = None,
) -> List[CryptoFinding]:
    """Scans files in a directory tree for cryptographic usage."""
    if exclude_dirs is None:
        exclude_dirs = {".git", ".venv", "venv", "node_modules", "__pycache__", "target", "build", "dist", ".cache"}
    if exclude_extensions is None:
        exclude_extensions = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".tar", ".gz", ".wasm", ".bin", ".pyc", ".db"}

    findings: List[CryptoFinding] = []
    compiled_patterns = [
        (name, re.compile(pat, re.IGNORECASE), cat, status, desc)
        for name, pat, cat, status, desc in CRYPTO_PATTERNS
    ]

    for root, dirs, files in os.walk(target_dir):
        dirs[:] = [d for d in dirs if d not in exclude_dirs]
        for f in files:
            p = Path(root) / f
            if p.suffix.lower() in exclude_extensions:
                continue

            try:
                # read text safely (skip large binary-like files > 2MB)
                if p.stat().st_size > 2 * 1024 * 1024:
                    continue
                content = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue

            lines = content.splitlines()
            for line_idx, line in enumerate(lines, 1):
                if len(line) > 500:
                    continue  # skip minified code lines
                for name, reg, cat, status, desc in compiled_patterns:
                    if reg.search(line):
                        rel_path = str(p.relative_to(target_dir))
                        findings.append(CryptoFinding(
                            algorithm=name,
                            category=cat,
                            quantum_status=status,
                            risk_description=desc,
                            file_path=rel_path,
                            line_number=line_idx,
                            context_snippet=line.strip()[:100],
                        ))

    return findings


def build_cbom_and_report(
    target_dir: Path,
    project_name: str,
    output_dir: Path,
) -> Tuple[Path, Path]:
    """Generates both cbom.json and PQC_READINESS_REPORT.md."""
    output_dir.mkdir(parents=True, exist_ok=True)
    findings = scan_directory_for_crypto(target_dir)

    total_findings = len(findings)
    vulnerable_findings = [f for f in findings if f.quantum_status == "VULNERABLE"]
    degraded_findings = [f for f in findings if f.quantum_status == "DEGRADED"]
    deprecated_findings = [f for f in findings if f.quantum_status == "DEPRECATED"]
    compliant_findings = [f for f in findings if f.quantum_status == "COMPLIANT"]

    # Deduplicate algorithms found
    algorithms_summary = {}
    for f in findings:
        if f.algorithm not in algorithms_summary:
            algorithms_summary[f.algorithm] = {
                "algorithm": f.algorithm,
                "category": f.category,
                "quantum_status": f.quantum_status,
                "count": 0,
                "risk": f.risk_description,
                "locations": [],
            }
        algorithms_summary[f.algorithm]["count"] += 1
        if len(algorithms_summary[f.algorithm]["locations"]) < 5:
            algorithms_summary[f.algorithm]["locations"].append(f"{f.file_path}:{f.line_number}")

    # Compute PQC Readiness Score (0% - 100%)
    # Compliant algorithms add positively; vulnerable/degraded lower score
    if total_findings == 0:
        readiness_score = 100.0
    else:
        score_weight = (len(compliant_findings) * 1.0) / (
            len(compliant_findings) + len(vulnerable_findings) + (len(degraded_findings) * 0.5) + (len(deprecated_findings) * 1.5)
        )
        readiness_score = round(max(0.0, min(100.0, score_weight * 100.0)), 1)

    # 1. Generate CBOM JSON
    cbom = {
        "bomFormat": "CycloneDX-CBOM",
        "specVersion": "1.6",
        "metadata": {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "component": {
                "type": "application",
                "name": project_name,
            },
            "properties": {
                "pqc_readiness_score": readiness_score,
                "total_crypto_instances": total_findings,
                "vulnerable_instances": len(vulnerable_findings),
                "compliant_instances": len(compliant_findings),
                "degraded_instances": len(degraded_findings),
            },
        },
        "cryptoProperties": [
            {
                "algorithm": a["algorithm"],
                "category": a["category"],
                "quantumStatus": a["quantum_status"],
                "occurrences": a["count"],
                "sampleLocations": a["locations"],
                "riskAssessment": a["risk"],
            }
            for a in algorithms_summary.values()
        ],
    }

    cbom_path = output_dir / "cbom.json"
    cbom_path.write_text(json.dumps(cbom, indent=2))

    # 2. Generate Executive Report
    report_md = f"""# Post-Quantum Cryptographic Readiness Audit & CBOM Report
**Project Name:** `{project_name}`  
**Assessment Date:** {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}  
**Framework:** NIST FIPS 203 / 204 / 205 | NSA CNSA 2.0 | OMB M-26-15  
**Executive Readiness Score:** **{readiness_score}% / 100%**

---

## 1. Executive Summary

### 💡 Plain-English Overview (The 30-Second Summary)
Think of encryption like the padlocks on your company's front door.
- **The Problem:** Older digital locks (like RSA, ECDSA, and Diffie-Hellman) have protected websites and customer data for over 20 years. But powerful next-generation computers (quantum computers) will soon be able to pick these locks in seconds.
- **The Government Mandate:** The US Government (White House OMB and NSA) has set mandatory deadlines requiring software and servers to switch to new, unpickable locks (called NIST FIPS 203 ML-KEM and FIPS 204 ML-DSA) starting now through 2027.
- **The Goal of this Audit:** This report inspects your software, counts every security lock you have, and gives you a simple 3-step checklist to upgrade before federal deadlines hit.

### Key Metrics
- **Total Cryptographic Locks Found:** {total_findings}
- **✅ Future-Proof (Post-Quantum Compliant):** {len(compliant_findings)}
- **🚨 Old Locks (Quantum-Vulnerable to Shor's Algorithm):** {len(vulnerable_findings)}
- **⚠️ Weakened Locks (Grover-Degraded):** {len(degraded_findings)}
- **❌ Obsolete / Insecure (Broken Classical Hashes):** {len(deprecated_findings)}

---

## 2. Cryptographic Inventory & Vulnerability Breakdown

| Security Feature | Category | Safety Rating | Found | What This Means in Plain English |
|---|---|---|---|---|
"""
    for a in sorted(algorithms_summary.values(), key=lambda x: (x["quantum_status"] != "VULNERABLE", x["algorithm"])):
        badge = {
            "COMPLIANT": "✅ FUTURE-PROOF",
            "VULNERABLE": "🚨 OLD LOCK (REPLACE)",
            "DEGRADED": "⚠️ WEAKENED",
            "DEPRECATED": "❌ INSECURE",
        }.get(a["quantum_status"], a["quantum_status"])
        report_md += f"| **{a['algorithm']}** | `{a['category']}` | {badge} | {a['count']} | {a['risk']} |\n"

    report_md += """
---

## 3. Compliance Gaps & Government Deadlines Made Simple

1. **How Secret Keys Are Shared (Key Exchange):**
   - *Current State:* If you share passwords using RSA or Diffie-Hellman, attackers can record encrypted traffic today and decrypt it tomorrow ("Harvest Now, Decrypt Later").
   - *Fix:* Switch to hybrid **ML-KEM-768** (NIST FIPS 203).
2. **How Digital Identities Are Verified (Digital Signatures):**
   - *Current State:* Older signatures like standard ECDSA or Ed25519 can be forged once quantum decryption arrives.
   - *Fix:* Upgrade code-signing and token verification to **ML-DSA-65** (NIST FIPS 204).
3. **Federal Government Deadlines (CNSA 2.0 & OMB M-26-15):**
   - Software and cloud services handling federal or sensitive data must support post-quantum cryptography by **January 1, 2027**.
   - Traditional 128-bit encryption (AES-128) must be upgraded to **AES-256** to prevent quantum speedup attacks.

---

## 4. Simple 3-Step Remediation Plan

1. **Step 1: Clean Up Old Junk (Weeks 1–2)**
   - Remove obsolete hashing functions like MD5 and SHA-1.
   - Make sure all web traffic strictly requires TLS 1.3 with strong ciphers.
2. **Step 2: Upgrade Your Encryption to 256-Bit (Month 1)**
   - Upgrade database and file encryption to AES-256-GCM.
   - Turn on hybrid post-quantum key exchange (X25519 + ML-KEM-768) on your web servers.
3. **Step 3: Future-Proof Code Signing (Months 2–3)**
   - Sign your app releases, Docker images, and API tokens with ML-DSA-65.
   - Run this CBOM scan (`cbom.json`) quarterly to make sure no new vulnerabilities creep in.

---
*Generated by QuantumFlex Sovereign Cryptographic Engine (QF-PQC-SPRINT-01).*
"""

    report_path = output_dir / "PQC_READINESS_REPORT.md"
    report_path.write_text(report_md)

    return cbom_path, report_path


def main() -> None:
    parser = argparse.ArgumentParser(description="QuantumFlex PQC Readiness & CBOM Sprint Engine")
    parser.add_argument("--target-dir", type=Path, default=REPO_ROOT, help="Directory to scan (default: repository root)")
    parser.add_argument("--project-name", type=str, default="QuantumFlex System", help="Project label for deliverable")
    parser.add_argument("--out-dir", type=Path, default=REPO_ROOT / "docs" / "evidence" / "pqc_sprint_deliverables", help="Output directory")
    args = parser.parse_args()

    cbom_file, report_file = build_cbom_and_report(
        target_dir=args.target_dir,
        project_name=args.project_name,
        output_dir=args.out_dir,
    )

    print(json.dumps({
        "status": "DELIVERABLE_GENERATED",
        "project": args.project_name,
        "cbom_json": str(cbom_file),
        "report_markdown": str(report_file),
    }, indent=2))


if __name__ == "__main__":
    main()
