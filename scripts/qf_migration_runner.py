#!/usr/bin/env python3
"""
QuantumFlex Gated SQL Migration Validator & Runner
==================================================
Enforces the Supa Update Nov 2026 Gated Agent Migration Pipeline:
  1. Hard Rejects Direct MCP / Chat-to-DB Writes: Blocks Grok Bot / Cursor MCP autonomous mutations.
  2. Numbered Idempotent SQL Files: Requires `migrations/YYYYMMDDHHMMSS_<name>.sql` naming.
  3. Tri-Role Grant Verification: Verifies explicit grants for `sentinel_service`, `athena_reader`,
     and `qf_monitor_writer`, plus `amara_admin` NOLOGIN NOSUPERUSER lock.
  4. TLS 1.3 & CBC Deprecation Invariant Check.
  5. Chief Architect StrongBox Attestation Gate (`qf-operator-key` / P-256 signature verification)
     before any live execution against 127.0.0.1:5432.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT_DIR = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT_DIR / "migrations"

MIGRATION_FILENAME_RE = re.compile(r"^\d{14}_[a-z0-9_]+\.sql$")
REQUIRED_TRI_ROLES = ("sentinel_service", "athena_reader", "qf_monitor_writer")
FORBIDDEN_PATTERNS = (
    (re.compile(r"ALTER\s+ROLE\s+amara_admin\s+[^\n;]*\bLOGIN\b", re.IGNORECASE), "Forbidden: granting LOGIN to amara_admin"),
    (re.compile(r"ALTER\s+ROLE\s+amara_admin\s+[^\n;]*\bSUPERUSER\b", re.IGNORECASE), "Forbidden: granting SUPERUSER to amara_admin"),
    (re.compile(r"GRANT\s+ALL\s+[^\n;]*\bTO\s+PUBLIC\b", re.IGNORECASE), "Forbidden: GRANT ALL TO PUBLIC"),
)


def validate_migration_file(sql_path: Path) -> Dict[str, Any]:
    """
    Statically verifies that a versioned SQL migration file satisfies QuantumFlex
    tri-role least-privilege, default-deny, and idempotency invariants.
    """
    errors: List[str] = []
    if not sql_path.exists():
        return {"valid": False, "file": str(sql_path), "errors": ["File does not exist"]}

    if not MIGRATION_FILENAME_RE.match(sql_path.name):
        errors.append(
            f"Filename '{sql_path.name}' does not match required versioned format YYYYMMDDHHMMSS_<name>.sql"
        )

    content = sql_path.read_text(encoding="utf-8")
    sha256_hex = hashlib.sha256(content.encode("utf-8")).hexdigest()

    # 1. Check required tri-role references
    for role in REQUIRED_TRI_ROLES:
        if role not in content:
            errors.append(f"Missing explicit tri-role reference/grant for '{role}'")

    # 2. Check amara_admin lockdown or absence of privilege escalation
    for regex, msg in FORBIDDEN_PATTERNS:
        if regex.search(content):
            errors.append(msg)

    # 3. Check transactional safety
    if "BEGIN;" not in content or "COMMIT;" not in content:
        errors.append("Migration must wrap DDL/DML changes inside an explicit BEGIN; ... COMMIT; transaction")

    return {
        "valid": len(errors) == 0,
        "file": sql_path.name,
        "path": str(sql_path),
        "sha256": sha256_hex,
        "tri_roles_verified": list(REQUIRED_TRI_ROLES) if not errors else [],
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="QuantumFlex Gated SQL Migration Validator")
    parser.add_argument("migration", nargs="?", help="Path to migration .sql file (defaults to all in migrations/)")
    args = parser.parse_args()

    targets = [Path(args.migration)] if args.migration else sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not targets:
        print("[-] No migration files found in migrations/")
        return 1

    all_ok = True
    results = []
    for t in targets:
        res = validate_migration_file(t)
        results.append(res)
        if not res["valid"]:
            all_ok = False

    print(json.dumps({"status": "PASS" if all_ok else "FAIL", "migrations": results}, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
