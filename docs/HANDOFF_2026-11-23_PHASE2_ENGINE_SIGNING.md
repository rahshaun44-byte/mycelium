# Handoff — Phase 2 engine signing and ledger-bridge activation

**For:** Antigravity (assisting the operator)
**From:** Claude Code session, 2026-11-23
**Repo:** `~/mycelium`, branch `feat/qf-autopilot-ops-ipc-honesty`, HEAD `831bbe1` or later

## Ground rules (read first)

1. **The operator signs, not you.** You may walk them through the commands and check output. Never
   handle, read, copy or print the private key `release_ed25519.key`, and never sign on their behalf.
   The signature exists to prove a human approved the build.
2. **One driver.** Claude Code built this and has stepped back. Do not run in parallel with another
   agent session on these machines; say so if you see one active.
3. **Never delete or move** `~/.local/share/quantum-flex-mycelium/ledger.dat` or
   `evidence.journal`. The new engine refuses to boot if either is tampered with — by design.
4. **Never `--force`, never `git push`**, never edit files under `~/.local/libexec/quantumflex/`.
5. Report output faithfully. If a check fails, stop and roll back (bottom of this file).

## What is being deployed

The C++ evidence engine (`build_check/quantum_flex_engine`, systemd user unit
`quantum-flex-engine-mycelium`, mTLS on `127.0.0.1:9444`) gains:

- a **durable, hash-chained evidence journal** (`evidence.journal`, fsynced before every ACK,
  replayed at boot and cross-checked against the root signed into `ledger.dat`). Before this, every
  restart erased all evidence: the live root `f1db61d1…0860` is `sha256("QUANTUM_FLEX_EMPTY_STATE")`.
- a **file-pinned harvester key** (`QF_HARVESTER_PUBKEY_FILE`); `SET_HARVESTER_KEY` over IPC is refused.

Then the Kafka consumer's **ledger bridge** is switched on: every signed, verified, newly stored
telemetry pulse is appended to the engine, and the engine's new root is recorded in AMARA
(`ledger_anchors`).

| | Live now | Candidate |
|---|---|---|
| engine sha256 | `52714c54f48e2fb0…3f328` | `1525d3544b8b2d4887b64151bce7bec507de99826b7a01077db583c9412f9a2d` |
| size | 2259136 | 2312400 |
| source commit | `b670dda` | `a301994` |

Only that one artifact changes in the signed manifest. Two independent builds of `a301994` produced
the identical hash.

**Already staged (inert until the new binary runs):**
- `~/.local/share/quantum-flex-mycelium/harvester_ed25519.hex` (0400) =
  `0fd9c0cdba8f662e63ac7a8479b713040af3a2ae2371345b8a7afa60a925761b`
- `~/.config/systemd/user/quantum-flex-engine-mycelium.service.d/60-harvester.conf`
- AMARA table `ledger_anchors` (migration `scripts/sql/008_ledger_anchors.sql`, applied)

Candidate files: `build_ipcfix/release_candidate2/` — `quantum_flex_engine`,
`PROVENANCE_MANIFEST.candidate.json`, `manifest.diff`, `SIGNING_STEPS.md`.

## Part A — signing (operator runs; you guide and check)

Follow `build_ipcfix/release_candidate2/SIGNING_STEPS.md` steps 1–6 exactly. Expected:

| Step | Expect |
|---|---|
| 1 `sha256sum` | `1525d3544b8b2d4887b64151bce7bec507de99826b7a01077db583c9412f9a2d` |
| 2 backup | new dir `~/.local/share/quantum-flex-mycelium/resign-backup-<timestamp>` with 3 files |
| 3 install | no output |
| 4 key check | `KEY-MATCHES-PIN` — **stop if absent** |
| 4 sign | `[+] Provenance manifest written…`, `key_id: mycelium-a5-ed25519-v1`, `Artifacts bound: 13` |
| 5 diff | `MATCH` |
| 6 gate | `VERDICT: TRUSTED -> ALLOW EXECUTION` (13/13) |

Hazard: the generator overwrites `release/PROVENANCE_MANIFEST.json` **before** signing. If step 4
fails, roll back before anything restarts. Do not reboot between step 3 and step 6.

## Part B — restart and verify the engine (you may run these)

```bash
cd ~/mycelium
M=~/.local/share/quantum-flex-mycelium/mtls
STATUS() { ./venv/bin/python3 scripts/qf_ipc_client.py --port 9444 --cert $M/client.crt --key $M/client.key --ca $M/ca.crt --line STATUS; }

STATUS                                              # before: ACK|ACTIVE|f1db61d1…0860
systemctl --user restart quantum-flex-engine-mycelium
sleep 5; systemctl --user is-active quantum-flex-engine-mycelium     # active
tail -n 20 ~/.local/state/quantum-flex-mycelium/engine.log | grep -E "TRUSTED|Evidence journal|Harvester|ACTIVE|Halt"
STATUS                                              # still ACK|ACTIVE|f1db61d1…0860
```

The log must show, in this boot:
- `VERDICT: TRUSTED -> ALLOW EXECUTION`
- `Evidence journal replayed: 0 entries, root f1db61d1a68d13d0...`
- `Harvester key loaded from file (0fd9c0cdba8f662e...).`
- `Engine is ACTIVE.`

