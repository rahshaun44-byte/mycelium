# QFRV-02: Three-Node Tailscale Mesh Probe & Partition Readiness Report

**Date:** 2026-11-17  
**Objective:** Phase II Priority 3 — Physical Three-Node Mesh Verification (`qfx-yoga` ↔ `g6pro-1` ↔ `pixel-11-pro-1`)  
**Status:** Mesh Connectivity Verified; `g6pro-1` Remote Services & SSH Key Access Pending

---

## 1. Live Tailscale Mesh Measurements (`2026-11-17 05:28 EST`)

| Node | Role | Tailscale IP | `tailscale ping` RTT | Observed Service Ports |
| :--- | :--- | :--- | ---: | :--- |
| `qfx-yoga` (`quant-yoga-7-2-in-1-14akp10`) | Master Substrate | `100.72.3.123` | local | `11434` (Ollama), `8001` (Athena), `9001` (qf-bot), `5432` (Postgres), `9092` (Kafka) |
| `g6pro-1` | Compute / Worker | `100.110.134.92` | **`7 ms`** | `22` (SSH `OPEN`), `11434` (Ollama `CLOSED`), `9092` (Kafka `CLOSED`), `5432` (`CLOSED`) |
| `pixel-11-pro-1` | Operator Authority | `100.108.225.93` | **`192 ms`** (prev. `25 ms`) | Authenticated `qf-bot` mutations verified (`QFSV-01` Level 4) |

---

## 2. Findings & Next Steps for Full Level 4 Three-Node Partition Test
* All three physical nodes are online and reachable over the encrypted Tailscale mesh.
* `g6pro-1` (`100.110.134.92:22`) rejected unconfigured SSH (`g6pro@100.110.134.92: Permission denied`), and `g6pro-1` is not currently exposing Ollama (`11434`) or Kafka (`9092`) on its Tailscale IP.
* **To complete Level 4 three-node partition & recovery:**
  1. Configure SSH key access to `g6pro-1` and bind `g6pro-1` Ollama (`11434`) / Kafka (`9092`) on `100.110.134.92`.
  2. Run a live `qfx-yoga` → `g6pro-1` inference + Kafka stream, drop `g6pro-1`'s Tailscale/service link mid-flight, verify `AgentCircuitBreaker` + `replay_spool` on `qfx-yoga`, and restore `g6pro-1`.
