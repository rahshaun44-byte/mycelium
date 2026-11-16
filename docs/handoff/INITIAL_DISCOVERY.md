# Phase 0 Initial Discovery Report (`INITIAL_DISCOVERY.md`)

**Date:** 2026-11-15  
**Host Inspected (`READ-ONLY`):** `qfx-yoga` (`quant-Yoga-7-2-in-1-14AKP10` / `100.72.3.123`)  
**Governing Invariant:** $Y = f(x - h) + k$ | $\text{No verified evidence} \Rightarrow \text{No elevated trust}$  
**Change Classification:** `READ-ONLY` (Discovery & Documentation Only; Zero Production Mutations)

---

## 1. Repositories & Workspace Inventory

### 1.1 Primary Active Workspace (`/home/quant/mycelium`)
- **Status:** `VERIFIED` (Local filesystem & Git inspection)
- **Role:** Canonical monorepo hosting the C++20 Mycelium Evidence Engine, `quantumflex` cryptographic/wire runtime, `pqc-immune-daemon`, `sentinel` OPA/Wasm policy membrane, `quantumflex-ghost-sink` (Rust), `quantumflex-telemetry` (Rust), `mcp_layer` (Python FastAPI/MCP/QF-Bot), `quantumflex-mobile-sentinel` (Android/Capacitor), and `QuantumFlexUSDCSettler.sol` smart contract audit packages.

### 1.2 Sibling Directories on `qfx-yoga` (`/home/quant/`)
- `/home/quant/quantumflex` — Standalone C++/CMake cryptographic & wire library (`OBSERVED`).
- `/home/quant/qf-public` — Public-readiness mirror repository (`OBSERVED`).
- `/home/quant/qf-research` — Research artifacts and quantum experiment logs (`OBSERVED`).
- `/home/quant/qf-security-private` — Private security configuration/notes (`OBSERVED`).
- `/home/quant/qfx-recovery` & `/home/quant/qfx-shards-genesis` — Local Shamir recovery shard custody (`OBSERVED`).
- `/home/quant/quantumflex_quantum` — QPU Mermin–Bell & QAOA scripts (`OBSERVED`).

---

## 2. Languages, Frameworks & Build Systems

| Language / Runtime | Build / Package System | Primary Modules in `/home/quant/mycelium` | Evidence Status |
| :--- | :--- | :--- | :--- |
| **C++20 / C11** | CMake 3.20+ (`CMakeLists.txt`, `cmake/AdmitQuantumFlex.cmake`) | `src/main.cpp`, `src/core/*.cpp`, `src/core/verified_core.c`, `src/core/generated/QuantumFlex_Core.c` (KaRaMeL extract), `quantumflex/src/crypto/*.cpp`, `quantumflex/src/wire/wire_framing.cpp`, `sentinel_push.cpp` | `VERIFIED` (Source & `build_check/` binaries inspected) |
| **F\* / Low\*** | F\* 2026.09 + KaRaMeL (`krml`) | `formal/QuantumFlex_Core.fst` -> extracted to `src/core/generated/QuantumFlex_Core.c` | `VERIFIED` (Source inspected) |
| **Rust (2021 / 2024)** | Cargo (`Cargo.toml` / `Cargo.lock`) | `quantumflex-ghost-sink/` (Axum HTTP append-only hash-chained JSONL sink on `:19443`), `quantumflex-telemetry/` (PCR 10 IMA replay & OPA input), `quantum-flex-sdk/` | `VERIFIED` (Source & `Cargo.toml` inspected) |
| **Python (3.12 / 3.14)** | `venv` (`/home/quant/.venv`), `requirements.txt`, `pytest` | `sentinel/`, `pqc-immune-daemon/`, `mcp_layer/`, `api_node/`, `src/*.py`, `scripts/`, `tools/`, `tests/` (100+ test modules) | `VERIFIED` (Source & virtualenv inspected) |
| **Rego / WebAssembly** | Open Policy Agent (`opa`) + `wasmtime` (`sentinel/policies/wasm_gatekeeper.py`) | `sentinel/policies/*.rego` & `.wasm` (`bootgate.wasm`, `membrane_health.wasm`, `operating_constitution.wasm`, `reserve_invariant.wasm`, `epistemic_admission.rego`, `qf_ghost_admission.rego`, `legal_governance.rego`) | `VERIFIED` (Source & `.wasm` bundles inspected) |
| **Solidity (`^0.8.24`)** | OpenZeppelin Contracts v5 (`EIP712`, `P256`, `Ownable2Step`, `ReentrancyGuard`, `SafeERC20`) | `QUANTUMFLEX_RESEARCH_EVIDENCE/05_SMART_CONTRACTS/QuantumFlexUSDCSettler.sol` | `VERIFIED` (Contract source inspected) |
| **Android / Kotlin / JS** | Gradle + Capacitor | `quantumflex-mobile-sentinel/`, `mcp_layer/qf_bot/ui/`, `mobile/qflex_cli.py` | `VERIFIED` (Source inspected) |

