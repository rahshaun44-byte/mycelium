# Maintenance release plan (after the QF-PRODUCTION-01 re-seal of 2026-11-20)

Status: planned, nothing implemented. Production stays sealed until this release goes through
its own ceremony (`docs/QF_R2_OPERATOR_RUNBOOK.md`, `scripts/qf_production_01_ceremony.py`).

## Baseline (2026-11-20)

| Item | Value |
|---|---|
| Sealed manifest | `artifacts/qf_production_01_manifest.json`, sealed 22:22:16 UTC, `git_commit` `e7ec12b` |
| Release key fingerprint | `de10dfb0b9aca07d71dc1572bde051761bbe5d087ea4bee484e72f81711b5c25` |
| `api_node/main.py` | `77976d7a3bb9af0a4acf7605be01e66b7fef4ee1fec6df2fb772ab5e9805a38a` |
| `mcp_layer/qf_bot/bot_server.py` | `852b58849c4ca9c1e882880a7d82c85dc1af797ac0fd1ff703d727b4f9c2e8ef` |
| Pre-ceremony backup | `~/qf-patches/ceremony-backup-20261120T220552Z` (restore files and manifest together) |

Status observed after the restart:

| Signal | Status | Evidence |
|---|---|---|
| Cockpit connectivity | Working | qf-bot serves the Pixel cockpit through `tailscale serve` |
| Device authentication | Working | `qf_governance_audit` names `qfx-pixel` on signed requests; unsigned and forged `X-Forwarded-For` / `X-Real-IP` callers get 401 |
| Chat authorization | Denied, as configured | `qfx-pixel` grants are `auth:sign`, `cockpit:view`, `telemetry:beacon`. `chat:write` was removed at the 2026-11-15 15:22 UTC review. |
| Telemetry heartbeat | Not sent | The current cockpit has no emitter (section 1) |
| Approval authorization | Bypass | Section 3 |
| Audit isolation | Broken in tests | Section 4 |

## 0. Decision first: one authoritative heartbeat receiver

Two endpoints accept the same signed `QF-EDGE-TRUST-v2` heartbeat and both write
`node_registry` (including `last_seen_epoch`):

- qf-bot `POST /api/v1/telemetry/heartbeat` (`mcp_layer/qf_bot/bot_server.py:711`). The old
  Pixel cockpit used this one: 202s every 15 s from `100.108.225.93` until 2026-11-13 15:12.
- api-node `POST /api/v1/telemetry/heartbeat` (`api_node/main.py:1015`). It has replay
  protection (`consumed_heartbeat_nonces.sqlite`) and derives the transport peer from the socket
  only. Its 7 historical 202s all came from `127.0.0.1` on the Yoga, not from the Pixel.

Choose one, remove or redirect the other, and settle this before restoring the client emitter.
Two writers of `last_seen_epoch` leave it unclear which service's evidence a row represents.

- [ ] Receiver chosen and recorded here: ______
- [ ] The other endpoint is removed, or returns 410 pointing at the chosen one

## 1. Heartbeat restoration

What is known: `emitHeartbeat()` existed only in the old cockpit
(`mcp_layer/qf_bot/ui/QuantumFlex-Mobile.html:2368`). It signed with the native key, POSTed on
load and then every 15 s, and returned silently when there was no native signer, when signing
failed, or on any exception. The current cockpit (`mcp_layer/qf_bot/ui/app.js` and
`quantumflex-mobile-sentinel/app/src/main/assets/cockpit/app.js`) has no emitter.

Root cause: last confirmed delivery was **2026-11-13 15:12**. The cause of the stop is **not
established**. It came a day before commit `3f63901` (2026-11-14), so do not attribute it to
that commit without evidence.

- [ ] Find why delivery stopped on 2026-11-13: when the Pixel changed cockpit, and whether the
      native signer went missing (a silent return)
- [ ] Add a heartbeat emitter to the current cockpit, signed with the native operator key
      (the origin-bound channel from `14baaea`)
- [ ] Surface signing, network and HTTP failures. Nothing is swallowed.
- [ ] The client shows success only on a server acknowledgement (202), never on dispatch
- [ ] Expose the existing `node_registry.last_seen_epoch` to the cockpit (do not build a new timestamp)

## 2. Status indicators

Each signal gets its own indicator. The current "Heartbeat nominal" text (`app.js`, SSE
`heartbeat` event) reports `/api/stream` liveness only and must not stand in for telemetry.

| Indicator | Established by |
|---|---|
| Connectivity | SSE `/api/stream` connection is alive |
| Authentication | The request carried a valid device signature |
| Authorization | The requested operation is granted to that device |
| Telemetry | The server accepted a recent heartbeat |

Telemetry states:

| State | Meaning |
|---|---|
| Healthy | Last heartbeat acknowledged within the threshold |
| Stale | Last accepted heartbeat is older than the threshold |
| Missing | No accepted heartbeat on record |
| Rejected | The server explicitly rejected the last heartbeat (show the reason) |

- [ ] Threshold set (suggest 3 missed beats = 45 s): ______
- [ ] Four indicators implemented separately

