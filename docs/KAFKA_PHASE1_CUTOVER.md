# Kafka Phase 1 — cutover to SASL_SSL 9094

Prepared 2026-11-23. Broker side is live and proven (`scripts/kafka/verify_phase1_authz.sh`, 9/9).
Candidate files: `build_ipcfix/acl_9094_candidate/` (gitignored):

| File | What |
|---|---|
| `tailscale_acl_policy.hujson` / `.json` | Yoga→`g6pro:9094` instead of 9092; Funnel grant removed; save-time tests: Yoga must reach 9094 and must NOT reach 9092, Pixel denied both. hujson sha256 `64e3b72c…3339` |
| `PINNED_RUNTIME_MANIFEST.json` | identical to the signed one except that one hash (59 bytes differ, one line) |
| `qf-kafka-{telemetry,consumer}.50-kafka-sasl.conf` | Yoga unit drop-ins: 9094, credentials from the 0600 env files, `QF_KAFKA_REQUIRE_SASL=1` |

The cutover cuts 9092 before 9094 is in use, so the Yoga forwarder spools for a minute or two and
replays afterwards; the consumer de-duplicates on `event_id`. Nothing is lost.

## Steps (in order)

**1. [Claude]** Copy the candidate policy files and manifest into `docs/`.

**2. [You] Sign the runtime pin** (file-key backend; key on your offline media):

```bash
cd ~/mycelium
K=/path/to/release_ed25519.key
openssl pkey -in "$K" -pubout | diff - release/release_signing_key.pub && echo KEY-MATCHES-PIN
SIG=$(openssl pkeyutl -sign -rawin -inkey "$K" -in docs/assurance/PINNED_RUNTIME_MANIFEST.json | base64 -w0)
sed -i "s|^SIGNATURE_B64=.*|SIGNATURE_B64=${SIG}|" docs/assurance/PINNED_RUNTIME_MANIFEST.sig
unset K SIG
```

**[Claude]** verifies with `scripts/assurance/qf_a8_live_mutation_guard.py` (must PASS).

**3. [You, g6pro] Firewall** — one line:

```bash
sudo -v && sudo ufw allow in on tailscale0 from 100.72.3.123 to 100.110.134.92 port 9094 proto tcp comment 'Yoga Kafka SASL_SSL via Tailscale' && sudo ufw delete allow in on tailscale0 from 100.72.3.123 to 100.110.134.92 port 9092 proto tcp && sudo ufw status numbered
```

**4. [You] Paste the policy** — Tailscale admin → Access controls → Edit as JSON → replace with
`docs/tailscale_acl_policy.hujson` → Save (the tests block must pass).

**5. [Claude]** Install the drop-ins, restart forwarder and consumer, move the two health probes
(`mcp_layer/mesh_discovery.py`, `src/infrastructure_status.py`) to 9094, verify pulses flow,
spool drains, `event_id`s stay distinct.

**6. [Claude]** Remove the PLAINTEXT 9092 listener and its publish from the g6pro quadlet,
restart, rerun `verify_phase1_authz.sh`, confirm 9092 is closed from the Yoga.

**7. [Claude]** Commit, update runbook and memory.

## Cutover Status (Completed 2026-11-23)

- **Step 1:** Tailscale ACL and Pinned Runtime Manifest updated.
- **Step 2:** Operator signed `PINNED_RUNTIME_MANIFEST.json` with Ed25519 key; QF-A8 PASS.
- **Step 3:** UFW firewall rule on `g6pro` applied (9094 allowed, 9092 removed).
- **Step 4:** Tailscale ACL policy applied in admin console.
- **Step 5:** Systemd drop-ins active on Yoga; forwarder & consumer operating on SASL_SSL 9094; spooled events replayed; health probes updated.
- **Step 6:** PLAINTEXT 9092 retired on `g6pro` quadlet; 9/9 acceptance tests in `verify_phase1_authz.sh` passed; 9092 closed.
- **Step 7:** QF-A7 and QF-A8 live mutation guards PASS.

## Rollback

- Before step 4: nothing on the Yoga has changed; restore the signed files with
  `git checkout docs/tailscale_acl_policy.* docs/assurance/PINNED_RUNTIME_MANIFEST.*`.
- After step 4 and before 6: paste the previous policy back (git `HEAD~` version), re-add the UFW
  9092 rule, remove the two drop-ins and restart the units. The broker still has 9092.
- After 6: restore `~/.config/containers/systemd/qfx-kafka.container.phase0.bak` style backup taken
  in step 6.
