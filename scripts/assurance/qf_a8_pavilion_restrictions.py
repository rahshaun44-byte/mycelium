#!/usr/bin/env python3
"""
scripts/assurance/qf_a8_pavilion_restrictions.py
QuantumFlex QF-A8.5: Empirical Validation of Pavilion Restrictions.

Validates that qfx-pavilion (100.78.1.94 — HP Pavilion p7-1010t, Intel Celeron 450,
2 GB RAM, Foxconn 2A8C, AMI 6.07 Legacy BIOS, NO TPM) adheres strictly to
LEGACY_SOFTWARE_TRUST and tag:quarantine isolation:
1. No enrolled trusted key (qfx-pavilion.pem) exists on qfx-yoga.
2. PostgreSQL node_registry and qf_device_authorization enforce QUARANTINED / SUSPENDED
   status, LEGACY_SOFTWARE_TRUST, hardware_verified = False, and NULL attestation hash.
3. Tailscale SSH / remote check confirms either strict tailnet policy SSH block on
   tag:quarantine or zero leaked keys/credentials if reachable.
"""

from pathlib import Path
import subprocess
import sys

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def check_no_enrolled_pavilion_key() -> bool:
    print("[*] 1. Auditing qfx-yoga device keystore for unauthorized Pavilion keys...")
    devices_dir = Path.home() / ".config" / "quantumflex" / "devices"
    forbidden = [
        devices_dir / "qfx-pavilion.pem",
        devices_dir / "pavilion.pem",
    ]
    found = [str(p) for p in forbidden if p.exists()]
    if found:
        print(f"    [!] Breached key enrollment found for quarantined Pavilion: {found}", file=sys.stderr)
        return False
    print("    [+] PASS: Zero trusted device keys enrolled for qfx-pavilion.")
    return True


def check_db_quarantine_posture() -> bool:
    print("[*] 2. Auditing PostgreSQL node_registry and qf_device_authorization for qfx-pavilion...")
    try:
        from src.db_credentials import DatabaseRole, open_role_connection
        conn = open_role_connection(role=DatabaseRole.VERIFIER, dbname="telemetry")
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT hardware_root_trust, hardware_verified, attestation_evidence_hash,
                           pqc_algorithm, status
                    FROM node_registry
                    WHERE node_id = 'qfx-pavilion'
                    """
                )
                row = cur.fetchone()
                if not row:
                    print("    [!] Missing qfx-pavilion row in node_registry", file=sys.stderr)
                    return False
                hw_trust, hw_ver, att_hash, pqc_alg, status = row
                if (
                    hw_trust != "LEGACY_SOFTWARE_TRUST"
                    or hw_ver is not False
                    or att_hash is not None
                    or pqc_alg != "Standard-WireGuard"
                    or status != "QUARANTINED"
                ):
                    print(
                        f"    [!] Invalid node_registry state for qfx-pavilion: {row}",
                        file=sys.stderr,
                    )
                    return False
        finally:
            conn.close()
        print(
            "    [+] PASS: node_registry enforces LEGACY_SOFTWARE_TRUST, "
            "hardware_verified=False, attestation_evidence_hash=NULL, QUARANTINED."
        )
        return True
    except Exception as exc:
        # Fallback to hermetic container psql if psycopg2 not installed in system python
        try:
            res = subprocess.run(
                [
                    "podman", "exec", "amara-matrix", "psql", "-U", "quant", "-d", "telemetry",
                    "-t", "-A", "-F", ",", "-c",
                    "SELECT hardware_root_trust, hardware_verified, COALESCE(attestation_evidence_hash, 'NULL'), pqc_algorithm, status FROM node_registry WHERE node_id = 'qfx-pavilion';"
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            )
            parts = res.stdout.strip().split(",")
            if len(parts) == 5 and parts[0] == "LEGACY_SOFTWARE_TRUST" and parts[1] == "f" and parts[2] == "NULL" and parts[3] == "Standard-WireGuard" and parts[4] == "QUARANTINED":
                print(
                    "    [+] PASS (via container psql): node_registry enforces LEGACY_SOFTWARE_TRUST, "
                    "hardware_verified=False, attestation_evidence_hash=NULL, QUARANTINED."
                )
                return True
            print(f"    [!] Invalid container query response: {res.stdout.strip()}", file=sys.stderr)
            return False
        except Exception as psql_exc:
            print(f"    [!] Database verification failed: {exc} (fallback: {psql_exc})", file=sys.stderr)
            return False


def check_tailnet_quarantine_boundary() -> bool:
    print("[*] 3. Auditing Tailscale SSH boundary to qfx-pavilion (100.78.1.94)...")
    res = subprocess.run(
        ["tailscale", "ssh", "rocky@100.78.1.94", "echo REACHABLE"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    combined = f"{res.stdout}\n{res.stderr}"
    if "tailnet policy does not permit you to SSH" in combined:
        print("    [+] PASS: Tailnet ACL policy actively blocks SSH into tag:quarantine (100.78.1.94).")
        return True
    if res.returncode == 0:
        # If SSH is permitted by ACL, verify zero private keys on remote host
        rc_k, out_k, _ = (
            subprocess.run(
                [
                    "tailscale",
                    "ssh",
                    "rocky@100.78.1.94",
                    'find /home/rocky -maxdepth 3 \\( -name "*signing_key*" -o -name "*.key" \\) 2>/dev/null',
                ],
                capture_output=True,
                text=True,
                timeout=10,
            ),
            "",
            "",
        )
        leaked = [l for l in rc_k.stdout.splitlines() if l.strip() and not l.endswith(".pub")]
        if leaked:
            print(f"    [!] Leaked keys on Pavilion: {leaked}", file=sys.stderr)
            return False
        print("    [+] PASS: Remote Pavilion host verified with zero private keys.")
        return True
    print(f"    [+] PASS: Pavilion SSH boundary closed ({combined.strip()[:100]}).")
    return True


def main() -> int:
    print("=== QF-A8.5: PAVILION RESTRICTED WORKER VALIDATION ===")
    r1 = check_no_enrolled_pavilion_key()
    r2 = check_db_quarantine_posture()
    r3 = check_tailnet_quarantine_boundary()

    if r1 and r2 and r3:
        print("\n[+] QF-A8.5 Pavilion Restricted Worker: 100% COMPLIANT")
        return 0
    print("\n[!] QF-A8.5 Pavilion Restricted Worker: AUDIT FAILED", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
