# Kafka hardening plan (g6pro `qfx-kafka`)

Drafted 2026-11-23 from live inspection. Nothing here has been applied.

## Current state (observed 2026-11-23)

| Item | Value |
|---|---|
| Broker | rootless podman `qfx-kafka` on g6pro, Kafka 4.3.1 (KRaft, combined mode, node 1) |
| Image | `docker.io/apache/kafka:latest` — unpinned; running digest `sha256:77e3df9054047a88b520d0cc46e16696d3b22022e1d580aeccd2632df6532837` |
| Listeners | `PLAINTEXT://0.0.0.0:9092`, `CONTROLLER://0.0.0.0:9093`; only 9092 published, on `100.110.134.92` (Tailscale IP) |
| Security | PLAINTEXT, no TLS, no SASL, no authorizer |
| Persistence | named volume `qfx-kafka-data` → `/tmp/kraft-combined-logs` (log.dirs); plus two anonymous volumes |
| Boot | `restart=always`, no systemd/quadlet unit — survival across a g6pro reboot depends on `podman-restart.service` |
| Topics | `qf-telemetry` (1 partition, RF 1, live), `qf-telemetry-test`, `quantum-telemetry-raw`, `__consumer_offsets` |
| Heap | `-Xms512m -Xmx1024m` (adequate; leave it) |
| Producer (Yoga) | `scripts/qf_kafka_telemetry_forwarder.py`, kafka-python-ng 2.2.3, default `acks=1`, `retries=1`, local JSONL spool + `replay_spool()` |
| Consumer (Yoga) | `api_node/kafka_consumer.py`, group-committed manually, `auto_offset_reset='latest'`; writes to AMARA and embeds into Athena |
| Message integrity | none — payloads are unsigned JSON |
| Network | repo ACL (`docs/tailscale_acl_policy.hujson`) admits only `tag:host` (Yoga) to `g6pro:9092`. **Not confirmed against the live tailnet ACL.** |

### Why it matters

The consumer embeds every message into Athena, the RAG store the assistant reasons over. Today the
only thing between "can open a TCP connection to 9092" and "writes into Athena" is the tailnet ACL.
Transport auth narrows *who* can publish; it does not prove *what* they published. Both layers are
needed, and the second (signed pulses) is also exactly what the evidence engine's `TELEMETRY|…|sig`
line needs, so it doubles as the ledger bridge.

## Principles

- Kafka transports; it never authorizes. Admission decisions stay with OPA / the consumer's checks.
- Separate blast radius: the Kafka CA is **not** the engine mTLS CA, and Kafka credentials are not
  the A5 signing key or the IPC device key.
- Every phase runs alongside the old path, is verified, then the old path is removed. No big-bang.
- Single broker stays single. Persistence is not availability; the Yoga spool is the outage buffer.

## Phase 0 — no-downtime hygiene

1. **Confirm the live ACL.** In the Tailscale admin console, check the live policy grants
   `g6pro:9092` to `tag:host` only. If it differs from the repo file, the repo is wrong — fix that first.
2. **Pin the image by digest.** Recreate with
   `docker.io/apache/kafka@sha256:77e3df90…2837` (same bytes as running, so no behaviour change).
3. **Make boot survival explicit.** Replace the bare container with a quadlet
   (`~/.config/containers/systemd/qfx-kafka.container`) or `podman generate systemd` unit, and
   `loginctl enable-linger g6pro`. Verify with a deliberate g6pro reboot.
4. **Drop the anonymous volumes.** Mount only `qfx-kafka-data` at the real `log.dirs`; check the two
   anonymous volumes are empty or unused before removing them.
5. **Explicit retention.** `retention.ms` and `retention.bytes` on `qf-telemetry` (e.g. 7 d / 5 GiB;
   disk is 421 GiB free, so size is a sanity cap, not a constraint).
6. **Producer durability.** In the forwarder: `acks='all'`, `retries` ≥ 5,
   `max_in_flight_requests_per_connection=1` (ordering under retry). On a single broker `acks='all'`
   costs nothing and is correct if a second broker ever appears.
7. **Consumer replay-safety.** `auto_offset_reset='earliest'` plus de-duplication on `event_id`
   before the AMARA insert, so a lost group offset replays instead of silently dropping.
8. **Unused topics.** Confirm no producer/consumer uses `qf-telemetry-test` and
   `quantum-telemetry-raw` (grep + `kafka-consumer-groups.sh --describe --all-groups`), then delete.

Verify: forwarder keeps publishing (offset climbs), consumer keeps logging `[INGESTED]`,
`kafka-consumer-groups.sh --describe` shows lag ≈ 0.

## Phase 1 — authenticated, encrypted transport (SASL_SSL + SCRAM + ACLs)

1. **Kafka CA and broker cert.** New CA dedicated to Kafka (`~/.config/quantumflex/kafka-ca/`
   on the Yoga, 0700). Broker cert with SAN `IP:100.110.134.92`. Keystore/truststore into the
   container's `/etc/kafka/secrets` volume, 0600, owned by the container uid.
