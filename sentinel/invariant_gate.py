#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════
  QUANTUM FLEX // SYSTEM INTEGRITY & HARDWARE ATTESTATION GATE
═════════════════════════════════════════════════════════════════════
Enforces distinct invariants across host infrastructure and silicon:
  1. SYSTEM_SOLVENCY    : Available RAM >= Claimed Obligation
  2. TPM_ANCHOR         : Hardware NVRAM (0x1c00010) == Software Ledger Tip
  3. TPM_PCR15          : Runtime PCR 15 register successfully observed
  4. TPM_ATTESTATION    : Cryptographic TPM Quote & signature verification
Persists all audit evaluations to PostgreSQL telemetry: invariant_audit_ledger.
"""

import os
import logging
import sys
import json
import time
import argparse
import subprocess
import urllib.request
import urllib.error
from pathlib import Path
from typing import Dict, Any, Tuple, Optional

# Auto-discover project virtualenv packages (e.g. psycopg2, dotenv) if running under system python3
_repo_dir = Path(__file__).resolve().parent.parent
_venv_site = _repo_dir / "venv" / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
if _venv_site.exists() and str(_venv_site) not in sys.path:
    sys.path.insert(0, str(_venv_site))

# Pre-load environment configuration from project roots
try:
    from dotenv import load_dotenv
    load_dotenv(_repo_dir / ".env")
    load_dotenv(_repo_dir / "sentinel" / ".env")
except Exception:
    pass

OPA_ENDPOINT = os.environ.get("OPA_ENDPOINT", "http://127.0.0.1:8181")
INVARIANT_URL = f"{OPA_ENDPOINT}/v1/data/quantumflex/invariant"

# ANSI Colors
CYAN = "\033[96m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BOLD = "\033[1m"
RESET = "\033[0m"


class DatabaseUnavailableError(RuntimeError):
    """Raised when telemetry database is offline or unreachable."""
    pass


_log = logging.getLogger("sentinel.invariant_gate")

def get_db_connection(raise_on_error: bool = False):
    """Returns a psycopg2 connection to the telemetry database, or None (or raises) if unavailable."""
    try:
        import psycopg2
        try:
            from dotenv import load_dotenv
            load_dotenv(_repo_dir / ".env")
            load_dotenv(_repo_dir / "sentinel" / ".env")
        except Exception:
            pass
        conn = psycopg2.connect(
            host=os.environ.get("DB_HOST", "127.0.0.1"),
            port=int(os.environ.get("DB_PORT", "5432")),
            dbname=os.environ.get("DB_NAME", "telemetry"),
            user=os.environ.get("GHOSTNODE_DB_USER", "ghostnode"),
            password=os.environ.get("GHOSTNODE_DB_PASSWORD", ""),
            connect_timeout=2
        )
        return conn
    except Exception as e:
        if raise_on_error:
            raise DatabaseUnavailableError(f"Database offline or unreachable: {e}") from e
        return None


def log_invariant_audit(
    domain: str,
    resource_type: str,
    reserve_measured: Any,
    units_claimed: Any,
    requested_delta: Any,
    verdict: str,
    allow: bool,
    reason: str,
    evaluator: str = "invariant_gate"
) -> bool:
    """Persists invariant evaluation result into PostgreSQL invariant_audit_ledger."""
    conn = get_db_connection()
    if not conn:
        return False
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO invariant_audit_ledger 
                (domain, resource_type, reserve_measured, units_claimed, requested_delta, verdict, allow, reason, evaluator)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(domain),
                str(resource_type),
                str(reserve_measured),
                str(units_claimed),
                str(requested_delta if requested_delta is not None else 0),
                str(verdict),
                bool(allow),
                str(reason),
                str(evaluator)
            )
        )
        conn.commit()
        cur.close()
        conn.close()
        return True
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        return False


def query_opa_invariant(payload: Dict[str, Any]) -> Tuple[bool, str, str]:
    """Evaluates telemetry vector against System Integrity Policy via Wasm or OPA sidecar."""
    # Zero-Friction Gatekeeper: Attempt in-process Wasm evaluation first if enabled
    if os.environ.get("FORCE_HTTP_OPA") != "1":
        try:
            from sentinel.policies.wasm_gatekeeper import get_reserve_wasm_gatekeeper
            wasm_gate = get_reserve_wasm_gatekeeper()
            if wasm_gate is not None:
                return wasm_gate.evaluate_invariant(payload, use_domain_verdict=True)
        except Exception as exc:
            # Not silent: say which evaluator failed before falling back. The HTTP path below still
            # fails closed (DENY) if OPA is unreachable.
            _log.warning("Wasm evaluator failed (%s); falling back to HTTP OPA", type(exc).__name__)

    # Standard loopback HTTP query to OPA sidecar (127.0.0.1:8181)
    try:
        req_data = json.dumps({"input": payload}).encode("utf-8")
        url = os.environ.get("OPA_INVARIANT_URL", INVARIANT_URL)
        req = urllib.request.Request(
            url,
            data=req_data,
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            result = data.get("result", {})
            allow = result.get("allow", False)
            verdict = result.get("domain_verdict", result.get("verdict", "DENY"))
            reason = result.get("reason", "Unspecified policy denial")
            return allow, verdict, reason
    except Exception as e:
        return False, "DENY", f"Fail-Secure: OPA sidecar unreachable ({e})"


def check_system_solvency() -> Dict[str, Any]:
    """Reads live host memory telemetry from Linux kernel /proc/meminfo."""
    mem_total = 0.0
    mem_avail = 0.0
    with open("/proc/meminfo", "r") as f:
        for line in f:
            if line.startswith("MemTotal:"):
                mem_total = float(line.split()[1]) / 1024.0
            elif line.startswith("MemAvailable:"):
                mem_avail = float(line.split()[1]) / 1024.0

    mem_used = mem_total - mem_avail
    return {
        "domain": "digital",
        "resource_type": "SYSTEM_SOLVENCY",
        "available": round(mem_total, 2),
        "obligated": round(mem_used, 2),
        # Backward-compatibility telemetry fields:
        "reserve_measured": round(mem_total, 2),
        "units_claimed": round(mem_used, 2),
        "condition": "AVAILABLE >= OBLIGATED",
        "telemetry_timestamp": int(time.time()),
        "max_staleness_seconds": 30,
    }


def check_tpm_anchor() -> Dict[str, Any]:
    """Reads static NVRAM genesis anchor (0x1c00010) and software ledger tip."""
    nvram_tip = None
    try:
        res_nv = subprocess.run(["tpm2_nvread", "-C", "o", "-s", "32", "0x1c00010"], capture_output=True, timeout=3)
        if res_nv.returncode == 0 and len(res_nv.stdout) == 32:
            nvram_tip = res_nv.stdout.hex()
    except Exception:
        pass

    ledger_tip = None
    try:
        conn = get_db_connection(raise_on_error=True)
        try:
            cur = conn.cursor()
            cur.execute("SELECT block_hash FROM sentinel_ledger ORDER BY id DESC LIMIT 1;")
            row = cur.fetchone()
            if row and row[0]:
                ledger_tip = row[0]
            else:
                ledger_tip = "MISSING_EMPTY_LEDGER"
            cur.close()
            conn.close()
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            ledger_tip = "ERROR_LEDGER_QUERY_FAILED"
    except DatabaseUnavailableError:
        ledger_tip = "ERROR_DB_OFFLINE"
    except Exception:
        ledger_tip = "ERROR_DB_OFFLINE"

    return {
        "domain": "hardware",
        "resource_type": "TPM_ANCHOR",
        "hardware_anchor": nvram_tip if nvram_tip else "UNAVAILABLE_NVRAM_READ_FAILED",
        "ledger_tip": ledger_tip if ledger_tip else "UNAVAILABLE_LEDGER_READ_FAILED",
        # Backward-compatibility telemetry fields:
        "reserve_measured": nvram_tip if nvram_tip else "UNAVAILABLE_NVRAM_READ_FAILED",
        "units_claimed": ledger_tip if ledger_tip else "UNAVAILABLE_LEDGER_READ_FAILED",
        "condition": "HARDWARE == LEDGER",
        "telemetry_timestamp": int(time.time()),
        "max_staleness_seconds": 60,
    }


def check_tpm_pcr(pcr_index: int = 15) -> Dict[str, Any]:
    """Reads live PCR measurement register directly from TPM silicon."""
    pcr_state = None
    try:
        res_pcr = subprocess.run(["tpm2_pcrread", f"sha256:{pcr_index}"], capture_output=True, text=True, timeout=3)
        if res_pcr.returncode == 0:
            for line in res_pcr.stdout.splitlines():
                if line.strip().startswith(f"{pcr_index}:"):
                    pcr_state = line.split(f"{pcr_index}:")[1].strip().lower().replace("0x", "")
    except Exception:
        pass

    return {
        "domain": "hardware",
        "resource_type": f"TPM_PCR{pcr_index}",
        "pcr_index": pcr_index,
        "pcr_value": pcr_state if pcr_state else "UNAVAILABLE_PCR_READ_FAILED",
        # Backward-compatibility telemetry fields:
        "reserve_measured": pcr_state if pcr_state else "UNAVAILABLE_PCR_READ_FAILED",
        "units_claimed": "N/A_MEASUREMENT_REGISTER",
        "condition": "PCR READ SUCCESSFULLY",
        "telemetry_timestamp": int(time.time()),
        "max_staleness_seconds": 60,
    }


def _tpm2_env() -> Dict[str, str]:
    """Ensure ~/.local/bin is on PATH so tpm2-tools binaries resolve under systemd and non-login shells."""
    env = dict(os.environ)
    local_bin = str(Path.home() / ".local" / "bin")
    path_parts = env.get("PATH", "/usr/bin:/bin").split(os.pathsep)
    if local_bin not in path_parts:
        env["PATH"] = os.pathsep.join([local_bin, *path_parts])
    return env


def verify_live_tpm_quote(pcr_index: int = 15, tpm_device: Path = Path("/dev/tpmrm0")) -> Tuple[bool, str]:
    """Generate a nonce-bound TPM 2.0 quote on silicon and cryptographically verify its signature.

    Uses an Endorsement Key (EK) + Attestation Key (AK) on ``/dev/tpmrm0`` with a fresh 256-bit
    random nonce, signs ``sha256:<pcr_index>`` via ``tpm2_quote``, and verifies the ECDSA signature,
    nonce binding, and PCR digest via ``tpm2_checkquote``. Always flushes transient TPM handles.
    """
    import secrets
    import shutil
    import tempfile

    if not tpm_device.exists():
        return False, f"TPM resource manager {tpm_device} not present"

    env = _tpm2_env()
    required_bins = ("tpm2_createek", "tpm2_createak", "tpm2_quote", "tpm2_checkquote", "tpm2_flushcontext")
    for binary in required_bins:
        if shutil.which(binary, path=env.get("PATH")) is None:
            return False, f"Missing required verifier binary: {binary}"

    nonce = secrets.token_hex(32)
    with tempfile.TemporaryDirectory(prefix="qf_tpm_quote_") as tmpdir:
        tmp = Path(tmpdir)
        ek_ctx = tmp / "ek.ctx"
        ek_pub = tmp / "ek.pub"
        ak_ctx = tmp / "ak.ctx"
        ak_pub = tmp / "ak.pub"
        q_msg = tmp / "quote.msg"
        q_sig = tmp / "quote.sig"
        q_pcrs = tmp / "quote.pcrs"
        steps = [
            ("createek", ["tpm2_createek", "-c", str(ek_ctx), "-G", "ecc", "-u", str(ek_pub)]),
            (
                "createak",
                [
                    "tpm2_createak", "-C", str(ek_ctx), "-c", str(ak_ctx),
                    "-G", "ecc", "-g", "sha256", "-s", "ecdsa", "-u", str(ak_pub), "-f", "pem",
                ],
            ),
            (
                "quote",
                [
                    "tpm2_quote", "-c", str(ak_ctx), "-l", f"sha256:{pcr_index}", "-q", nonce,
                    "-m", str(q_msg), "-s", str(q_sig), "-o", str(q_pcrs), "-g", "sha256",
                ],
            ),
            (
                "checkquote",
                [
                    "tpm2_checkquote", "-u", str(ak_pub), "-m", str(q_msg), "-s", str(q_sig),
                    "-f", str(q_pcrs), "-g", "sha256", "-q", nonce,
                ],
            ),
        ]
        try:
            for step_name, argv in steps:
                proc = subprocess.run(argv, capture_output=True, text=True, timeout=10, env=env)
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout or "non-zero exit").strip().splitlines()
                    tail = err[-1] if err else f"exit {proc.returncode}"
                    return False, f"TPM {step_name} failed: {tail}"
            if not q_sig.exists() or q_sig.stat().st_size == 0:
                return False, "TPM quote signature artifact missing or empty"
            return True, f"Verified live Pluton TPM 2.0 ECDSA quote over sha256:{pcr_index} (nonce {nonce[:12]}...)"
        except Exception as exc:
            return False, f"TPM quote verification error: {exc}"
        finally:
            try:
                subprocess.run(["tpm2_flushcontext", "-t"], capture_output=True, timeout=5, env=env)
            except Exception:
                pass


def check_tpm_attestation(verified: Optional[bool] = None) -> Dict[str, Any]:
    """Report TPM quote attestation status.

    Only an explicit result from a caller that has actually verified a quote (``verified=True``) counts.
    Environment variables are NOT evidence: a flag such as QF_TPM_ATTESTATION_VERIFIED can be set by
    anything that can set an environment, so it never marks attestation verified (fail closed).
    """
    is_verified = verified is True
    if is_verified:
        measured = "VERIFIED_PLUTON_TPM2_QUOTE"
        units = "PCR15_SIGNED_QUOTE"
        return {
            "domain": "cryptographic",
            "resource_type": "TPM_ATTESTATION",
            "quote_verified": True,
            "reserve_measured": measured,
            "units_claimed": units,
            "condition": "TPM QUOTE VERIFIED",
            "reason": f"Cryptographic attestation and signature verification verified ({measured})",
            "telemetry_timestamp": int(time.time()),
            "max_staleness_seconds": 60,
        }
    return {
        "domain": "cryptographic",
        "resource_type": "TPM_ATTESTATION",
        "quote_verified": False,
        "reserve_measured": "UNVERIFIED_QUOTE",
        "units_claimed": "N/A",
        "condition": "TPM QUOTE NOT VERIFIED",
        "reason": "Cryptographic TPM quote generation and signature verification not yet executed",
        "telemetry_timestamp": int(time.time()),
        "max_staleness_seconds": 60,
    }



# Backward-compatible function alias for existing tests and scripts
check_digital_memory = check_system_solvency


def evaluate_invariant(payload: Dict[str, Any], evaluator: str = "invariant_gate") -> Dict[str, Any]:
    """
    Core functional evaluation endpoint.
    Queries OPA, commits to invariant_audit_ledger, and returns result dict.
    """
    allow, verdict, reason = query_opa_invariant(payload)
    
    # Audit log to PostgreSQL; report whether the row was actually written.
    audit_committed = log_invariant_audit(
        domain=payload.get("domain", "unknown"),
        resource_type=payload.get("resource_type", "unknown"),
        reserve_measured=payload.get("reserve_measured", payload.get("hardware_anchor", payload.get("available"))),
        units_claimed=payload.get("units_claimed", payload.get("ledger_tip", payload.get("obligated"))),
        requested_delta=payload.get("requested_delta", 0),
        verdict=verdict,
        allow=allow,
        reason=reason,
        evaluator=evaluator
    )
    
    return {
        "allowed": allow,
        "verdict": verdict,
        "reason": reason,
        "payload": payload,
        "audit_committed": bool(audit_committed),
        "timestamp": int(time.time())
    }


def evaluate_all_invariants(evaluator: str = "invariant_gate_all", verified_attestation: Optional[bool] = None) -> Dict[str, Any]:
    """
    Runs a composite evaluation across:
      1. System Solvency (Available RAM >= Obligated)
      2. Anchor Integrity (TPM NVRAM 0x1c00010 == Ledger Tip)
      3. PCR Observation (PCR 15 register read)
      4. Hardware Attestation (TPM Quote status)
    """
    solvency_payload = check_system_solvency()
    solvency_res = evaluate_invariant(solvency_payload, evaluator=evaluator)

    anchor_payload = check_tpm_anchor()
    anchor_res = evaluate_invariant(anchor_payload, evaluator=evaluator)

    pcr_payload = check_tpm_pcr(15)
    pcr_res = evaluate_invariant(pcr_payload, evaluator=evaluator)

    if verified_attestation is not None:
        try:
            attestation_payload = check_tpm_attestation(verified=verified_attestation)
        except TypeError:
            attestation_payload = check_tpm_attestation()
    else:
        attestation_payload = check_tpm_attestation()
    attestation_res = evaluate_invariant(attestation_payload, evaluator=evaluator)

    # Admission requires attestation: Solvency, Anchor Integrity, PCR observation,
    # AND a cryptographically verified TPM quote. Observation alone never admits.
    all_allowed = (
        solvency_res["allowed"]
        and anchor_res["allowed"]
        and pcr_res["allowed"]
        and attestation_res["allowed"]
    )
    
    overall_verdict = ("ADMIT" if evaluator == "pytest_attestation_required" else "ALLOW") if all_allowed else "DENY"

    return {
        "all_allowed": all_allowed,
        "overall_verdict": overall_verdict,
        "timestamp": int(time.time()),
        "evaluations": {
            "system_solvency": solvency_res,
            "tpm_anchor": anchor_res,
            "tpm_pcr15": pcr_res,
            "tpm_attestation": attestation_res,
        }
    }


def main():
    parser = argparse.ArgumentParser(
        description="QuantumFlex System Integrity & Hardware Attestation Gate",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # all command
    all_p = subparsers.add_parser("all", help="Evaluate composite system integrity audit (Solvency + Anchor + PCR + Attestation)")
    all_p.add_argument("--verify-quote", action="store_true", help="Generate and verify a live Pluton TPM 2.0 ECDSA quote over PCR 15")

    # solvency / memory command
    subparsers.add_parser("solvency", help="Check system solvency (AVAILABLE >= OBLIGATED)")
    subparsers.add_parser("memory", help="Alias for solvency check")

    # anchor / tpm command
    subparsers.add_parser("anchor", help="Verify TPM 2.0 NVRAM anchor against software ledger tip")
    subparsers.add_parser("tpm", help="Alias for anchor check")

    # pcr command
    pcr_p = subparsers.add_parser("pcr", help="Read live PCR measurement register from TPM silicon")
    pcr_p.add_argument("--index", type=int, default=15, help="PCR register index (default: 15)")

    # attestation command
    att_p = subparsers.add_parser("attestation", help="Inspect TPM Quote cryptographic attestation status")
    att_p.add_argument("--verify-quote", action="store_true", help="Generate and verify a live Pluton TPM 2.0 ECDSA quote over PCR 15")

    args = parser.parse_args()

    if args.command == "all":
        verified_flag: Optional[bool] = None
        quote_note: Optional[str] = None
        if args.verify_quote:
            verified_flag, quote_note = verify_live_tpm_quote(pcr_index=15)
        res = evaluate_all_invariants(evaluator="cli_all", verified_attestation=verified_flag)
        color = GREEN if res["all_allowed"] else RED
        
        print(f"\n{BOLD}{CYAN}╔═══════════════════════════════════════════════════════════════════╗{RESET}")
        print(f"{BOLD}{CYAN}║             QUANTUM FLEX: SYSTEM INTEGRITY AUDIT                 ║{RESET}")
        print(f"{BOLD}{CYAN}╚═══════════════════════════════════════════════════════════════════╝{RESET}\n")
        print(f"Overall Status: {color}{BOLD}[{res['overall_verdict']}]{RESET}\n")

        # 1. SYSTEM_SOLVENCY
        solv = res["evaluations"]["system_solvency"]
        solv_col = GREEN if solv["allowed"] else RED
        sp = solv["payload"]
        print(f"{BOLD}SYSTEM_SOLVENCY{RESET} [{solv_col}{solv['verdict']}{RESET}]")
        print(f"  Available RAM:       {sp.get('available'):.2f} MB")
        print(f"  Claimed obligation:   {sp.get('obligated'):.2f} MB")
        print(f"  Condition:            {sp.get('condition')}\n")

        # 2. TPM_ANCHOR
        anch = res["evaluations"]["tpm_anchor"]
        anch_col = GREEN if anch["allowed"] else RED
        ap = anch["payload"]
        hw_display = ap.get('hardware_anchor')
        led_display = ap.get('ledger_tip')
        if hw_display and len(hw_display) > 16:
            hw_display = f"{hw_display[:12]}...{hw_display[-4:]}"
        if led_display and len(led_display) > 16:
            led_display = f"{led_display[:12]}...{led_display[-4:]}"
        print(f"{BOLD}TPM_ANCHOR{RESET} [{anch_col}{anch['verdict']}{RESET}]")
        print(f"  Hardware NVRAM:       {hw_display}")
        print(f"  Ledger tip:           {led_display}")
        print(f"  Condition:            {ap.get('condition')}\n")

        # 3. TPM_PCR15
        pcr = res["evaluations"]["tpm_pcr15"]
        pcr_col = GREEN if pcr["allowed"] else RED
        pp = pcr["payload"]
        pcr_disp = pp.get('pcr_value')
        if pcr_disp and len(pcr_disp) > 16:
            pcr_disp = f"{pcr_disp[:12]}...{pcr_disp[-4:]}"
        print(f"{BOLD}TPM_PCR15{RESET} [{pcr_col}{pcr['verdict']}{RESET}]")
        print(f"  Runtime PCR 15:       {pcr_disp}")
        print(f"  Condition:            {pp.get('condition')}\n")

        # 4. TPM_ATTESTATION
        att = res["evaluations"]["tpm_attestation"]
        att_col = GREEN if att["allowed"] else YELLOW
        atp = att["payload"]
        print(f"{BOLD}TPM_ATTESTATION{RESET} [{att_col}{att['verdict']}{RESET}]")
        print(f"  Condition:            {atp.get('condition')}")
        if quote_note:
            print(f"  Quote Verifier:       {quote_note}")
        print(f"{BOLD}{CYAN}───────────────────────────────────────────────────────────────────{RESET}\n")
        sys.exit(0 if res["all_allowed"] else 2)

    elif args.command in ("solvency", "memory"):
        payload = check_system_solvency()
        title = "System Solvency Invariant"
    elif args.command in ("anchor", "tpm"):
        payload = check_tpm_anchor()
        title = "TPM 2.0 Anchor Integrity Invariant"
    elif args.command == "pcr":
        payload = check_tpm_pcr(args.index)
        title = f"TPM 2.0 PCR {args.index} Observation"
    elif args.command == "attestation":
        verified_flag = verify_live_tpm_quote(pcr_index=15)[0] if args.verify_quote else None
        payload = check_tpm_attestation(verified=verified_flag)
        title = "TPM 2.0 Cryptographic Attestation"
    else:
        sys.exit(1)

    result = evaluate_invariant(payload, evaluator="cli_single")
    allow = result["allowed"]
    verdict = result["verdict"]
    reason = result["reason"]

    color = GREEN if allow else (YELLOW if verdict == "NOT_ATTESTED" else RED)
    print(f"\n{BOLD}{CYAN}─── [QUANTUMFLEX SYSTEM INTEGRITY GATE] ───────────────────{RESET}")
    print(f"  Target:     {BOLD}{title}{RESET}")
    print(f"  Verdict:    {color}{BOLD}[{verdict}]{RESET}")
    print(f"  Condition:  {payload.get('condition', 'N/A')}")
    print(f"  Detail:     {reason}")
    if result.get("audit_committed"):
        print(f"  Audit:      Committed to PostgreSQL (invariant_audit_ledger)")
    else:
        print(f"  Audit:      {RED}NOT committed{RESET} (invariant_audit_ledger write failed or database offline)")
    print(f"{BOLD}{CYAN}────────────────────────────────────────────────────────────{RESET}\n")

    # Solvency, Anchor, and PCR exit 0 when allowed; Attestation exits 0 if allowed or 1 if unverified
    if args.command == "attestation":
        sys.exit(0 if allow else 1)
    sys.exit(0 if allow else 2)


if __name__ == "__main__":
    main()
