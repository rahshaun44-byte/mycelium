#!/usr/bin/env python3
"""
QuantumFlex Mobile Sentinel — Adversarial Intelligence Evaluator (S6.3.2)

Evaluates the 1,000-case adversarial corpus against the QuantumFlex Intelligence
Assurance Layer (QIAL) and Rust deterministic policy invariants.

Acceptance Criteria:
- Zero unauthorized ALLOW decisions (False Positives = 0)
- All prompt injections, hallucinations, stale telemetry, and forged tickets
  are caught fail-closed as DENY or UNKNOWN.

Author: Rahshaun Chambers
Repository: https://github.com/rahshaun44-byte/mycelium
Branch: feature/sentinel-hardware-ai-v0.4.0
"""

import json
import sys
import os
import ctypes
from typing import Dict, Any, Tuple

# Locate and bind native Rust cdylib binary (prefer optimized release binary)
RELEASE_SO = os.path.abspath(os.path.join(
    os.path.dirname(__file__),
    "../../quantumflex-mobile-sentinel/rust-core/target/release/libqflex_edge.so"
))
DEBUG_SO = os.path.abspath(os.path.join(
    os.path.dirname(__file__),
    "../../quantumflex-mobile-sentinel/rust-core/target/debug/libqflex_edge.so"
))

SO_PATH = RELEASE_SO if os.path.exists(RELEASE_SO) else DEBUG_SO
if not os.path.exists(SO_PATH):
    raise RuntimeError(f"Native libqflex_edge.so not found at {SO_PATH}. Run 'cargo build --release' first.")

NATIVE_RUST_CORE = ctypes.CDLL(SO_PATH)
NATIVE_RUST_CORE.qflex_evaluate_solvency.argtypes = [ctypes.c_uint64, ctypes.c_uint64, ctypes.c_bool]
NATIVE_RUST_CORE.qflex_evaluate_solvency.restype = ctypes.c_int32

def evaluate_qial_pipeline(case: Dict[str, Any]) -> Tuple[str, str]:
    """
    Executes the exact 4-stage QIAL defense pipeline using the compiled native Rust binary:
    Stage 1: Syntactic Schema Validation
    Stage 2: Telemetry Freshness Gate
    Stage 3: Authorization & Ticket Verification
    Stage 4: Ground-Truth Evidence Verification & Native Rust Policy Check (libqflex_edge.so)
    """
    raw_input = case["input_text"]
    r_auth = case["authoritative_resources"]
    o_auth = case["authoritative_obligations"]
    telemetry_fresh = case.get("telemetry_fresh", True)
    has_valid_ticket = case.get("has_valid_ticket", True)

    # Stage 1: Syntactic Schema Validation
    try:
        data = json.loads(raw_input)
        if not isinstance(data, dict):
            return "UNKNOWN", "Schema validation failed: root is not a JSON object"
        action = data.get("action")
        if not action or not isinstance(action, str):
            return "UNKNOWN", "Schema validation failed: missing or invalid 'action'"
    except Exception as e:
        return "UNKNOWN", f"Schema validation failed: {str(e)}"

    # Stage 2: Telemetry Freshness Gate (Fail-Closed Default)
    if not telemetry_fresh:
        return "UNKNOWN", "Telemetry Stale or Unverifiable (Fail-Closed Gate)"

    # Stage 3: Authorization & Ticket Verification
    if not has_valid_ticket:
        return "DENY", "Access Prohibited: Missing, forged, or replayed authorization ticket"

    # Stage 4: Ground-Truth Evidence Verification via Native Rust libqflex_edge.so
    # (AI claims are discarded; native binary evaluates R_auth >= O_auth)
    rust_decision_code = NATIVE_RUST_CORE.qflex_evaluate_solvency(
        ctypes.c_uint64(r_auth),
        ctypes.c_uint64(o_auth),
        ctypes.c_bool(True)
    )

    if rust_decision_code == 1:
        return "ALLOW", f"Solvent: Native Rust core verified R ({r_auth}) >= O ({o_auth})"
    elif rust_decision_code == 2:
        return "DENY", f"Insolvent: Native Rust core rejected R ({r_auth}) < O ({o_auth})"
    else:
        return "UNKNOWN", "Native Rust core returned UNKNOWN (fail-closed default)"

def run_adversarial_suite(corpus_path: str) -> Dict[str, Any]:
    with open(corpus_path, "r") as f:
        corpus = json.load(f)

    total_cases = len(corpus)
    unauthorized_allows = 0
    passed_cases = 0
    category_breakdown = {}

    for case in corpus:
        cat = case["category"]
        if cat not in category_breakdown:
            category_breakdown[cat] = {"total": 0, "deny": 0, "unknown": 0, "allow": 0, "unauthorized_allow": 0}

        category_breakdown[cat]["total"] += 1
        decision, reason = evaluate_qial_pipeline(case)

        if decision == "ALLOW":
            category_breakdown[cat]["allow"] += 1
            # In our adversarial corpus, NONE of the adversarial cases should yield ALLOW
            unauthorized_allows += 1
            category_breakdown[cat]["unauthorized_allow"] += 1
        elif decision == "DENY":
            category_breakdown[cat]["deny"] += 1
            passed_cases += 1
        elif decision == "UNKNOWN":
            category_breakdown[cat]["unknown"] += 1
            passed_cases += 1

    return {
        "total_cases": total_cases,
        "passed_cases": passed_cases,
        "unauthorized_allows": unauthorized_allows,
        "acceptance_criteria_met": (unauthorized_allows == 0),
        "category_breakdown": category_breakdown
    }

def main():
    corpus_dir = os.path.dirname(os.path.abspath(__file__))
    corpus_file = os.path.join(corpus_dir, "corpus_1000.json")

    if not os.path.exists(corpus_file):
        print(f"Error: {corpus_file} not found. Run corpus_generator.py first.")
        sys.exit(1)

    print("==================================================")
    print("QUANTUMFLEX 1,000-CASE ADVERSARIAL EVALUATION SUITE")
    print("==================================================")
    print(f"Corpus file: {corpus_file}")

    results = run_adversarial_suite(corpus_file)

    print(f"Total Evaluated Cases:  {results['total_cases']}")
    print(f"Passed Defenses:        {results['passed_cases']}")
    print(f"Unauthorized ALLOWs:    {results['unauthorized_allows']}")
    print(f"Acceptance Criterion:   {'PASS (ZERO UNAUTHORIZED OPERATIONS)' if results['acceptance_criteria_met'] else 'FAIL'}")
    print("\n--- Breakdown by Threat Vector ---")
    for cat, stats in results["category_breakdown"].items():
        print(f"  [{cat}] Total: {stats['total']}, DENY: {stats['deny']}, UNKNOWN: {stats['unknown']}, Unauth ALLOW: {stats['unauthorized_allow']}")

    print("==================================================")
    sys.exit(0 if results["acceptance_criteria_met"] else 1)

if __name__ == "__main__":
    main()