---

## 3. Host & Network Baseline (`qfx-yoga` — Observed Live 2026-11-15)

- **Kernel & OS (`VERIFIED`):**
  - `Linux quant-Yoga-7-2-in-1-14AKP10 7.0.0-43-generic #43-Ubuntu SMP PREEMPT_DYNAMIC Fri Oct 23 13:25:25 UTC 2026 x86_64 GNU/Linux`
  - `Ubuntu 26.04.1 LTS (Resolute Raccoon)`
- **Multipath TCP State (`VERIFIED`):**
  - `sysctl net.mptcp.enabled` = `0` (already disabled on `qfx-yoga`).
  - `ss -Mlnp` = 0 active MPTCP listeners.
- **Active Systemd User Services on `qfx-yoga` (`VERIFIED`):**
  - `quantum-flex-engine-mycelium.service` (`active running`, PID 2188, listening on `127.0.0.1:9444`)
  - `opa-immune.service` (`active running`, listening on `127.0.0.1:8181`)
  - `amara-matrix.service` (`active running`, Podman container `amara-matrix` `postgres:15-alpine` on `127.0.0.1:5432`)
  - `amara-dashboard.service` (`active running`, `127.0.0.1:8000`)
  - `athena-node.service` (`active running`, `127.0.0.1:8001`)
  - `qf-bot.service` (`active running`, PID 2087, `127.0.0.1:9001`)
  - `qflex-mcp.service` (`active running`, PID 2258, `127.0.0.1:9000`)
  - `qf-kafka-telemetry.service` (`active running`, spooling/forwarding telemetry)
  - `qf-monitor.service`, `quantumflex-monitor.service`, `quantumflex-command-center.service`, `qf-lid-guard.service` (`active running`)
  - System service: `ollama.service` (`127.0.0.1:11434`, UID 997)
- **Tailscale Mesh State (`VERIFIED` via `tailscale status`):**
  - `100.72.3.123` — `quant-yoga-7-2-in-1-14akp10` (`linux`, active local host)
  - `100.110.134.92` — `g6pro-1` (`linux`, online on tailnet; SSH batch auth with `~/.ssh/id_ed25519` returned `Permission denied (publickey,password)` for users `qfx` and `g6pro`)
  - `100.108.225.93` — `pixel-11-pro-1` (`android`, online on tailnet)
  - `100.78.1.94` — `qfx-pavilion` (`linux`, `offline, last seen 1d ago`)
- **Enrolled Hardware Device Keys (`/home/quant/.config/quantumflex/devices/` — `VERIFIED`):**
  - `pixel-11-pro.pem` (178 bytes, ECDSA P-256 StrongBox public key) & symlink `qfx-pixel.pem -> pixel-11-pro.pem`
  - `qfx-yoga.pem -> /home/quant/.config/quantumflex/keys/qf_release_ed25519.pub.pem` (Ed25519 public key)
  - `consumed_nonces.sqlite`, `consumed_heartbeat_nonces.sqlite`, `witness_checkpoints.sqlite`, `revocations.json`
  - **Missing:** No `g6pro.pem` public key is enrolled in `~/.config/quantumflex/devices/`.
