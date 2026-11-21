# QFSV-01 Level 4: Physical Pixel 11 Pro StrongBox Round-Trip Report

**Date:** 2026-11-17  
**Objective:** Phase II Priority 1 — Physical Hardware Identity Verification  
**Highest Level Achieved:** **Level 4 — Physical Verified**

---

## 1. Physical Nodes & Transport
* **Authority Node:** `pixel-11-pro-1` (`100.108.225.93`, Google Pixel 11 Pro, Android 17, Titan M3 StrongBox)
* **Master Substrate:** `quant-yoga-7-2-in-1-14akp10` (`100.72.3.123`, `qf-bot.service` on `127.0.0.1:9001`)
* **Tailscale Mesh Latency:** `tailscale ping -c 2 100.108.225.93` -> `25ms`
* **Pinned Public Key:** `~/.config/quantumflex/devices/pixel-11-pro.pem` (NIST P-256 / `SECP256R1`)

---

## 2. Observed Live Signed Mutation Evidence (`05:19:16`–`05:19:25 EST`)
From `journalctl --user -u qf-bot` on `2026-11-17`:
* `100.108.225.93` (`pixel-11-pro-1`) executed **5 authenticated `POST` mutations** over Tailscale Serve, all verified by [device_auth.py](file:///home/quant/mycelium/mcp_layer/qf_bot/device_auth.py) and returning `200 OK`:
  * `05:19:16` — `POST /api/terminal/run` (`200 OK`)
  * `05:19:24` — `POST /api/services/api-node/action` (`200 OK`)
  * `05:19:25` — `POST /api/services/athena-node/action` (`200 OK`)
  * `05:19:25` — `POST /api/services/amara-dashboard/action` (`200 OK`)
  * `05:19:25` — `POST /api/services/qf-bot/action` (`200 OK`)
* **Single-Use Nonce Ledger Proof (`~/.config/quantumflex/devices/consumed_nonces.sqlite`):**
  * `consumed_nonces count: 7`
  * `latest_expiry: 2026-11-17T05:21:25.750546` (`05:19:25 + 120s`, matching `now + 2 * MAX_SKEW_SECONDS` from the `05:19:25` Pixel request).
* **Service Recovery:** `systemctl --user restart qf-bot` completed cleanly; `qf-bot.service` is `active`.

---

## 2b. Titan M3 StrongBox Key Attestation Verification (`2026-11-17T10:39:08Z`)
Executed over USB ADB (`serial: 65290DLKX002JD`) via [enroll_pixel_key.py](file:///home/quant/mycelium/scripts/enroll_pixel_key.py):
* **Package:** `com.quantumflex.sentinel`
* **Attestation Version:** `400`
* **Attestation Security Level:** `2` (`STRONGBOX`)
* **KeyMint Security Level:** `2` (`STRONGBOX`)
* **Certificate Chain:** `5` certificates verified to Google Hardware Attestation Root (`root_spki_sha256: 3ee44512a1af2beb39c889490c60ea3f82e43f5d5a5532f5ab9419f676cd07ec`)
* **Pinned Leaf Key:** `~/.config/quantumflex/devices/pixel-11-pro.pem` (`leaf_spki_sha256: 6b0ce64ae90c9180b67a35107ed8efa92879f2cfc11832fbd54a7f951c44ec28`, `pem_matches_attested_leaf: True`)
* **Persisted Receipt:** `~/.config/quantumflex/devices/pixel-11-pro.attestation.json`
* **Post-Enrollment `QFSV-01` Suite:** `5 passed in 0.04s`

---

## 3. Explicit Scope Boundaries
* **Verified at Level 4:**
  1. Android Keystore / Titan M3 StrongBox hardware-backed key attestation (`attestation_security_level=2`, `keymint_security_level=2`, `attestation_version=400`, 5-cert chain to Google root).
  2. Live ECDSA P-256 request signing from `pixel-11-pro-1` over Tailscale (`100.108.225.93`) with single-use nonce consumption persisted in `consumed_nonces.sqlite`.
* **Remaining Phase II Physical Tasks:** `g6pro-1` remote services (frozen), host-level WAN uplink drop, and installing `ollama-8gb-override.conf`.
