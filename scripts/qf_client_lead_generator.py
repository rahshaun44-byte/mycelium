#!/usr/bin/env python3
"""scripts/qf_client_lead_generator.py
====================================
QuantumFlex Automated Commercial Lead & Teaser Audit Generator (QF-LEAD-01).

Takes an open-source repository or local client codebase and automatically produces:
  1. A 1-page Plain-English Executive Teaser Audit (`*_TEASER_AUDIT.md`).
  2. A personalized, high-conversion, non-spammy outreach email tailored to the CTO/founder.
  3. Pre-populated live Stripe checkout links for immediate conversion.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.qf_pqc_readiness_sprint import scan_directory_for_crypto

DEFAULT_CHECKOUT_URL = "https://buy.stripe.com/cNibJ1evd3l38qF93DgIo00"  # $499 Audit Link
STARTER_CHECKOUT_URL = "https://buy.stripe.com/3cI5kD0EndZH8qFbbLgIo02"  # $29/mo Guard


def generate_lead_package(
    target_dir: Path,
    client_name: str,
    recipient_name: str = "Engineering Lead",
    out_dir: Path = REPO_ROOT / "docs" / "commercial" / "leads",
) -> Dict[str, str]:
    """Scans target code and generates teaser audit and personalized outreach pitch."""
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = client_name.lower().replace(" ", "_").replace("-", "_")

    findings = scan_directory_for_crypto(target_dir)
    vulnerable = [f for f in findings if f.quantum_status == "VULNERABLE"]
    degraded = [f for f in findings if f.quantum_status == "DEGRADED"]
    deprecated = [f for f in findings if f.quantum_status == "DEPRECATED"]
    compliant = [f for f in findings if f.quantum_status == "COMPLIANT"]

    total_instances = len(findings)
    vulnerable_algs = sorted(list(set(f.algorithm for f in vulnerable)))
    compliant_algs = sorted(list(set(f.algorithm for f in compliant)))

    # Compute a simple score
    if total_instances == 0:
        score = 100.0
    else:
        score_weight = len(compliant) / (len(compliant) + len(vulnerable) + 0.5 * len(degraded) + 1.5 * len(deprecated))
        score = round(max(0.0, min(100.0, score_weight * 100.0)), 1)

    # 1. Generate 1-Page Plain-English Teaser
    teaser_md = f"""# Security Health & Post-Quantum Readiness Teaser: {client_name}
**Prepared for:** {recipient_name} ({client_name})  
**Date:** {time.strftime('%B %d, %Y', time.gmtime())}  
**Assessment Standard:** NIST FIPS 203/204 | NSA CNSA 2.0 | OMB M-26-15  
**Current Readiness Score:** **{score}% / 100%**

---

### 💡 The 30-Second Summary
Think of digital encryption like front door locks on your servers:
- **The Good News:** Your software has **{len(compliant)}** modern cryptographic elements already in place.
- **The Risk:** We detected **{len(vulnerable)}** older digital locks (including `{', '.join(vulnerable_algs) if vulnerable_algs else 'classical primitives'}`) that next-generation quantum computers and advanced decryption tools will soon be able to break in seconds.
- **The Deadline:** The US Government (White House OMB M-26-15 and NSA CNSA 2.0) has mandated that all software handling customer or enterprise data upgrade to unpickable lattice locks (NIST FIPS 203 ML-KEM and FIPS 204 ML-DSA) before 2027.

---

### Quick Inventory Summary

| Category | Status | Found in Code | Why It Matters |
|---|---|---|---|
| **Old Locks (Quantum-Vulnerable)** | 🚨 Needs Upgrade | **{len(vulnerable)}** instances | Attackers can record encrypted traffic today and decrypt it later. |
| **Weakened Encryption (AES-128)** | ⚠️ Upgrade to 256-Bit | **{len(degraded)}** instances | Falls below the federal 128-bit quantum security ceiling. |
| **Obsolete Hashes (MD5/SHA-1)** | ❌ Remove | **{len(deprecated)}** instances | Known classical collision weaknesses. |
| **Future-Proof (Post-Quantum Ready)** | ✅ Compliant | **{len(compliant)}** instances | Fully resistant to next-gen quantum decryption attacks. |

---

### Recommended Next Steps
We can deliver a complete, turn-key **PQC Readiness Sprint & Cryptographic Bill of Materials (CBOM)** for `{client_name}`:
1. Full AST-level cryptographic bill of materials (`cbom.json` in CycloneDX 1.6 format).
2. Step-by-step code remediation guide tailored to your specific framework and language.
3. Official compliance memo you can share with enterprise clients, auditors, and your board.

👉 **Book the Full Audit & Delivery ($499):** [{DEFAULT_CHECKOUT_URL}]({DEFAULT_CHECKOUT_URL})  
*Delivery time: 3 business days.*
"""

    teaser_file = out_dir / f"{slug}_teaser_audit.md"
    teaser_file.write_text(teaser_md)

    # 2. Generate Personalized Plain-English Outreach Email
    email_txt = f"""Subject: Quick post-quantum scan for {client_name} (found {len(vulnerable)} classical locks)

Hi {recipient_name},

I put together a quick, automated security scan across {client_name}'s open-source codebase to check compliance against the new federal post-quantum deadlines (NIST FIPS 203/204 and NSA CNSA 2.0).

Here is the quick 30-second snapshot:
- Current Future-Proof Score: {score}% / 100%
- We found {len(vulnerable)} older cryptographic locks ({', '.join(vulnerable_algs[:3]) if vulnerable_algs else 'RSA/ECDSA'}) that will need migration before 2027 enterprise compliance gates hit.
- On the plus side, you already have {len(compliant)} modern cryptographic components working cleanly.

I compiled a 1-page executive teaser summary for your team (attached / linked). 

If you'd like the complete internal audit—including a full CycloneDX Cryptography Bill of Materials (CBOM) and a 3-step developer remediation roadmap—I can run it across your primary repository and deliver it in 3 business days for a flat $499:
{DEFAULT_CHECKOUT_URL}

No worries either way; hope the 1-page scan is helpful for your 2027 planning!

Best regards,

Rocky
QuantumFlex Sovereign Security Engineering
https://github.com/rahshaun44-byte/mycelium
"""

    email_file = out_dir / f"{slug}_outreach_email.txt"
    email_file.write_text(email_txt)

    return {
        "client": client_name,
        "score": str(score),
        "vulnerable_count": str(len(vulnerable)),
        "teaser_path": str(teaser_file),
        "email_path": str(email_file),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="QuantumFlex Commercial Lead Generator")
    parser.add_argument("--target-dir", type=Path, required=True, help="Path to codebase to scan")
    parser.add_argument("--client-name", type=str, required=True, help="Company or project name")
    parser.add_argument("--recipient-name", type=str, default="Engineering Lead", help="Recipient name or title")
    parser.add_argument("--out-dir", type=Path, default=REPO_ROOT / "docs" / "commercial" / "leads", help="Output directory")
    args = parser.parse_args()

    res = generate_lead_package(
        target_dir=args.target_dir,
        client_name=args.client_name,
        recipient_name=args.recipient_name,
        out_dir=args.out_dir,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
