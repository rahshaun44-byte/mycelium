# Kafka Phase 0 — g6pro runbook

Companion to `docs/KAFKA_HARDENING_PLAN.md`. Facts gathered read-only on 2026-11-23:

- podman 5.4.2 with quadlet; linger `yes`; `podman-restart.service` enabled (the broker JVM
  restarted with the host tonight — boot survival already works).
- Container `qfx-kafka` runs image id `47dccc76…`, which is exactly
  `docker.io/apache/kafka@sha256:77e3df9054047a88b520d0cc46e16696d3b22022e1d580aeccd2632df6532837`
  (Kafka 4.3.1). Pinning changes no bytes.
- `qf-telemetry` showed `retention.ms=604800000` (7 d) — but as the **broker default**, not a
  topic setting (corrected during execution; it is now set on the topic). `retention.bytes=-1`.
- Data: named volume `qfx-kafka-data` → `/tmp/kraft-combined-logs` (68 MB). `CLUSTER_ID=MkU3OEVBNTcwNTJENDM2Qk`.
- Three image-declared anonymous volumes (`/var/lib/kafka/data`, `/etc/kafka/secrets`,
  `/mnt/shared/config`) are empty; six more dangling anonymous volumes are empty and unused.

Order: 1 → 2 → 3 → 4 → 5. Steps 1–3 need no downtime. Step 4 is ~30 s of broker downtime;
the Yoga forwarder spools during it and replays after (safe now: the consumer de-duplicates on
`event_id`).

All commands run on g6pro as user `g6pro` unless marked **[console]** or **[Yoga]**.

## 1. Confirm the live tailnet ACL **[console]**

Tailscale admin → Access controls. Find the rule granting `tag:host` → `g6pro:9092`.

- It must exist, and **no other source** may reach `g6pro:9092` (`*`, `autogroup:member`,
  `tag:mobile`, `tag:pavilion` must not appear with 9092).
- Compare against `docs/tailscale_acl_policy.hujson` lines 82–95. If live and repo differ, the
  live policy wins for safety — fix the repo to match (and that file is in the A5 runtime pin,
  so a repo change needs a re-sign).

And the host firewall:

```bash
sudo ufw status numbered | grep -E '9092|9094|11434'
```

Expect 9092 allowed from the Yoga's tailnet address `100.72.3.123` only (no `Anywhere`).

## 2. Delete the two unused topics

Verified unused from both sides (no references in either repo, no consumer groups;
`qf-telemetry-test` holds 1 message, `quantum-telemetry-raw` 0).

```bash
K="podman exec qfx-kafka /opt/kafka/bin"
$K/kafka-topics.sh --bootstrap-server localhost:9092 --delete --topic qf-telemetry-test
$K/kafka-topics.sh --bootstrap-server localhost:9092 --delete --topic quantum-telemetry-raw
$K/kafka-topics.sh --bootstrap-server localhost:9092 --list     # expect __consumer_offsets, qf-telemetry
```

## 3. Size cap on `qf-telemetry`

Time retention is already 7 d. Add a 5 GiB safety cap (disk has 421 GiB free; this is a
runaway-producer brake, not a constraint):

```bash
$K/kafka-configs.sh --bootstrap-server localhost:9092 --alter --entity-type topics \
  --entity-name qf-telemetry --add-config retention.bytes=5368709120
$K/kafka-configs.sh --bootstrap-server localhost:9092 --entity-type topics \
  --entity-name qf-telemetry --describe | grep retention
```

## 4. Move the broker to a pinned quadlet (~30 s downtime)

**Never let two brokers run on `qfx-kafka-data` at once.** The old container is stopped before
the new one starts. Do not reboot between 4b and 4e.

### 4a. Write the unit

`~/.config/containers/systemd/qfx-kafka.container`:

```ini
[Unit]
Description=QuantumFlex Kafka KRaft broker (pinned digest)

[Container]
ContainerName=qfx-kafka
Image=docker.io/apache/kafka@sha256:77e3df9054047a88b520d0cc46e16696d3b22022e1d580aeccd2632df6532837
PublishPort=100.110.134.92:9092:9092
Volume=qfx-kafka-data:/tmp/kraft-combined-logs
Volume=qfx-kafka-vardata:/var/lib/kafka/data
Volume=qfx-kafka-secrets:/etc/kafka/secrets
Volume=qfx-kafka-sharedcfg:/mnt/shared/config
Environment=CLUSTER_ID=MkU3OEVBNTcwNTJENDM2Qk
Environment=KAFKA_NODE_ID=1
Environment=KAFKA_PROCESS_ROLES=broker,controller
Environment=KAFKA_CONTROLLER_QUORUM_VOTERS=1@localhost:9093
Environment=KAFKA_CONTROLLER_LISTENER_NAMES=CONTROLLER
Environment=KAFKA_LISTENERS=PLAINTEXT://0.0.0.0:9092,CONTROLLER://0.0.0.0:9093
Environment=KAFKA_ADVERTISED_LISTENERS=PLAINTEXT://100.110.134.92:9092
Environment=KAFKA_LISTENER_SECURITY_PROTOCOL_MAP=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT
Environment=KAFKA_LOG_DIRS=/tmp/kraft-combined-logs
Environment=KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR=1
Environment=KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR=1
Environment=KAFKA_TRANSACTION_STATE_LOG_MIN_ISR=1
Environment=KAFKA_HEAP_OPTS=-Xms512m -Xmx1024m

[Service]
# The publish address is the Tailscale IP; if tailscale0 is not up yet at boot the bind
# fails, so keep retrying rather than giving up.
Restart=always
RestartSec=10
TimeoutStartSec=180

[Install]
WantedBy=default.target
```

