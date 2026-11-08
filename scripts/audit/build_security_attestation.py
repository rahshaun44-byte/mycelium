#!/usr/bin/env python3
"""
QuantumFlex Reproducible Security Attestation Builder (Milestone 3 / Priority 4)

Standardized verification process that captures the full cryptographic & environmental
context from a clean or working checkout:
- Git commit SHA
- Pinned OPA version & binary SHA-256
- Python version & virtualenv details
- Dependency hashes (requirements.txt, Cargo.lock)
- Host OS & hardware platform
- Test suite execution results
- Mutation ratchet execution results
- Verification manifest digests

Outputs: `docs/assurance/SECURITY_ATTESTATION_BUILD.json`
"""

import datetime
import hashlib
import json
import os
import platform
import subprocess
import sys
from typing import Any, Dict, Optional

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def sha256_file(filepath: str) -> Optional[str]:
    if not filepath or not os.path.exists(filepath):
        return None
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def get_git_commit() -> str:
    try:
        res = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True)
        return res.stdout.strip()
    except Exception:
        return "UNKNOWN_COMMIT"


def get_opa_details() -> Dict[str, Any]:
    opa_path = os.path.expanduser("~/.local/bin/opa")
    if not os.path.exists(opa_path):
        import shutil
        opa_path = shutil.which("opa")
    
    opa_sha = sha256_file(opa_path) if opa_path else None
    version_output = "UNKNOWN"
    if opa_path:
        try:
            res = subprocess.run([opa_path, "version"], capture_output=True, text=True, timeout=5)
            version_output = res.stdout.strip()
        except Exception:
            pass

    return {
        "path": opa_path,
        "sha256": opa_sha,
        "version_banner": version_output.split("\n")[0] if version_output else "UNKNOWN",
        "pinned_expected_sha256": "dfd5081fc6f930dfeaf2a225e31e616fc227dc0c7b43019b73d6f8fb8a1de1aa",
        "integrity_match": (opa_sha == "dfd5081fc6f930dfeaf2a225e31e616fc227dc0c7b43019b73d6f8fb8a1de1aa")
    }


def main():
    print("Building QuantumFlex Security Attestation...")
    
    commit_sha = get_git_commit()
    opa_info = get_opa_details()
    
    req_path = os.path.join(REPO, "requirements.txt")
    cargo_lock_path = os.path.join(REPO, "quantumflex-telemetry", "Cargo.lock")
    policy_ev_path = os.path.join(REPO, "policy_evidence.json")
    manifest_path = os.path.join(REPO, "docs", "assurance", "INDEPENDENT_VERIFICATION_MANIFEST_v0.4.0.json")

    # Run quick test verification
    pytest_bin = os.path.expanduser("~/.venv/bin/pytest")
    if not os.path.exists(pytest_bin):
        pytest_bin = "pytest"

    test_targets = [
        "tests/test_policy_adversarial_admission.py",
        "tests/test_edge_fault_injection_benchmark.py",
        "tests/test_ast_mutation_engine.py",
        "tests/test_mutation_ratchet.py",
    ]
    
    print(f"Running verification test suites...")
    res = subprocess.run(
        [pytest_bin, "-q", *test_targets],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120
    )
    test_exit_code = res.returncode
    test_summary = res.stdout.strip().split("\n")[-1] if res.stdout else res.stderr.strip()

    # Mutation baseline integrity check
    sys.path.insert(0, REPO)
    from scripts.mutation_ratchet import verify_baseline_integrity
    baseline_ok, baseline_err = verify_baseline_integrity()

    attestation_record = {
        "$schema": "https://quantumflex.org/schemas/security-attestation-build-v1.json",
        "attestation_timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "build_status": "APPROVED" if (test_exit_code == 0 and baseline_ok and opa_info["integrity_match"]) else "FAILED",
        "git": {
            "commit": commit_sha,
            "branch": subprocess.run(["git", "branch", "--show-current"], cwd=REPO, capture_output=True, text=True).stdout.strip()
        },
        "environment": {
            "os": platform.platform(),
            "uname": " ".join(platform.uname()),
            "python_version": sys.version,
            "python_executable": sys.executable
        },
        "compiler_provenance": opa_info,
        "dependency_fingerprints": {
            "requirements_txt_sha256": sha256_file(req_path),
            "telemetry_cargo_lock_sha256": sha256_file(cargo_lock_path)
        },
        "verification_results": {
            "test_suite_exit_code": test_exit_code,
            "test_summary": test_summary,
            "mutation_baseline_integrity": "PASS" if baseline_ok else f"FAIL: {baseline_err}"
        },
        "manifest_hashes": {
            "policy_evidence_json_sha256": sha256_file(policy_ev_path),
            "independent_manifest_v0_4_0_sha256": sha256_file(manifest_path)
        }
    }

    out_file = os.path.join(REPO, "docs", "assurance", "SECURITY_ATTESTATION_BUILD.json")
    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(attestation_record, f, indent=2)
        f.write("\n")

    print(f"Attestation build written to {out_file}")
    print(f"Status: {attestation_record['build_status']}")
    print(f"Tests:  {test_summary}")
    print(f"Commit: {commit_sha}")


if __name__ == "__main__":
    main()
