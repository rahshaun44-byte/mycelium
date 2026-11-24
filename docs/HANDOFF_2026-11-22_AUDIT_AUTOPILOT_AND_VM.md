# Handoff — 2026-11-22: audit autopilot, payment sandbox, and the next step (VM "fruiting body")

**Audience:** the next LLM session working in `~/mycelium` on qfx-yoga.
**Author:** Claude Code session of 2026-11-21/22. Every claim below was checked against the live system or the
code on 2026-11-22 unless marked otherwise. Read §1 before touching anything.

---

## 1. Rules that override your defaults

1. **Verify, don't trust documents.** Much of this repo's documentation was written by AI tools and overstates what
   the code does. Proven examples from this session: the Morpho "Halmos proofs" were arithmetic identities that never
   called Morpho; the C++ engine's `UNLOCK` handler answers `ACK|NODE_UNLOCKED` to anything; several production-gate
   checks are hard-coded to PASS. Before you repeat a claim, run the command that proves it.
2. **No third-party code runs on the host with access to secrets.** This host holds a Circle entity secret
   (`~/.config/qf/`), Telegram bot token (`~/.untether/untether.toml`), SSH keys, and the release trust anchor
   (`~/.local/libexec/quantumflex/`). Audit harnesses run only inside the bwrap sandbox (§4) or, next, the VM (§6).
3. **Bounty rules:** local-only testing. Never send transactions to a mainnet or public testnet of a bounty target.
   Never auto-submit anything. US eligibility must be confirmed from the program terms (the user lives in the US).
4. **Sealed files.** `artifacts/qf_production_01_manifest.json` seals 23 artifacts (including
   `sentinel/intelligence/athena_three_layer_gate.py` and `scripts/quantumflex_production_gate.py`). Editing a sealed
   file breaks the seal and needs a signing ceremony. Check with `python3 scripts/qf_production_01_ceremony.py --verify-seal`.