## 3. Security corrections

- [ ] `approve_draft` / `discard_draft` (`bot_server.py`) gate only on `can_mutate`, and
      `device_auth.operator_authority()` gives every verified key `FULL_AUTHORITY`. Route both
      through `require_device_operation` with explicit grants (for example `draft:approve`,
      `draft:discard`) and audit the decision. A valid signature establishes identity only.
      Current impact is limited: `orchestrator.approve_draft` changes in-memory status and writes
      one `memory_logs` line. The impact grows once approval executes anything, or once another
      P-256 key is enrolled.
- [ ] Remove `operator_authority()`'s blanket `FULL_AUTHORITY`
- [ ] `~/.config/quantumflex/devices/qfx-yoga.pem` is a symlink to the release signing public key.
      Today it is inert for qf-bot, because `device_auth._load_device_key` accepts only EC P-256
      and the release key is Ed25519. Give the host its own device key, or remove the entry.
- [ ] Review enrollment against verification: `g6pro.pem` is Ed25519 and is also ignored by qf-bot
- [ ] Pin `tests/test_qf_bot_operation_requires_signature.py` and
      `scripts/qf_production_01_ceremony.py` in the manifest. The `DRAFT_APPROVAL_SIGNATURES`
      gate trusts both, and neither is covered by the seal today.

## 4. Governance audit isolation

`src/legal_governance.py` calls `record_governance_audit` itself (lines 158-288).
`tests/test_qf_legal_governance.py` mocks `get_device_authorization` but not the audit writer, and
no `conftest.py` intercepts it. Every full test run writes fixture decisions (`destructive_wipe`,
`unauthorized-commercial-surveillance`, QUARANTINE, REVOKED) to the live `qf_governance_audit`
table. 39 batches out of 660 rows since 2026-11-01, including 22:15 UTC on 2026-11-20.

- [ ] Do not run that test file, or the full suite, against the live DB until this is fixed
- [ ] Mock or redirect `record_governance_audit` in tests (an autouse fixture in `tests/conftest.py`)
- [ ] Prove isolation: row count unchanged across a full run
- [ ] Decide what happens to the existing fixture rows. Preserve them until their provenance is
      documented; never delete them silently.

## 5. Smaller items

- [ ] Runbook smoke step: `POST :9001/api/tasks` with `{}` returns 422 (body validated before
      auth) and proves nothing. Probe a gated route without side effects, such as `GET /api/history`.
- [ ] `create_persistent_task` validates input before calling `require_device_operation`. Move auth first.
- [ ] qf-bot takes 90 s to stop (open `/api/stream`). Shut the stream down gracefully or lower `TimeoutStopSec`.
- [ ] `src/legal_governance.py:175` treats an unparseable `expires_at` as not expired. Treat it as expired instead.
- [ ] `qfx-pavilion` is AUTHORIZED with no expiry and is online. Revocation awaits an operator decision.

## 6. Offline-verifiable signed requests (QF-ALIGN-01 Stage 3)

QF-ALIGN-01 linked Stages 1, 2 and 4 by one digest (branch `exp/qf-align-01`, bundle
`docs/evidence/qf_align_01/`). Stage 3 is pending because qf-bot verifies the Pixel's StrongBox
signature and then discards the material that proves it: `qf_governance_audit` records only that a
device authenticated for an operation.

- [ ] For each verified signed request, persist the device id, method, path and query, timestamp,
      nonce, body SHA-256 and the base64 DER signature, append-only, next to the audit row
- [ ] Never persist request bodies wholesale; the body hash is enough
- [ ] Add an offline verifier that rebuilds `canonical_message()` from the stored fields and checks
      the signature against the pinned `<device_id>.pem`, with no running service
- [ ] Add one side-effect-free signed route (for example `POST /api/v1/attest` storing only the above)
      so the cockpit can sign a digest without mutating anything
- [ ] Then rerun QF-ALIGN-01 Stage 3: the cockpit signs a body carrying D, and the verifier checks the
      stored signature and that sha256(body) covers D

## 7. Android signing credentials

The old release keystore passwords are in plain text in `quantumflex-mobile-sentinel/app/build.gradle`
on older branches (since 2026-11-07), pushed to `origin` on `feature/sentinel-hardware-ai-v0.4.0` and
`settler-hardening-01`. They no longer work: both passwords were rotated on 2026-11-20 (commit
`033306e`), now live only in `~/.gradle/gradle.properties` (0600), and `build.gradle` reads them via
`secret()`. Verified 2026-11-21: the leaked password is rejected; the signing certificate is unchanged
(SHA-256 `5E:4A:51:8C…92:FB`, the one the installed production app carries).

- [x] Move `storePassword` / `keyPassword` out of tracked files
- [x] Rotate both passwords
- [ ] Back up `quantumflex-release.keystore` and the passwords off-host. There is exactly one copy of
      the keystore; losing it means no further updates to the installed app without an uninstall,
      which destroys the operator key
- [ ] Optional: rewrite history on the affected branches to drop the dead passwords
- [ ] Keep signing credentials out of every evidence bundle