If the unit is not `active` or the log shows `System Halt`, **roll back** (bottom).

## Part C — switch on the ledger bridge (you may run these)

```bash
cat > ~/.config/systemd/user/qf-kafka-consumer.service.d/70-ledger-bridge.conf <<'EOF'
# Phase 2 part 3: hand verified, newly stored pulses to the evidence engine.
[Service]
Environment=QF_LEDGER_BRIDGE=1
EOF
systemctl --user daemon-reload && systemctl --user restart qf-kafka-consumer
sleep 50
journalctl --user -u qf-kafka-consumer --since '-55s' --no-pager -o cat | grep -E "Ledger bridge|\[LEDGER\]|SECURITY|ERROR"
```

Expect `Ledger bridge: ON`, then roughly every 15 s `[LEDGER] <event_id> -> anchored`.

Verify end to end:

```bash
STATUS                                              # root is no longer f1db61d1… — first real evidence
wc -l ~/.local/share/quantum-flex-mycelium/evidence.journal      # grows by 1 per pulse
podman exec amara-matrix psql -U rocky -d telemetry -Atc \
  "select count(*) from ledger_anchors;" -c \
  "select a.event_id, left(a.state_root,16), t.timestamp from ledger_anchors a join telemetry_log t using (event_id) order by a.anchored_at desc limit 3;"
ls -l ~/.local/share/quantum-flex-mycelium/ledger_outbox.jsonl 2>/dev/null || echo "outbox empty (good)"
```

The latest `ledger_anchors.state_root` must equal the root `STATUS` reports (if no new pulse arrived
in between).

## Part D — restart test on the live engine

```bash
R1=$(STATUS); echo "$R1"
systemctl --user restart quantum-flex-engine-mycelium; sleep 5
R2=$(STATUS); echo "$R2"
grep "Evidence journal replayed" ~/.local/state/quantum-flex-mycelium/engine.log | tail -1
```

`R2` must equal `R1` (unless a pulse landed in between — then `R2` equals the newest
`ledger_anchors` root), and the replay line must show N > 0 entries. During the restart the bridge
queues pulses in `ledger_outbox.jsonl`; it drains on the next pulse.

Then:

```bash
./venv/bin/python3 -m pytest -q -p no:cacheprovider tests/test_adversarial_failure_modes.py   # 19 passed
./venv/bin/python3 scripts/assurance/qf_a8_live_mutation_guard.py                          # PASS
```

## Part E — record it

```bash
mkdir -p systemd-backup/qf-kafka-consumer.service.d
cp ~/.config/systemd/user/qf-kafka-consumer.service.d/70-ledger-bridge.conf systemd-backup/qf-kafka-consumer.service.d/
git add release/PROVENANCE_MANIFEST.json release/PROVENANCE_MANIFEST.sig systemd-backup/qf-kafka-consumer.service.d/70-ledger-bridge.conf
git commit -m "release(a5): operator re-sign admitting the durable evidence journal (a301994); ledger bridge on"
```

Put the observed values (new root, journal entry count, `ledger_anchors` count, R1/R2) in the commit
body. Do not commit anything else that is untracked (several files are deliberately held back, among
them `docs/evidence/audits/USDT0_*` — undisclosed findings, public remote exists).

## Rollback (any failure in B–D)

```bash
B=<the resign-backup dir from step 2>
rm -f ~/.config/systemd/user/qf-kafka-consumer.service.d/70-ledger-bridge.conf
systemctl --user daemon-reload && systemctl --user restart qf-kafka-consumer
cp -p "$B"/PROVENANCE_MANIFEST.json "$B"/PROVENANCE_MANIFEST.sig release/
install -m 0700 "$B"/quantum_flex_engine build_check/quantum_flex_engine
~/.local/libexec/quantumflex/verify-provenance release/PROVENANCE_MANIFEST.json --repo-root ~/mycelium   # TRUSTED
systemctl --user restart quantum-flex-engine-mycelium
```

`evidence.journal` may stay; the old engine ignores it and a later upgrade replays it.

## Known, not problems

- Kafka telemetry keeps flowing throughout; the bridge never blocks it.
- `ERR|SECURITY VIOLATION: Attempted to overwrite locked evidence.` from the engine = a duplicate;
  the bridge counts it as already anchored.
- `[SECURITY] Dropping …` in the consumer log = a forged/unsigned pulse rejected (Phase 2 working).

## Background, if needed

- `docs/KAFKA_HARDENING_PLAN.md`, `docs/KAFKA_PHASE1_CUTOVER.md`, `docs/KAFKA_PHASE0_G6PRO_RUNBOOK.md`
- Commits: `2f20882` harvester file-only, `44da21f` journal, `a301994` bridge, `c8f6879` signed pulses
- Code: `src/core/evidence_journal.cpp`, `src/core/local_node.cpp` (`load_state`, `append_evidence`),
  `src/ledger_bridge.py`, `src/engine_ipc.py`, `api_node/kafka_consumer.py`
- Journal tests: `cmake --build build_ipcfix --target test_evidence_journal && build_ipcfix/test_evidence_journal` (21/21)
