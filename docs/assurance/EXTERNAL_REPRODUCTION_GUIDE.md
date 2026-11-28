# QuantumFlex: Independent External Reproduction Guide

This guide enables an independent engineer to reproduce all 9 verification gates of QuantumFlex on a clean Linux x86_64 machine, VM, or container **without author assistance**.

---

## Option A: Clean-Room Container Reproduction (Docker or Podman)

From the cloned repository root:

```bash
# Using Docker (or substitute `podman` for `docker`)
docker build -f Dockerfile.repro -t quantumflex-repro .
docker run --rm quantumflex-repro
```

This builds a clean Ubuntu 24.04 environment with `gcc`, `python3`, `pytest`, `cryptography`, `opa 0.68.0`, and `F*` + `KaRaMeL`, then executes:

```bash
env -i HOME=/root PATH=/usr/local/bin:/usr/bin:/bin ./scripts/verify_all.sh
```

---

## Option B: Bare-Metal / Clean VM Reproduction (Ubuntu / Debian x86_64)

### 1. Install Prerequisites
```bash
sudo apt-get update && sudo apt-get install -y \
    bash curl gcc git libc6-dev libgmp-dev python3 python3-venv

# Install OPA 0.68.0
curl -fsSL -o /tmp/opa https://openpolicyagent.org/downloads/v0.68.0/opa_linux_amd64_static
sudo install -m 0755 /tmp/opa /usr/local/bin/opa

# Ensure F* (fstar.exe) and KaRaMeL (krml) are on PATH (or in ~/.local/bin)
```

### 2. Set Up Isolated Python Environment
```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip pytest cryptography requests
```

### 3. Run All 9 Gates Under a Stripped Environment
```bash
env -i HOME="${HOME}" PATH="${HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin" ./scripts/verify_all.sh
```

---

## Expected Pass Criteria (All 9 Gates Exit `0`)

| Gate | Suite | Expected Pass Output |
| :---: | :--- | :--- |
| **1** | QF-A5 Release Provenance Seal | `15/15` artifacts `TRUSTED` against `release/release_signing_key.pub` |
| **2** | NLnet Oct 31 Corpus Drift Guard | `9/9` pytest checks PASS (`tests/test_qf_m6_d_independent_assurance.py`) |
| **3** | Formal Core v1 (QF-A3/A4) | F\* + KaRaMeL C11 + `10,670/10,670` vectors PASS |
| **4** | Formal Core v2 (M2–M5 Hardened) | F\* (`0` admits) + KaRaMeL C11 + `260,638/260,638` vectors PASS |
| **5** | M6/M7 Diff, ABI & Ed25519 Trust Anchor | `60,083` differential vectors (0 divergence) + `9/9` pytest PASS |
| **6** | `pqc-immune-daemon` Invariants | `19/19` pytest invariants PASS |
| **7** | Open Policy Agent (OPA) Rego Suites | `15/15` (daemon) + `117/117` (sentinel) PASS |
| **8** | QF-A4/A5/A6 Runtime Admission Matrices | `7/7` + `11/11` adversarial cases PASS |
| **9** | Offline Research Dossier Verifier (QF-M4) | `7/7` offline assurance checks PASS |

---

## Optional Independent Hardware Check (If Host Has TPM 2.0)

On a machine with `/dev/tpmrm0` and `tpm2-tools` installed (read-only; non-destructive):

```bash
tpm2_getcap properties-fixed | head -n 20
.venv/bin/python -c "from sentinel.hardware.tpm_anchor import TPMCheckpointAnchor; a = TPMCheckpointAnchor(use_virtual=False); print('PCR12:', a.read_pcr_value())"
```

Note: Automated unit tests (`pytest tests/test_hardware_anchor.py`) run against `VirtualTPMState` by default so they pass on hosts without physical TPM silicon.

---

## What to Record in an Independent Reproduction Report

1. Host OS/kernel (`uname -srm`), `gcc --version`, `python3 --version`, `opa version`, and `fstar.exe --version`.
2. Exit code of `env -i ... ./scripts/verify_all.sh` (`0` expected).
3. Resulting SHA-256 of `build_check/libquantumflex_core_v2.so` (reference Ubuntu GCC 15.2.0 digest: `d93ad416c2792a714a1ce0e3e29c776de62dc1637dd631ff3d4652801102f2a7`; note that different GCC/glibc versions may legitimately produce a different ELF digest while still passing all 9 gates).
4. Any unexpected failures, warnings, or missing dependencies.
