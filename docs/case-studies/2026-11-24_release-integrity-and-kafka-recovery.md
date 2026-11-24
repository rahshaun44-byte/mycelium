# Case study: one day of finding and fixing integrity and reliability gaps in QuantumFlex

**Author:** Rahshaun Chambers. **Date:** 2026-11-24. **System:** QuantumFlex / Mycelium, a self-hosted security and telemetry platform running on an Ubuntu laptop, a Debian Kafka broker and an Android phone over a private VPN.

**Outcome:** two seal-breaking fixes were reconciled through a key-signed release ceremony, three Kafka reliability bugs were fixed (one was silent data loss), and two gaps in test coverage were closed. The full suite went from 10 failures to **1,794 passed, 0 failed**.

AI coding tools (Claude Code) did most of the hands-on investigation and implementation under my direction. I set the scope and approved every change. All signing was done with my offline key.

---

## 1. Starting point

- The phone dashboard kept reporting "Local inference unavailable". Root cause: a 180-second timeout on a 7.6B local model with a 16,000-character chat history. The fix was a smaller model plus a 4,000-character cap on history.
- A security policy (an OPA/Rego Gatekeeper for hardware attestation) failed closed on malformed input but **lost the forensic record** of it. The fix makes the policy always emit a record, with test-first Rego and Rust tests.
- Both fixes touched files covered by a **cryptographic production seal**: Ed25519 over a Merkle root of 23 critical files. The seal check failed. That was correct behaviour, and it raised the real question: *how do you change sealed software honestly?*

## 2. Treating the seal failure as an investigation, not an obstacle

1. **Preserved the old baseline.** The original Merkle root and both files' sealed hashes went into an evidence record before anything else changed.
2. **Proved the scope of change.** The Rego file diff was exactly one commit, and its parent hashes to the sealed value. The second file is not tracked by git, so I rebuilt the sealed version by reversing the recorded edit. **It hashed byte-for-byte to the sealed digest.** The other 21 files matched unchanged.
3. **Classified every test failure.**

   | Group | Count | Finding |
   |---|---|---|
   | Caused today, fixed | 4 | My new pre-commit guard broke in git worktrees (3). **Mutation testing** showed one deliberately broken variant of the new policy passing every test, so the tests were too loose; one exact-match assertion caught it. |
   | Expected until reseal | 4 | Seal comparisons |
   | Older than today | 2 | A stale proof bundle (reproduced at a commit from before my changes); a grant-dossier binding (see §5) |
   | Not reproducible | 1 | Seen in run 1 only. Recorded as unrecoverable because the first log was truncated. Lesson: always keep the full log. |

4. **Found a coverage gap.** The engine's startup gate (a provenance manifest) did not cover either changed file, so the seal was their only protection.

## 3. The Kafka pipeline: measuring, then tracing one event end to end

- **Lag measured, not assumed.** A read-only probe compared the consumer group's committed offsets with the end offsets: 0, three times. Latency from publish to ingest was about 0.06 s.
- **Instability found.** The consumer crashed 3 times in 24 hours with `CommitFailedError` after heartbeat expiry. No data was lost thanks to replay protection, but it bounced the service.
- **Idempotency checked in the database:** 0 of 4,066 stored pulses lacked a ledger anchor, and replays were skipped before any downstream work.
- **One pulse traced end to end:** origin, then Kafka, then signature, then consumer, then PostgreSQL, then ledger, then offset. I verified the signature with the consumer's own function on the exact broker bytes, with a tampered copy as a negative control, and confirmed the private key derives the pinned public key. **The trace showed the pulse was in Kafka twice**: byte-identical, at consecutive offsets. Root cause: a 1.5-second producer request timeout that was too short for the Wi-Fi link, so the producer re-sent writes that had already succeeded (about 0.7% of messages).

## 4. Fixes (each test-first)