The environment block is copied from the running container (`podman inspect`). The four image
volumes become named volumes, so recreating no longer leaves anonymous ones behind; the
`qfx-kafka-secrets` volume is where Phase 1's keystores will go.

Check the generator accepts it (prints the generated unit; no changes made):

```bash
/usr/libexec/podman/quadlet -dryrun -user 2>&1 | sed -n '/qfx-kafka/,$p' | head -40
```

### 4b. Stop and set aside the old container (keep it for rollback)

```bash
podman stop qfx-kafka
podman rename qfx-kafka qfx-kafka-old
```

### 4c. Start the quadlet

```bash
systemctl --user daemon-reload
systemctl --user start qfx-kafka.service
systemctl --user status qfx-kafka.service --no-pager | head -5
podman ps --format '{{.Names}} {{.Image}} {{.Status}} {{.Ports}}'
```

Expect `qfx-kafka docker.io/apache/kafka@sha256:77e3df90… Up …  100.110.134.92:9092->9092/tcp`.

### 4d. Verify the data came across

```bash
$K/kafka-topics.sh --bootstrap-server localhost:9092 --describe --topic qf-telemetry | head -2
$K/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe --group qf-amara-athena-group
```

Expect `qf-telemetry` present and the group's `CURRENT-OFFSET` continuing from before (≈ 4600+),
lag returning to 0 within a minute. **[Yoga]** I check that the forwarder replayed its spool and
the consumer logged `[INGESTED]` with no duplicate `event_id`s.

### 4e. Remove the old container

Only after 4d passes:

```bash
podman rm qfx-kafka-old
```

### Rollback (any failure in 4c–4d)

```bash
systemctl --user stop qfx-kafka.service
podman rename qfx-kafka-old qfx-kafka
podman start qfx-kafka
```

Then move the quadlet file aside and `systemctl --user daemon-reload`.

## 5. Prune the dangling volumes

After 4e the old container's three anonymous volumes are dangling too. List what would go:

```bash
podman volume ls --filter dangling=true --format '{{.Name}}' | while read v; do
  printf '%s ' "$v"; du -sh "$(podman volume inspect "$v" --format '{{.Mountpoint}}')" | cut -f1; done
```

Expect only 64-hex names, each 4.0K, and never `qfx-kafka-*`. Then:

```bash
podman volume prune
```

## Done when

- live ACL and UFW admit only the Yoga to 9092
- topics: `__consumer_offsets`, `qf-telemetry`
- `qf-telemetry`: `retention.ms=604800000`, `retention.bytes=5368709120`
- broker runs from the quadlet at the pinned digest, survives a g6pro reboot
- no dangling volumes

## As executed (2026-11-23, 03:30–03:45)

1. ACL: operator pasted `docs/tailscale_acl_policy.hujson` (pinned hash `bce745aa…`); UFW shows
   9092 from the Yoga only. Yoga→g6pro 9092/11434/22 verified after.
2. Topics `qf-telemetry-test` and `quantum-telemetry-raw` deleted.
3. `retention.bytes=5368709120` and `retention.ms=604800000` set as topic configs.
4. Cutover 03:38:31 → broker serving 03:38:41. Yoga forwarder retried through the gap (no spool);
   group `qf-amara-athena-group` resumed at offset 4668, lag 0; 86/86 stored `event_id`s distinct.
   Old container removed. Unit is `generated` and linked into `default.target.wants`.
   Note: the generated `ExecStart` uses `podman run --replace`, which deletes any container named
   `qfx-kafka` — that is why the old one must be renamed before the unit starts.
5. Nine empty anonymous volumes removed by name. Remaining: the four `qfx-kafka-*` named volumes.

Not yet done: a deliberate g6pro reboot to prove boot survival end to end.

### Host hardening (same session, 03:50–04:31)

- Patched; `unattended-upgrades` installed and enabled; kernel 6.12.118 after the reboot test.
- sshd: `/etc/ssh/sshd_config.d/10-qf-hardening.conf` — key-only, no root, no X11, `AllowUsers g6pro`.
- Disabled: avahi-daemon (service + socket), cups-browsed, ModemManager.
- UFW: port 22 was never open to Anywhere (rule 3: tailnet-only from the Yoga; rule 9: LAN fallback
  from the Yoga's DHCP address 192.168.4.144). Removed a redundant any-interface SSH rule added in
  error, and both 8090 rules (nothing listens on 8090). 04:35: the LAN SSH fallback (Yoga's DHCP
  address) removed by operator choice — no dependence on the router. SSH is tailnet-only; the last
  resort is g6pro's own keyboard. Verified from the Yoga: LAN :22 unreachable, tailnet SSH/9092/11434 OK.
  Remaining: loopback, Tailscale UDP 41641, Yoga→22/11434/9092 on tailscale0, Pixel→11434 on tailscale0.
- Open: no disk encryption (LUKS needs a reinstall).
