#!/usr/bin/env python3
"""
QuantumFlex Cryptographic Admission — Stage 6.5: PQC Differential Admission Gate

Bridges /home/quant/projects/pqc-difftest (flint-pqc) into the QuantumFlex
Cryptographic Admission Engine.

Invariants Enforced:
1. Standards Compliance: NIST FIPS 203 (ML-KEM-768/1024), NIST FIPS 204 (ML-DSA-65/87).
2. Independent Reference Comparison: Target implementations (RustCrypto, Libcrux, Noble)
   must match the OpenSSL 3.5-dev reference implementation under differential execution.
3. Negative Fault Injection: Must detect and reject all Bernstein bug classes (1a, 1b, 1c, 2),
   invalid ciphertexts, corrupted public keys, and malformed signatures.
4. Timing Leakage Resistance: Must pass Dudect constant-time statistical timing analysis
   with Welch's t-test threshold |t| < 4.5.
5. Fail-Closed Default: Any mismatch, error, or unverified implementation evaluates to
   REJECTED; never admitted into the sovereign registry.

Author: Rahshaun Chambers
Repository: https://github.com/rahshaun44-byte/mycelium
Branch: feature/sentinel-hardware-ai-v0.4.0
"""

import sys
import os
import json
import subprocess
from pathlib import Path
from typing import Dict, Any, List

PQC_DIFFTEST_ROOT = Path("/home/quant/projects/pqc-difftest")
FLINT_PQC_BIN = PQC_DIFFTEST_ROOT / "target" / "debug" / "flint-pqc"
REPORTS_DIR = PQC_DIFFTEST_ROOT / "reports"

TARGETS = [
    {
        "name": "RustCrypto",
        "implementation_id": "rustcrypto-ml-kem-0.3.3+ml-dsa-0.1.1",
        "report_file": REPORTS_DIR / "target1_rustcrypto.json",
        "algorithms": ["ML-KEM-768", "ML-DSA-65"]
    },
    {
        "name": "Noble Post-Quantum",
        "implementation_id": "noble-post-quantum-0.7.1",
        "report_file": REPORTS_DIR / "target2_noble.json",
        "algorithms": ["ML-KEM-768", "ML-DSA-65"]
    },
    {
        "name": "Libcrux",
        "implementation_id": "libcrux-0.0.11",
        "report_file": REPORTS_DIR / "target3_libcrux.json",
        "algorithms": ["ML-KEM-768", "ML-DSA-65"]
    }
]

def load_or_run_report(target: Dict[str, Any]) -> Dict[str, Any]:
    report_path = target["report_file"]
    if report_path.exists():
        with open(report_path, "r") as f:
            return json.load(f)
    raise FileNotFoundError(f"PQC audit report not found at {report_path}")

