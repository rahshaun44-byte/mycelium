# QuantumFlex Defense-in-Depth Security Baseline Acceptance Report

- **Evaluation Timestamp:** `2026-11-11T22:28:21.857783+00:00`
- **Evaluated Host:** `quant-Yoga-7-2-in-1-14AKP10` (`100.72.3.123`)
- **Remote Attestation Judge:** `qfx-pavilion` (`100.78.1.94`)
- **Overall Master Verdict:** **`DENY (DEFECTS DETECTED)`**

## 1. Executive Summary & Verification Matrix

| Gate ID | Security Objective | Subsystem Tested | Verdict | Details |
| :--- | :--- | :--- | :---: | :--- |
| **QF-SB1** | Host & Network Hardening | Loopback isolation, 0 MDM/EDR, SSH lockdown, SCRAM-SHA-256 | ✅ PASS | Verified and enforced |
| **QF-SB2-Guard** | Runtime Integrity Guard | Pinned SHA-256 runtime manifest compliance | ✅ PASS | Verified and enforced |
| **QF-SB2-Timer** | Continuous Monitoring | Systemd timer `qf-integrity-guard.timer` active every 10m | ✅ PASS | Active running every 10m |
| **QF-SB3** | Disaster Recovery Readiness | Multi-tier 3-2-1 backup & automated SQLite/Postgres restore test | ✅ PASS | Verified and enforced |
| **QF-A8.3** | Pluton TPM 2.0 Attestation | Silicon quote sampled & independently judged by Pavilion | ❌ FAIL | Defect identified |
| **QF-A8.5** | Worker Least Privilege | Pavilion worker verified: 0 private keys, unprivileged container | ❌ FAIL | Defect identified |

---

## 2. Invariant & Gate Details

### 2.1 QF-SB1: Host Hardening & Zero-Trust Network Posture
- **Loopback Isolation:** Privileged services (PostgreSQL 5432, OPA 8181, C++ Engine 9444, Ollama 11434) are strictly locked to `127.0.0.1`.
- **Network SSH:** Physical port 22 is closed on physical interfaces; SSH is accessible exclusively via Tailscale mesh (`100.72.3.123`).
- **Zero MDM / Corporate Telemetry:** 0 MDM/EDR tools (Intune, Jamf, Crowdstrike, Tanium, etc.) or profiles detected.
- **PostgreSQL Isolation:** `ghostnode` operates under least privilege with `scram-sha-256` password hashing.

### 2.2 QF-SB2: Continuous Integrity Monitoring
- **Mutation Guard:** Every tracked runtime policy and security manifest in `docs/assurance/PINNED_RUNTIME_MANIFEST.json` verified byte-identical.
- **Background Guard:** `qf-integrity-guard.timer` active under systemd user manager, executing every 10 minutes.

### 2.3 QF-SB3: 3-2-1 Immutable Backup & Verified Disaster Recovery
- **Multi-Tier Archive:** Automated dump of PostgreSQL telemetry, SQLite hash chain, and governance manifests.
- **Pre-computed Digests:** SHA-256 recorded in immutable append-only ledger `/home/quant/qfx-recovery/recovery_manifest.jsonl`.
- **Active Restoration Gate:** Test restoration executed in ephemeral sandbox verifying SQLite ledger row count, chain tip, and PostgreSQL DDL structure.

### 2.4 QF-A8: Hardware-Backed Key Protection & Worker Policy
- **AMD Pluton TPM 2.0:** Cryptographic quote freshly signed with random 32-byte challenge nonce and independently evaluated by `qfx-pavilion`.
- **Pavilion Least Privilege:** Verified that `qfx-pavilion` possesses zero release/governance private keys, zero direct DB administrative credentials, and runs Kafka broker unprivileged.

---

## 3. Raw Execution Outputs

### Gate: QF-SB1
```text
======================================================================
  QUANTUMFLEX DEFENSE-IN-DEPTH BASELINE (QF-SB1)
======================================================================
[*] Gate 1: Auditing privileged socket loopback isolation...
    [+] PostgreSQL Telemetry DB (Port 5432): LOCKED to loopback (127.0.0.1)
    [+] Open Policy Agent (OPA) (Port 8181): LOCKED to loopback (127.0.0.1)
    [+] C++ Evidence Engine mTLS (Port 9444): LOCKED to loopback (127.0.0.1)
    [+] Ollama Local LLM Runtime (Port 11434): LOCKED to loopback (127.0.0.1)
[*] Gate 2: Auditing SSH network exposure & authentication mode...
    [+] Port 22: NOT listening on public interfaces (SSH managed via Tailscale mesh)
[*] Gate 3: Auditing SSH authorized keys across accounts...
    [+] Authorized keys: 0 static keys present (Zero static backdoor attack surface)
[*] Gate 4: Auditing absence of MDM / Enterprise EDR agents...
    [+] MDM / Enterprise Agents: ZERO detected across dpkg and processes
[*] Gate 5: Auditing PostgreSQL security posture, TLS ciphers & role containment...
    [+] PostgreSQL TLS : Enforcing TLSv1.3 (HIGH:!aNULL:!MD5:!CBC:!3DES)
    [+] PostgreSQL Auth: Enforcing scram-sha-256
    [+] PostgreSQL Role: ghostnode least-privilege; amara_admin locked to NOLOGIN NOSUPERUSER
----------------------------------------------------------------------
[*] Overall Baseline Verdict : ALLOW
[*] Report Generated         : /home/quant/mycelium/docs/assurance/QF_SB1_HOST_BASELINE_REPORT.json
======================================================================
```