5. **The engine's provenance gate** (`ExecStartPre=~/.local/libexec/quantumflex/verify-provenance
   release/PROVENANCE_MANIFEST.json --repo-root ~/mycelium`) must print `VERDICT: TRUSTED` or the engine will not
   start. Run it before stopping services. Do not write to `~/.local/libexec`.
6. **Live financial actions stay locked.** The production gate reads DENIED (8/14) by design. Do not flip
   `STRIPE_LIVE_FULFILLMENT_APPROVED` or wire `dispatch_live_transfer`.
7. Other sessions (Antigravity, another Claude) edit this repo concurrently. `git status` / `git log -5` first.

## 2. Reboot readiness (verified 2026-11-22)

| Item | State |
|---|---|
| systemd user lingering | `Linger=yes`: user services start at boot without login |
| 17 QF user services + 6 timers | all `enabled` (incl. `qf-opportunity-watch.timer` 08:30, `qf-audit-autopilot.timer` 09:00; both `Persistent=true`) |
| Engine provenance gate | `TRUSTED -> ALLOW EXECUTION` (13/13) on current tree |
| Production seal | Ed25519 valid, 23 artifacts, Merkle `349f4c55…` |
| Swap | zram0 (pri 100) + `/swapfile` 8G (pri 10, in `/etc/fstab` line 13) |
| Ollama limits | `/etc/systemd/system/ollama.service.d/override.conf`: MemoryHigh 7G, MemoryMax 8G, q8_0 KV, 1 model |
| Things that would NOT survive | `/tmp` is tmpfs. OpenCode test fixture moved to `~/.local/share/qf/opencode-tool-test/` (run `run_check.sh`) |
| VM `qfx-guest` | persistent, autostart **off** on purpose until configured (§6) |

Quick post-reboot check:
```bash
systemctl --user list-units --type=service,timer --no-legend --plain | grep -iE 'amara|api-node|athena|qf-|quantum|opa|qflex|immune|swarm|active-defense|sentinel|neurogenesis' | awk '$3!="active"'   # expect no output
~/.local/libexec/quantumflex/verify-provenance ~/mycelium/release/PROVENANCE_MANIFEST.json --repo-root ~/mycelium | tail -1
curl -s http://127.0.0.1:9001/api/v1/telemetry/beacon/status    # Pixel health = signed beacon, not ping
```

## 3. What was done (2026-11-21 → 22), with commits

**Operations**
- Full ordered restart of all user services; procedure and order recorded in local `CLAUDE.md` ("Seal & restart").
  `CLAUDE.md` is gitignored (removed in f913aa0); edits there are host-local.
- Finding: since `923674e` the C++ engine boots straight to ACTIVE; there is no real unseal/lock. The "lock" today
  is seal + provenance gate. Restoring a real LOCKED boot is an open decision for the user (§7).
- Uncommitted work from many sessions was sorted into 11 commits (`b153d93`..`16a471d`); gitleaks over the branch
  found only false positives. Held back: the Tailscale ACL change (its pin in `docs/assurance/PINNED_RUNTIME_MANIFEST.json`
  no longer matches its signature; needs an A5 re-sign).

**Settlement (Circle, sandbox only)**
- `b94f780` fixed three real defects in `api_node/circle_usdc_settlement.py`: float rounding of money (now exact
  Decimal), fingerprint rebinding on wallet change, reconciliation reporting CONFIRMED over FAILED.
- `ae201db`, `37c1f12` — `api_node/circle_sandbox_transport.py` + `scripts/circle_sandbox.py` CLI: sandbox-only
  (refuses non-`TEST_API_KEY` and mainnet chains), fresh RSA-OAEP ciphertext per request, store moves to
  REQUEST_SUBMITTED before HTTP, persisted gateway tx id, confirm only on COMPLETE with id/recipient/amount match.
- Live on ARC-TESTNET (chainId 5042002): 0.25 USDC wallet-to-wallet `0x57eb…56bc → 0x2d73…765a`, txHash
  `0x50014b67…3ccd`, verified from Arc RPC logs. `c9b10de` recovery drill: drop-before-send and lost-response-after-accept
  each produced exactly one on-chain transfer. Limits: no live PENDING observed (Arc confirms in 1 block).
- Revenue bridge (Stripe → `src/quantumflex_revenue_engine.py`) deliberately **parked** while revenue is $0. If built:
  `verified_transactions` is immutable and has no livemode field — reject `livemode=false` or test payments become
  permanent revenue.

**Security research**
- No live public audit contests (Sherlock last public contest 2026-07; Code4rena wound down 2026-05).
- Robinhood Chain bounty (Cantina): workspace `audit_targets/robinhood-chain/` (gitignored; README inside).
  Stock tokens are BeaconProxies → registry `0xe10b…1b00` → `Stock` impl `0xb35490d6…`; local build byte-identical.
  8/8 invariant tests pass; factory init verified atomic on-chain. No payable finding.
- Ondo Perps rejected (web-only scope, excludes US). Reserve triaged: all scope multiply audited, including r5.0.0
  (Certora 2026-04, Pashov 2026-08 — not on the bounty's known-issues list).
- Antigravity's audit reports: Morpho (007) corrected (Halmos overclaim), EigenLayer (008) confirmed by rerun.
  001–006 unreviewed. Reports live untracked in `docs/evidence/audits/`.

**Automation built today**
- `e0dc5f3` `scripts/qf_opportunity_watch.py` + timer: Telegram on Robinhood beacon change, new Sherlock contest,
  new Cantina competition/bounty, or a failing check.
- `c1402dc` goal engine fix (`scripts/qf_audit_goal_engine.py`): selection is fail-closed on recorded facts
  (US eligibility, terms ≤30 days, in-scope change after last audit); runs are `TESTS_PASSED_UNREVIEWED` until a
  review is recorded; blocked candidates listed with reasons.
- `b2198f4`, `eaddf7e` `scripts/qf_audit_autopilot.py` + timer (§4).

## 4. The audit autopilot as it is now

Daily 09:00 (`qf-audit-autopilot.service`):
1. Integrity preflight — refuses if `scripts/qf_audit_goal_engine.py` or `scripts/qf_audit_autopilot.py` differ from
   HEAD or engine tests fail. Rules change only via a human commit.
2. Measures `scope_last_changed` for goals with a local git clone (read-only `git fetch`). Human facts via
   `--set-fact ID us_eligible=… terms_checked_on=… last_audit_date=…` (stored in tracked `docs/evidence/audits/QF_AUDIT_FACTS.json`).
3. Selects via `selection_gate()`. Today: nothing selectable (Lido blocked: eligibility not recorded).
4. Runs the selected harness in **bwrap**: `--unshare-all` (no network), `$HOME` tmpfs, toolchain read-only
   (`~/.foundry`, `~/.local/bin`, `~/.local/share/svm`, `~/.local/share/uv`), only `audit_targets/<target>` writable,
   MemoryMax 2G, CPUQuota 200%, 30 min timeout. Refuses `ffi = true` (present in `audit_targets/uniswap-v4/v4-core`).
   Verified: a hostile probe could not see any secret or open a socket; EigenLayer harness runs inside it.
5. Writes proposals to `docs/evidence/audits/QF_AUTOPILOT_PROPOSALS.md`; never applies them. Telegram on change.

Known gaps: harness directories that sit *beside* a clone (eigenlayer `foundry_audit/`, sky-dss) are not measured;
bwrap shares the host kernel (a kernel exploit escapes it — the VM in §6 closes that).

Tests: `tests/test_qf_audit_goal_engine.py` (13), `tests/test_qf_audit_autopilot.py` (17).

## 5. Direction: QuantumFlex as mycelium, the VM as fruiting body, jobs as spores

The user's design intent, mapped to concrete components:

| Metaphor | Component | Property it must have |
|---|---|---|
| **Mycelium** (persistent, hidden network) | qfx-yoga host: control plane, facts + review ledgers, secrets, gate, scheduler | Never executes third-party code outside a sandbox. Holds all authority. |
| **Fruiting body** (sprouts, then is discarded) | VM `qfx-guest`, reset to a clean snapshot for every job | No secrets, no shared folders, no outbound network during a job, disposable |
| **Spore** (self-contained unit released outward) | A *job bundle*: pinned source tarball + harness + `job.json` manifest with SHA-256 of every file | Content-addressed; the VM runs exactly what the host hashed |
| **Spore return** | Result bundle copied back to the host | Treated as untrusted. Host re-checks anything that matters (e.g. re-run a claimed failing test in bwrap) before it reaches the review ledger. Never auto-submitted. |

## 6. Next work: the VM, securely (phased; do them in order)

**Existing VM (verified):** `qfx-guest` in `qemu:///session`, Debian 13 genericcloud overlay
`~/.local/share/libvirt/images/qfx-guest.qcow2` (backing `debian13-download/debian-13-genericcloud-amd64.qcow2`,
28.6 MiB written), cloud-init seed `qfx-guest-seed.iso`, 2 GiB RAM, 2 vCPU, q35, passt user networking with
`127.0.0.1:2222 → guest:22`, **no shared folders**, guest-agent channel, autostart off.
Host: KVM available, user in `kvm` + `libvirt`, 14 GiB RAM (Ollama capped at 8G → VM budget 2–3 GiB), 314 GB free.