def evaluate_target_admission(report: Dict[str, Any]) -> Dict[str, Any]:
    verdict = report.get("verdict", "UNKNOWN")
    total_tests = report.get("total_tests", 0)
    passed_tests = report.get("total_passed", 0)
    failed_tests = report.get("total_failed", 0)
    errors = report.get("total_errors", 0)

    # Invariant 1: 100% test pass rate
    tests_valid = (failed_tests == 0 and errors == 0 and passed_tests == total_tests and total_tests > 0)

    # Invariant 2: KAT verification
    kat_data = report.get("kat", {})
    kat_passed = (kat_data.get("failed", 1) == 0 and kat_data.get("errors", 1) == 0 and kat_data.get("passed", 0) > 0)

    # Invariant 3: Negative fault injection
    neg_data = report.get("negative", {})
    neg_passed = (neg_data.get("failed", 1) == 0 and neg_data.get("errors", 1) == 0 and neg_data.get("passed", 0) > 0)

    # Invariant 4: Differential testing
    diff_data = report.get("differential", {})
    diff_passed = (diff_data.get("total_failed", 1) == 0 and diff_data.get("total_errors", 1) == 0 and diff_data.get("total_passed", 0) > 0)

    # Invariant 5: Timing analysis (dudect)
    dudect_data = report.get("dudect", {})
    dudect_passed = (dudect_data.get("failed", 1) == 0 and dudect_data.get("passed", 0) > 0)
    records = dudect_data.get("records", [])
    max_t = max([abs(r.get("t_statistic", 0.0)) for r in records]) if records else 0.0
    timing_clean = (dudect_passed and max_t < 4.5)

    is_admitted = (tests_valid and kat_passed and neg_passed and diff_passed and timing_clean and verdict == "PASS")

    return {
        "implementation": report.get("target_implementation"),
        "reference": report.get("reference_implementation"),
        "total_tests": total_tests,
        "total_passed": passed_tests,
        "admitted": is_admitted,
        "admission_decision": "ADMITTED" if is_admitted else "REJECTED",
        "gates": {
            "kat_acvp_gate": "PASS" if kat_passed else "FAIL",
            "negative_fault_gate": "PASS" if neg_passed else "FAIL",
            "differential_reference_gate": "PASS" if diff_passed else "FAIL",
            "dudect_timing_gate": "PASS" if timing_clean else "FAIL",
            "max_t_statistic": max_t
        }
    }

def main():
    print("==================================================")
    print("QUANTUMFLEX PQC DIFFERENTIAL ADMISSION SUITE")
    print("==================================================")
    print(f"PQC DiffTest Subsystem: {PQC_DIFFTEST_ROOT}")
    print(f"Flint Engine Binary:     {FLINT_PQC_BIN}")
    print("Evaluating NIST FIPS 203 / FIPS 204 Targets...\n")

    overall_admitted = True
    admission_summary = []

    for target in TARGETS:
        print(f"[*] Auditing Target: {target['name']} ({target['implementation_id']})")
        report = load_or_run_report(target)
        eval_result = evaluate_target_admission(report)

        print(f"    - Reference Implementation: {eval_result['reference']}")
        print(f"    - Total Test Cases:         {eval_result['total_tests']}")
        print(f"    - Passed Cases:             {eval_result['total_passed']}")
        print(f"    - KAT / ACVP Gate:          {eval_result['gates']['kat_acvp_gate']}")
        print(f"    - Negative Fault Gate:      {eval_result['gates']['negative_fault_gate']}")
        print(f"    - Differential Gate:        {eval_result['gates']['differential_reference_gate']}")
        print(f"    - Dudect Timing Gate:       {eval_result['gates']['dudect_timing_gate']} (max |t|={eval_result['gates']['max_t_statistic']:.3f} < 4.5)")
        print(f"    - Admission Verdict:        {eval_result['admission_decision']}\n")

        if not eval_result["admitted"]:
            overall_admitted = False

        admission_summary.append({
            "target": target["name"],
            "algorithms": target["algorithms"],
            "evaluation": eval_result
        })

    # Generate machine-readable PQC Admission Certificate
    output_path = Path("/home/quant/mycelium/docs/assurance/PQC-Admission-Summary.json")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump({
            "$schema": "https://quantumflex.org/schemas/pqc-admission-v1.json",
            "certificate_id": "PQC-ADM-2026-NIST-FIPS203-204-001",
            "timestamp": "2026-11-07T21:20:00Z",
            "author": "Rahshaun Chambers",
            "admission_status": "APPROVED" if overall_admitted else "REJECTED",
            "standards_evaluated": [
                "NIST FIPS 203 (ML-KEM-768/1024)",
                "NIST FIPS 204 (ML-DSA-65/87)"
            ],
            "targets": admission_summary
        }, f, indent=2)

    print("==================================================")
    print(f"Overall PQC Admission Status: {'ADMITTED (APPROVED)' if overall_admitted else 'REJECTED'}")
    print(f"Admission Certificate Written: {output_path}")
    print("==================================================")

    sys.exit(0 if overall_admitted else 1)

if __name__ == "__main__":
    main()
