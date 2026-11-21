# QFSV-02: QuantumFlex Execution Isolation Verification Report

**Date:** 2026-11-17  
**Objective:** Priority 2 — Prove Security (Sub-deliverable 2: Rootless Container & Kernel Isolation)  
**Status:** Verified at Runtime Container Boundary (Live Rootless Podman `5.7.0`)

---

## 1. Environment & Artifact Metadata
* **Podman Version:** `podman version 5.7.0` (`Host.Security.Rootless = true`)
* **Linux Kernel:** `7.0.0-43-generic` (`x86_64`)
* **Python / Pytest:** `3.14.4` / `9.1.1`
* **Sandbox Launcher:** [launch_agent_sandbox.sh](file:///home/quant/mycelium/mcp_layer/security/launch_agent_sandbox.sh)
* **Seccomp Profile:** [seccomp-agent-worker.json](file:///home/quant/mycelium/mcp_layer/security/seccomp-agent-worker.json)  
  * **SHA-256:** `bb572ecb7aa8ede4c7c8cbe140043baeb6c257377a360214e111c88ce1f4d606`
* **Disposable Test Image:** `docker.io/library/python:3.12-slim`  
  * **Digest:** `sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704`
* **Test Suite:** [test_qfsv02_execution_isolation.py](file:///home/quant/mycelium/tests/test_qfsv02_execution_isolation.py)

---

## 2. Observed Runtime Enforcement Results

Command executed:
```bash
/home/quant/mycelium/venv/bin/pytest tests/test_qfsv02_execution_isolation.py -v
```
Result: **5 passed in 1.37s**.

| # | Control Tested | Runtime Verification Method | Observed Result |
| :--- | :--- | :--- | :--- |
| 1 | Rootless execution, capabilities, `no-new-privileges`, seccomp mode | Inspected `/proc/self/status` & `/proc/self/uid_map` inside live container | **PASS** (`CapEff=0000000000000000`, `NoNewPrivs=1`, `Seccomp=2`, `HostUID >= 1000`) |
| 2 | Read-only rootfs & `noexec` `/tmp` | Attempted write to `/etc/qf_escape_test` & exec of `/tmp/test_exec.sh` | **PASS** (`EROFS` on `/etc`, `PermissionError` on `/tmp` exec) |
| 3 | Explicit `:ro` / `:rw` mounts & host isolation | Read/write on `/workspace` (`:ro`), write on `/scratch` (`:rw`), checked `/home/quant/mycelium` absent | **PASS** (`EROFS` on `:ro`, `:rw` succeeded, host repo unreachable) |
| 4 | Network isolation (`--network=none`) | Attempted TCP connect to `1.1.1.1:80`, `127.0.0.1:8181`, `127.0.0.1:11434` | **PASS** (`OSError` on all targets) |
| 5 | Seccomp syscall blocking | Direct `libc.syscall` for `ptrace` (`101`), `unshare` (`272`), `bpf` (`321`) | **PASS** (`rc=-1`, `errno=EPERM` (`1`) on all three) |

---

## 3. Explicit Scope Boundaries & Limitations
* **Verified:** Runtime kernel isolation for disposable `launch_agent_sandbox.sh` containers (`python:3.12-slim`).
* **Limitations:**
  * `seccomp-agent-worker.json` uses an `x86_64` syscall allowlist; `test_qfsv02_5` asserts `x86_64` syscall numbers.
  * `qflex-immune-pod` (`launch_immune_pod.sh`) intentionally shares a pod-local `127.0.0.1` namespace between OPA and `qflex-pqc-worker`; it is separate from the `--network=none` agent sandbox tested here.
