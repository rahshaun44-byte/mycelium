# Open Variables & Unverified Assumptions (`OPEN_VARIABLES.md`)

**Date:** 2026-11-15  
**Epistemic Discipline:** Every variable not directly confirmed by local measurement on 2026-11-15 is marked `UNVERIFIED`. Per Section 25 of the Master Handoff, external advisory IDs without primary upstream confirmation are recorded as `UNVERIFIED`.

---

## 1. Host & Remote Node Open Variables

| Variable ID | Node / Scope | Description | Current Observed State | Status | Verification Method |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **VAR-NODE-01** | `g6pro` (`100.110.134.92`) | SSH authentication & active username (`qfx` vs `g6pro`) from `qfx-yoga` | `tailscale status` shows `g6pro-1` (`100.110.134.92`) online, but `ssh -o BatchMode=yes` with `~/.ssh/id_ed25519` returned `Permission denied (publickey,password)` for both `qfx` and `g6pro`. | `UNVERIFIED` | Operator interactive check of `g6pro` `~/.ssh/authorized_keys` or Tailscale SSH ACL user mapping. |
| **VAR-NODE-02** | `g6pro` (`100.110.134.92`) | Running Debian kernel version (`uname -r`), `net.mptcp.enabled`, `ss -Mlnp`, and active Podman/Docker containers (`qfx-kafka`) | Unreachable via non-interactive SSH from `qfx-yoga`. | `UNVERIFIED` | Run read-only baseline commands on `g6pro` once SSH key access is restored. |
| **VAR-NODE-03** | `g6pro` IP Consistency | `QFX-HANDOFF-2026-11-13.md` lists `100.76.142.8` for `g6pro`, whereas `tailscale status` and `docs/tailscale_acl_policy.hujson` use `100.110.134.92`. | `100.110.134.92` is live in `tailscale status`. | `VERIFIED` (Drift identified) | Reconcile documentation references to `100.110.134.92`. |
| **VAR-NODE-04** | `qfx-pixel` (`100.108.225.93`) | Live Android StrongBox key attestation chain validation (verifying hardware root certificate chain beyond raw P-256 public key PEM pinning). | `pixel-11-pro.pem` (178 B) is a raw `SubjectPublicKeyInfo` P-256 public key; X.509 attestation certificate chain verification is not enforced in `device_auth.py`. | `OBSERVED` (Partial control) | Inspect attestation certificate chain emitted by `quantumflex-mobile-sentinel`. |
| **VAR-NODE-05** | `qfx-pavilion` (`100.78.1.94`) | Node availability & Caddy gateway status | `tailscale status` reports `offline, last seen 1d ago`. | `OBSERVED` (Offline) | Confirm whether `qfx-pavilion` is intentionally powered down or retired from the 3-node core. |

---

## 2. Service & Infrastructure Open Variables on `qfx-yoga`

| Variable ID | Component | Description | Current Observed State | Status | Verification Method |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **VAR-SVC-01** | Dual Postgres (`5432` vs `5433`) | Playbook states Native Postgres runs on `5432` (`telemetry`) and Podman `logistics-pg` runs on `5433` (`amara_matrix`). | `podman ps` and `ss -tlnp` show container `amara-matrix` (`postgres:15-alpine`) bound to `127.0.0.1:5432`, and **nothing** listening on `127.0.0.1:5433`. | `VERIFIED` (Config drift) | Inspect database schemas inside `127.0.0.1:5432` and reconcile `SKILL.md` / service definitions. |
| **VAR-SVC-02** | `quantumflex-ghost-sink` (`:19443`) | Rust Ghost Sink daemon runtime status | Source exists in `quantumflex-ghost-sink/`, but no process is listening on `127.0.0.1:19443` in `ss -tlnp`. | `VERIFIED` (Inactive) | Check `ghost-sink.service` unit status and start/enable if authorized. |
| **VAR-SVC-03** | `qf-integrity-guard.service` | Continuous Integrity Guard (`QF-SB2`) status | Listed as `loaded inactive dead` in `systemctl --user list-units`. | `VERIFIED` (Inactive) | Inspect unit file and determine if it should be active. |
| **VAR-SVC-04** | `nftables` / `ufw` on `qfx-yoga` | Host firewall ruleset & IPv4-options drop filter | Requires `sudo` (`sudo nft list ruleset` / `sudo ufw status`). Not executed during unprivileged read-only pass. | `UNVERIFIED` | Operator-authorized `sudo nft list ruleset` inspection. |

---

## 3. Advisory & Cryptographic Open Variables (From Nov 15, 2026 Brief)

Per **Part XII, Section 25 (Critical Rule)** of the Master Handoff: *"Never manufacture a CVE, advisory, patch level, exploit status, or publication date. If a source cannot be verified: STATUS: UNVERIFIED"*.

| Advisory / Claim | Local Exposure Assessment on QuantumFlex | Evidence Status | Production Decision |
| :--- | :--- | :--- | :--- |
| **Linux Kernel MPTCP / IPv4 Options (`CVE-2026-98432` in brief)** | On `qfx-yoga`: Kernel is `7.0.0-43-generic`, `net.mptcp.enabled = 0`, and `ss -Mlnp` shows **0** MPTCP listeners (`VERIFIED`). On `g6pro`: Kernel and MPTCP state are `UNVERIFIED` until SSH is restored. Upstream CVE ID itself is not independently confirmed in local NVD cache (`STATUS: UNVERIFIED`). | `PARTIALLY VERIFIED` (Local MPTCP already disabled on `qfx-yoga`) | **NO AUTOMATIC CHANGE** on `qfx-yoga` firewall without explicit `PRODUCTION-IMPACTING` authorization; verify `g6pro` first. |
| **Apache Kafka KRaft Batch (`CVE-2026-83525`, `CVE-2026-114349`, etc. in brief)** | Local `docker-compose.kafka.yml` references `confluentinc/cp-kafka:7.6.0` with `PLAINTEXT` listeners and no explicit `max.decompressed.message.bytes`. Live `qfx-kafka` container on `g6pro` is `UNVERIFIED`. Upstream CVE IDs are `STATUS: UNVERIFIED`. | `OBSERVED` (Config gap in `docker-compose.kafka.yml`) | **HOLD & VERIFY** `g6pro` container state; harden Kafka config with explicit message bounds and authentication. |
| **ML-KEM FO Ciphertext Tail Mutation (`CVE-2026-47738` / `CVE-2026-10097` in brief)** | `qfx-yoga` uses OpenSSL 3.5 native `ML-KEM-768` (`quantumflex/src/crypto/hybrid_kem.cpp`), not `wolfSSL` or `liboqs` NTRU. Existing `quantumflex/tests/test_mlkem768.cpp` tests single-bit perturbations; explicit last-32-byte and last-784-byte tail mutation vectors can be verified/added in unit tests. | `VERIFIED` (OpenSSL 3.5 used; immune to wolfSSL/NTRU bugs) | **LOW-RISK TEST ENHANCEMENT**: Add explicit FO tail-byte mutation unit tests in Phase 2. |
| **OpenSSH musl Auth Bypass (`CVE-2026-123158` in brief)** | `qfx-yoga` runs Ubuntu 26.04.1 (`glibc`, PAM, Ed25519 keys). Only Alpine container on `qfx-yoga` is `postgres:15-alpine` (`amara-matrix`), which runs `postgres`, not `sshd`. | `VERIFIED` (Not vulnerable) | **PASS (NO CHANGE REQUIRED)**. |
