#!/usr/bin/env python3
"""
QuantumFlex Mutation Baseline Authorization Tool (Stage 6.5 / M3.1)

Authorizes and cryptographically anchors `sentinel/policies/mutation_baseline.json`
by calculating its canonical SHA-256 hash along with the verified AST mutation engine
and OPA pinned binary digest, writing `mutation_baseline.attestation.json`.

Usage:
    python3 scripts/authorize_mutation_baseline.py [--force]
"""

import argparse
import datetime
import hashlib
import json
import os
import sys
from typing import Dict, Any

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLICY_DIR = os.path.join(REPO, "sentinel", "policies")
BASELINE_PATH = os.path.join(POLICY_DIR, "mutation_baseline.json")
ATTESTATION_PATH = os.path.join(POLICY_DIR, "mutation_baseline.attestation.json")
ENGINE_PATH = os.path.join(REPO, "scripts", "ast_mutation_engine.py")

PINNED_OPA_SHA256 = "dfd5081fc6f930dfeaf2a225e31e616fc227dc0c7b43019b73d6f8fb8a1de1aa"


def compute_file_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def authorize_baseline(force: bool = False) -> int:
    if not os.path.exists(BASELINE_PATH):
        print(f"ERROR: Baseline file not found: {BASELINE_PATH}", file=sys.stderr)
        return 2

    if not os.path.exists(ENGINE_PATH):
        print(f"ERROR: Engine file not found: {ENGINE_PATH}", file=sys.stderr)
        return 2

    with open(BASELINE_PATH, "r", encoding="utf-8") as f:
        try:
            baseline_data = json.load(f)
        except Exception as e:
            print(f"ERROR: Invalid JSON in {BASELINE_PATH}: {e}", file=sys.stderr)
            return 2

    # Verify data structure
    policy_summary = {}
    for policy_name, entry in sorted(baseline_data.items()):
        if not isinstance(entry, dict) or "max_survived" not in entry:
            print(f"ERROR: Invalid entry for {policy_name}: {entry}", file=sys.stderr)
            return 2
        val = entry["max_survived"]
        if not isinstance(val, int) or val < 0:
            print(f"ERROR: max_survived for {policy_name} must be non-negative integer, got {val}", file=sys.stderr)
            return 2
        policy_summary[policy_name] = val

    baseline_hash = compute_file_sha256(BASELINE_PATH)
    engine_hash = compute_file_sha256(ENGINE_PATH)

    attestation: Dict[str, Any] = {
        "$schema": "https://quantumflex.org/schemas/mutation-baseline-attestation-v1.json",
        "attestation_version": "1.0.0",
        "baseline_file": "mutation_baseline.json",
        "baseline_sha256": baseline_hash,
        "engine_file": "scripts/ast_mutation_engine.py",
        "engine_sha256": engine_hash,
        "opa_pinned_sha256": PINNED_OPA_SHA256,
        "total_policies": len(policy_summary),
        "authorized_by": "Rahshaun Chambers (Rocky)",
        "authorization_timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "policies": policy_summary,
    }

    with open(ATTESTATION_PATH, "w", encoding="utf-8") as f:
        json.dump(attestation, f, indent=2)
        f.write("\n")

    print(f"Successfully authorized mutation baseline at {ATTESTATION_PATH}")
    print(f"Baseline SHA-256: {baseline_hash}")
    print(f"Engine SHA-256:   {engine_hash}")
    print(f"Policies bound:   {len(policy_summary)}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Authorize and anchor mutation baseline.")
    parser.add_argument("--force", action="store_true", help="Force update attestation")
    args = parser.parse_args()
    sys.exit(authorize_baseline(args.force))


if __name__ == "__main__":
    main()