### Gate: QF-SB2-Guard
```text
[+] QF-A7 Live Mutation Guard: PASS (All runtime digests byte-accurate)
```

### Gate: QF-SB3
```text
======================================================================
  QUANTUMFLEX 3-2-1 IMMUTABLE BACKUP & RESTORATION SUITE (QF-SB3)
======================================================================
[*] Gate 1: Constructing encrypted/hashed multi-component backup...
    [+] Dumped PostgreSQL Telemetry (86941041 bytes)
    [+] Staged SQLite Evidence Ledger (8192 bytes)
    [+] Staged Governance Artifacts
    [+] Staged Assurance Artifacts
    [+] Archive Created : /home/quant/qfx-recovery/backups/quantumflex_backup_20261111_222750Z.tar.gz
    [+] Archive Digest  : fd629db2097dd0147cdbd28d5217f5cb852841589c45b70fe4330a66152b13ef
    [+] Ledger Recorded : /home/quant/qfx-recovery/recovery_manifest.jsonl
[*] Gate 2: Testing active restoration of backed-up assets...
    [+] Component Byte Integrity: 100% of archived artifacts verified
    [+] SQLite Ledger Restoration Test: PASS (2 runs restored, tip: f39b0b29b0dbcf0e...)
    [+] PostgreSQL Dump Restoration Test: PASS (Valid DDL & schema structure verified)
----------------------------------------------------------------------
[+] VERDICT: ALLOW (QF-SB3 Disaster Recovery Readiness 100% Verified)
```

### Gate: QF-A8.3
```text
[*] Generating fresh 32-byte cryptographic nonce...
[+] Fresh Challenge Nonce: cb38bb6740ff91b70998987a717dcd8db62c71a94ff445f38df48cad19c5f195
[*] Sampling quant-yoga Pluton TPM 2.0 silicon...
[+] Attestation Evidence Digest: 05e1cd0c0bbe1e884c7977e19c854541149d9332d3d785514cdf620ca049c232
[+] Local Baseline Comparison: VALID
[*] Shipping attestation evidence to qfx-pavilion (100.78.1.94) for independent judge evaluation...

STDERR:
Traceback (most recent call last):
  File "/home/quant/mycelium/scripts/assurance/qf_a8_independent_tpm_verifier.py", line 167, in <module>
    sys.exit(main())
             ~~~~^^
  File "/home/quant/mycelium/scripts/assurance/qf_a8_independent_tpm_verifier.py", line 153, in main
    stdout, stderr = p.communicate(input=remote_script, timeout=15)
                     ~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/usr/lib/python3.14/subprocess.py", line 1221, in communicate
    stdout, stderr = self._communicate(input, endtime, timeout)
                     ~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/usr/lib/python3.14/subprocess.py", line 2154, in _communicate
    self._check_timeout(endtime, orig_timeout, stdout, stderr)
    ~~~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/usr/lib/python3.14/subprocess.py", line 1268, in _check_timeout
    raise TimeoutExpired(
    ...<2 lines>...
            stderr=b''.join(stderr_seq) if stderr_seq else None)
subprocess.TimeoutExpired: Command '['tailscale', 'ssh', 'rocky@100.78.1.94', 'python3 -']' timed out after 15 seconds
```

### Gate: QF-A8.5
```text
=== QF-A8.5: PAVILION RESTRICTED WORKER VALIDATION ===
[*] 1. Auditing Pavilion for leaked private keys...

STDERR:
Traceback (most recent call last):
  File "/home/quant/mycelium/scripts/assurance/qf_a8_pavilion_restrictions.py", line 79, in <module>
    sys.exit(main())
             ~~~~^^
  File "/home/quant/mycelium/scripts/assurance/qf_a8_pavilion_restrictions.py", line 66, in main
    r1 = check_private_keys()
  File "/home/quant/mycelium/scripts/assurance/qf_a8_pavilion_restrictions.py", line 28, in check_private_keys
    rc, out, err = run_remote(cmd)
                   ~~~~~~~~~~^^^^^
  File "/home/quant/mycelium/scripts/assurance/qf_a8_pavilion_restrictions.py", line 18, in run_remote
    res = subprocess.run(
        ["tailscale", "ssh", "rocky@100.78.1.94", cmd],
        capture_output=True, text=True, timeout=15
    )
  File "/usr/lib/python3.14/subprocess.py", line 557, in run
    stdout, stderr = process.communicate(input, timeout=timeout)
                     ~~~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^
  File "/usr/lib/python3.14/subprocess.py", line 1221, in communicate
    stdout, stderr = self._communicate(input, endtime, timeout)
                     ~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/usr/lib/python3.14/subprocess.py", line 2154, in _communicate
    self._check_timeout(endtime, orig_timeout, stdout, stderr)
    ~~~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/usr/lib/python3.14/subprocess.py", line 1268, in _check_timeout
    raise TimeoutExpired(
    ...<2 lines>...
            stderr=b''.join(stderr_seq) if stderr_seq else None)
subprocess.TimeoutExpired: Command '['tailscale', 'ssh', 'rocky@100.78.1.94', 'find /home/rocky/mycelium /opt/quantumflex -maxdepth 3 \\( -name "*signing_key*" -o -name "*.key" \\) 2>/dev/null']' timed out after 15 seconds
```

### Gate: QF-SB2-Timer
```text
qf-integrity-guard.timer is active
```

