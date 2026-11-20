# QF-PROD-RESEAL-02: Two-plane production manifest re-seal (PROPOSAL)

| Field | Value |
|---|---|
| Status | **PROPOSED, NOT STARTED.** No signing ceremony is authorized. |
| Date | 2026-11-19 |
| Supersedes (when executed) | `artifacts/qf_production_01_manifest.json` (sealed 2026-11-15, root `f8a6f8ad…`) |
| Related | QF-SETTLER-HARDENING-01 (PR #1); `docs/evidence/settler_hardening_01/IVE_LOCAL_PRODUCTION_VERIFICATION.md` |

## Truth Log Gate
- **Why:** The QF-PRODUCTION-01 manifest pins 23 artifacts, but 4 of them were deliberately removed from git in
  `f913aa0` (2026-11-01, NLnet public-tree isolation). A clean CI checkout can therefore never run
  `--verify-all-production`, so CI is on a temporary self-test-only mode (`3d19d7a`). Full verification
  currently exists only as a local run on qfx-yoga (PASS, 2026-11-19, including the Ed25519 signature).
- **What:** Re-seal the production manifest as two independently verifiable artifact sets, called planes,
  so that CI can fully verify everything that is meant to be public. The private set is verified on the
  operator host. No artifact content changes.
- **Variables:** whether the qf_bot files belong in the private plane; the signing key and backend
  (`docs/ARTIFACT_SIGNING_WORKFLOW.md`, Vault Transit A5); whether to keep both Modelfile pins; CI exposure
  of the private-plane digests.

## Scope
1. **Canonical Modelfile path: `modelfiles/Modelfile.athena`.** This path is used by
   `docs/OLLAMA_DESKTOP_OPERATOR_MANUAL.md` and `TRUTH_LOG.md`. `models/Modelfile.athena` is a byte-identical
   duplicate (SHA-256 `20a58b72…`). Under this proposal the duplicate is no longer pinned. **Neither file is
   edited, moved or deleted.**
2. **Preserve the frozen Modelfiles.** The Ollama configuration is frozen under QF-VER-01. This
   milestone changes only which paths the manifest pins, never the file contents.
3. **Two planes:**
   - **Plane P (public, CI-verifiable):** the 19 git-tracked artifacts (sentinel intelligence and policies,
     `mobile/qflex_cli.py`, `api_node/main.py`, scripts, admission receipt).
   - **Plane S (sovereign, operator-host only):** `modelfiles/Modelfile.athena`,
     `mcp_layer/qf_bot/bot_server.py` and `mcp_layer/qf_bot/device_auth.py`. These stay out of git, with no
     file contents and no Tailscale addresses in CI.
   - **Binding:** one signed top-level manifest containing both plane roots, plus a combined root over
     `[root_P, root_S]`, signed once with the release key.
4. **Independent verification of each plane:**
   - CI: verify Plane P digests, root_P, and the Ed25519 signature over the top-level manifest. root_S is
     treated as an opaque signed value; the private files are not needed.
   - qfx-yoga: verify Plane S digests, root_S, and the same signature.
5. **Authorized regeneration and signing:** follow `docs/ARTIFACT_SIGNING_WORKFLOW.md` (hash → manifest →
   Ed25519 over the on-disk bytes → pin → gate) and `docs/QF_R2_OPERATOR_RUNBOOK.md`. The operator runs the
   ceremony. This needs an update to `scripts/qf_production_01_ceremony.py` (its artifact list includes both
   Modelfile paths) or a new ceremony script.
6. **CI restoration rule:** re-enable a full-verification CI job only when it can verify the **complete
   authorized Plane P set plus the signature** in a clean checkout. Until then the self-test-only notice stays.

## Prerequisite fixes (separate, reviewable commits before the ceremony)
- **IVE overclaim:** `--verify-all-production` prints "MATCH WITH SIGNED PRODUCTION SEAL" but does
  not verify the Ed25519 signature. It should verify the signature, or the message should be corrected.
  This was found during the 2026-11-19 local run.
- **Plane-aware IVE:** add `--verify-plane public|sovereign`.
- **Isolation guard:** `/mcp_layer/` was ignored in `f913aa0` but is no longer ignored, so a careless
  `git add -A` could re-track `mcp_layer/qf_bot/`. Restore an explicit ignore rule for the private paths
  and add a CI check that fails if any Plane S path is tracked.

## Acceptance criteria
- [ ] Operator decision on the Plane S membership (qf_bot files).
- [ ] Prerequisite fixes merged with tests.
- [ ] New manifest signed in an authorized ceremony; the old manifest is kept, not overwritten.
- [ ] CircleCI verifies Plane P and the signature (green), with no private file contents or addresses in CI.
- [ ] Local qfx-yoga verification of Plane S and the signature (PASS) recorded as evidence.
- [ ] Self-test-only CI notice removed only after both of the above.

## Explicitly out of scope / not authorized
No signing ceremony; no change to the sealed QF-PRODUCTION-01 manifest, the frozen QF-VER-01
package, QF-SAN-01, the Modelfiles, the qf_bot files, or the 17 uncommitted Sentinel files; no
re-tracking of private artifacts in git.