2. **Add a second listener, keep the old one.**
   ```
   KAFKA_LISTENERS=PLAINTEXT://0.0.0.0:9092,SASL_SSL://0.0.0.0:9094,CONTROLLER://127.0.0.1:9093
   KAFKA_ADVERTISED_LISTENERS=PLAINTEXT://100.110.134.92:9092,SASL_SSL://100.110.134.92:9094
   KAFKA_LISTENER_SECURITY_PROTOCOL_MAP=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT,SASL_SSL:SASL_SSL
   KAFKA_SASL_ENABLED_MECHANISMS=SCRAM-SHA-512
   ```
   Publish `100.110.134.92:9094`. Controller moves to loopback.
3. **SCRAM principals** (`kafka-configs.sh --alter --add-config 'SCRAM-SHA-512=[password=…]'`):
   - `qf-telemetry-producer` — Yoga forwarder
   - `qf-amara-consumer` — Yoga consumer
   - `qf-admin` — super user, used only from inside the container
   Passwords into `~/projects/beta/secrets/kafka-*.env` (existing 0600 pattern), loaded by the
   user units via `EnvironmentFile=`.
4. **Authorizer, deny by default.**
   ```
   KAFKA_AUTHORIZER_CLASS_NAME=org.apache.kafka.metadata.authorizer.StandardAuthorizer
   KAFKA_ALLOW_EVERYONE_IF_NO_ACL_FOUND=false
   KAFKA_SUPER_USERS=User:qf-admin;User:ANONYMOUS
   ```
   `User:ANONYMOUS` is a temporary allowance so the PLAINTEXT listener keeps working during
   migration; it is removed in step 7.
   ACLs: producer → `Write`,`Describe` on topic `qf-telemetry`; consumer → `Read`,`Describe` on
   `qf-telemetry` and `Read` on its group. Nothing else.
5. **Move clients.** Forwarder and consumer get `security_protocol='SASL_SSL'`,
   `sasl_mechanism='SCRAM-SHA-512'`, `ssl_cafile=<kafka CA>`, broker `100.110.134.92:9094`.
   kafka-python-ng 2.2.3 supports SCRAM and SSL.
6. **Prove the deny.** From the Yoga: wrong password → auth failure; producer creds trying to
   read → authorization failure; consumer creds trying to write → authorization failure.
7. **Close the old door.** Remove the PLAINTEXT listener and `User:ANONYMOUS`, unpublish 9092,
   update the Tailscale ACL from `g6pro:9092` to `g6pro:9094`, update
   `src/infrastructure_status.py`, `mesh_discovery.py` and the integration report checks.

Rollback at any step before 7: point clients back at 9092; the PLAINTEXT listener is still there.

## Phase 2 — signed pulses (message integrity + ledger bridge)

1. Forwarder signs each pulse: Ed25519 over the canonical JSON (`sort_keys=True`,
   `separators=(',',':')`) with a dedicated telemetry key, carried as
   `{"payload": …, "sig": "<hex>", "key_id": "qfx-yoga-telemetry-v1"}`.
2. Consumer verifies against a pinned public key before AMARA insert or Athena embed. Unsigned or
   bad-signature messages are counted, logged, and dropped — never embedded.
3. The same verified pulse is forwarded to the evidence engine as
   `TELEMETRY|<event_id>|<payload>|<sig>` over the :9444 mTLS socket, and the returned state root is
   stored on the AMARA row. This is roadmap step 3 ("pulses into the ledger").

Depends on: the IPC honesty fix being signed and live, so `STATUS`/`ACK` replies mean something.

## Phase 3 — observe it

- Consumer lag and last-ingest age into `qf-monitor`; Telegram alert when lag grows or ingest
  stalls > 5 min (independent of Kafka, per the single-broker reality).
- Auth/authorization failure counts from the broker log into the same alert path.

**Done 2026-11-25** in `scripts/qf_alert_watch.py` (unit `qf-alert-watch`), not `qf-monitor`:
- Stall: the existing `pipeline:fresh` check (no `telemetry_log` row for 5 min, read from
  Postgres, so it does not depend on Kafka).
- `kafka:lag`: committed-vs-end offsets for `qf-amara-athena-group`, read with the consumer's own
  SCRAM identity (it never joins the group). A fault when lag > 30 (~10 min at ~3 pulses/min) and
  not shrinking since the last reading, so a spool replay that is draining does not alert.
- Broker auth: every new `Failed authentication` (container log) and `is Denied`
  (`/opt/kafka/logs/kafka-authorizer.log`) line on g6pro, read over SSH once a minute, with a
  timestamp cursor kept in the watcher's state. On first run it sets a baseline and does not replay old lines.
- `kafka:observed`: alerts if lag or the auth log has been unreadable for 10 min, so a broken
  probe cannot hide the other two signals.
- Verified live: a deliberate bad-password login from the Yoga reached Telegram as
  `[CRITICAL] 5 Kafka broker auth failure(s)/ACL denial(s) on g6pro` within one cycle.

## Out of scope (deliberately)

- A second broker or replication. One 7.4 GiB laptop; the spool is the HA story.
- New topics (`orchestration.tasks`, inference request/response). Not until Phase 1 and 2 are
  done — more topics on an unauthenticated broker widen the door.
- Moving embeddings to g6pro — separate change; the ACL already admits `g6pro:11434` from the Yoga.