**P0 status (2026-11-22, booted once):** seed `user-data` inspected and clean (user `qfx`, key-only SSH with
`~/.ssh/id_ed25519_qf` — public half only in the guest, password locked, root disabled, one serial diagnostic
`runcmd`, no secrets). Boot completes (sshd started, login prompt), **but the guest never gets an IPv4 lease from
passt**: `enp1s0` has only IPv6 link-local and `systemd-networkd-wait-online` fails after ~120 s, so SSH on
`127.0.0.1:2222` connects to passt but gets no banner. Host side looks normal (passt 0.0~git20260120, `--tcp-ports
127.0.0.1/2222:22`, host default route via wlp3s0 192.168.4.144/22). The qemu guest agent is not installed in the
image. **Next:** `sudo apt install libguestfs-tools` (user), then read the guest journal read-only
(`virt-cat -d qfx-guest /var/log/...` / `virt-log`) to see why DHCP failed; alternatives are a v03 seed with a
networkd config pinned to a passt-assigned address (libvirt `<ip address=… prefix=…/>` on the interface) or the slirp
(`user`) backend (note: libvirt's `<portForward>` only works with passt). Serial boot log capture method:
`cat /dev/pts/N > log &` then `virsh reset`.

**P0 — prove isolation before anything runs in it**
1. Inspect the seed ISO's cloud-init `user-data` (which SSH key, which user, any secrets) before first boot.
2. Boot, confirm SSH via `127.0.0.1:2222` with a **dedicated** keypair (`~/.ssh/qfx_guest_ed25519`, used for nothing else).
3. Install the toolchain *once* in the VM (forge, solc versions, halmos), then shut down and take an offline
   snapshot `clean-toolchain` (`virsh snapshot-create-as` or a fresh qcow2 overlay per job — prefer overlays: create
   a new overlay on a read-only base for each job and delete it after).
4. **Egress:** passt NATs outbound traffic by default. Jobs must run with no outbound network. Options to evaluate:
   switch the job-time NIC to qemu user networking with `restrict=on`, or start job VMs with no NIC and use the
   guest-agent / a serial or vsock channel to move bundles. Prove it with a probe inside the VM
   (`exec 3<>/dev/tcp/1.1.1.1/443` must fail) — mirror `tests/test_qf_audit_autopilot.py`'s sandbox tests.
5. Confirm no host paths are reachable (no 9p/virtiofs), and that the VM cannot reach host services on
   `127.0.0.1:*` (passt can map host loopback — check `9001`, `8000`, `11434`, `5432` from inside).

**P1 — spore runner**
- Host-side `scripts/qf_spore.py`: build bundle (git archive of pinned ref + harness), write `job.json`
  (`{audit_id, ref, files:{path: sha256}, cmd, timeout}`), create per-job overlay, boot, copy in, run, copy out
  `result.json` + logs, destroy overlay. Add as an alternative execution backend in `qf_audit_autopilot.py`
  (bwrap stays the default until P0 is proven). Guarded files rule still applies: commit, then it runs.

**P2 — return path**
- Parse results as untrusted input (size caps, schema check). A claimed finding is re-run on the host in bwrap at the
  same ref before it becomes a proposal. Record outcomes in the review ledger only via `--record-review`.

**P3 (optional) — LLM-assisted test generation inside the fruiting body**
- Only after P0–P2. The model writes tests *inside* the VM; output returns as a spore and becomes a proposal.
  Do not give the VM a route to host Ollama without a written decision (it creates a VM→host channel).
  Memory is the constraint: 14 GiB host, Ollama 8G cap.

## 7. Open items (owner in brackets)

- [user] Record US eligibility / terms / last-audit facts before the autopilot may select anything.
- [user] Rotate the Telegram bot token (`@qfx_chambers_bot`; it was pasted in chat). Update `~/.untether/untether.toml`; watcher and autopilot read it at send time.
- [user + ceremony] A5 re-sign for the Tailscale ACL pin; restore-or-keep decision on a real engine LOCK; fix hard-coded passes in the sealed production gate in the same ceremony.
- [user] Pixel signed beacon goes stale when the cockpit app is backgrounded.
- [agent] Stop Antigravity running audit harnesses unsandboxed (Uniswap v4-core has `ffi = true`).
- [agent] Morpho in-scope code changed upstream 2026-11-09 (after the reviewed version) — candidate for a fresh look once facts are recorded.
- [agent] Measure goals whose harness sits beside the clone (eigenlayer, sky-dss).
- [user] Epic Games R27508 / NobleReach drafts: the owner holds NO certifications (confirmed 2026-11-24). Remove any credential claim from those drafts and confirm the graduation date (2027) before submitting. qf-allow-credential-mention

## 8. Where things are

| What | Where |
|---|---|
| Host notes (gitignored) | `CLAUDE.md` |
| Assistant memory | `~/.claude/projects/-home-quant-mycelium/memory/` (MEMORY.md index) |
| Circle sandbox config/secrets | `~/.config/qf/` (0600; never copy into a VM) |
| Watcher / autopilot state | `~/.local/state/qf-opportunity-watch/`, `~/.local/state/qf-audit-autopilot/` |
| Audit workspaces | `audit_targets/` (gitignored) |
| Facts / reviews / proposals | `docs/evidence/audits/QF_AUDIT_FACTS.json`, `QF_AUDIT_REVIEWS.json`, `QF_AUTOPILOT_PROPOSALS.md` |
| Unit backups | `systemd-backup/` (live units are in `~/.config/systemd/user/`) |