| Fix | Bug | Proof |
|---|---|---|
| Catch `CommitFailedError` and rejoin; session 10 s → 30 s | Crash after a rebalance | Unit tests; consumer rejoined its group live after restart |
| **Seek back and retry a failed pulse** | **Silent data loss.** On a database error the consumer moved on, and the next commit skipped the failed pulse. The old test asserted this behaviour. | Failing test first. Verified against the **real broker** that a mid-iteration `seek()` re-delivers the record. |
| Producer request timeout 1.5 s → 10 s, send wait 12 s | Duplicate writes | Test locks the timing relationship. An idempotent producer was not available in the installed client, which I checked before proposing it. |
| ARIA truncation boundary tests | Could the cap drop instructions? | System prompt and current request always arrive in full; only the oldest history is cut |

## 5. The release ceremony

Done with the offline release key (LUKS-encrypted USB) after I had reviewed the diffs:

1. Verified the USB checksums. Confirmed the key matches **both** pinned public keys.
2. Backed up every release file.
3. Added the two files to the provenance manifest and signed it: **15/15 TRUSTED**.
4. Resealed. The new root is exactly the reviewed drift root, with **Ed25519 valid over 23 files**. The old root is preserved.
5. Regenerated the proof bundle: bit-exact with the seal.
6. **Rebooted the engine through the gate:** TRUSTED, evidence journal replayed **4,841 entries**, ACTIVE. The state root agreed with the ledger.
7. Shredded the temporary key copy and locked the USB.

**Grant-dossier binding:** the last failing test compared today's files with the corpus submitted to a grant program. Instead of rewriting the recorded hash, I searched git history for the commit that reproduces it byte-for-byte and **pinned the test to the submitted corpus**. A second test fails if any corpus file changes later without a documented reason.

## 5b. Follow-up the same evening: upgrading the Kafka client for idempotent producing

The trace in §3 left one root cause partly open. A longer timeout makes producer retries rarer, but it cannot rule them out. Kafka's **idempotent producer** fixes this on the broker side: each producer gets an ID and sequence numbers, and the broker drops retried copies. The installed client (the `kafka-python-ng` 2.2.3 fork) did not support it, so I checked that before proposing it.

1. **Isolated first.** I installed `kafka-python` 3.0.13 in a throwaway virtual environment and ran the 48 Kafka tests against it. All passed.
2. **Real broker, read-only.** Ran the seek-rewind probe and a committed-offset probe against Kafka 4.3.1 over SASL_SSL/SCRAM, both without joining the live consumer group. One API change surfaced: the admin call for group offsets was renamed and its result is now nested by group. Only my probe used it, not production code.
3. **Swapped live with a written rollback.** The fork and the original share the `kafka` module name, so the fork had to be uninstalled first. The forwarder was restarted first, because if the broker's ACL had refused idempotent writes, pulses would have gone to the local spool rather than being lost.
4. **Result.** The log showed `Instantiated an idempotent producer` and the broker **granted a producer ID**, so the ACL allows it. The consumer rejoined its group, signature enforcement was unchanged, and lag stayed at 0. Every production service checked healthy afterwards.
5. **Full regression on the new library: 1,794 passed, 0 failed.**

Idempotent producing removes retry duplicates *inside Kafka*. It does not make Kafka plus PostgreSQL exactly-once. The consumer's `event_id` conflict guard and transaction ordering are still what make processing safe.

## 6. What I would do differently

- Check the sealed-file list **before** editing. I now do, and a note enforces it.
- Keep full test logs from the first run.
- Run mutation testing on every policy change, not just unit tests.

## 7. Open items (deliberately not done)

- **Signed-envelope persistence**, designed but not applied (`docs/design/SIGNED_ENVELOPE_PERSISTENCE.md`). It closes the theoretical "stored but never anchored" window and flags same-ID/different-content replays. It needs an integrity review before any migration.
- The telemetry signing key is a file, not hardware-backed, and there is no revocation list.

## Skills shown

Distributed systems (Kafka consumer groups, offsets, at-least-once processing with idempotent effects) · applied cryptography (Ed25519, Merkle trees, key custody) · release engineering and change control · policy as code (OPA/Rego) with mutation testing · PostgreSQL integrity (append-only triggers, least-privilege roles) · test-first debugging · honest reporting of what is not fixed.
