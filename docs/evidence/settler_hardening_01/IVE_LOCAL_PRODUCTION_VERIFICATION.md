# IVE full production verification: local record (qfx-yoga)

**Performed locally on qfx-yoga, NOT in CircleCI.** CircleCI runs only the RFC 6962 self-test
(commit `3d19d7a`), because 4 of the 23 artifacts are deliberately kept out of git. A green
`verify-production-ive` CI job is **not** this verification.

| Field | Value |
|---|---|
| Date | 2026-11-19T18:12:01-05:00 |
| Host | qfx-yoga (`quant-Yoga-7-2-in-1-14AKP10`) |
| Repo HEAD at run | `f8ead9b24a9c6526a1c8bf2a33fd64b282fc3f50` (`settler-hardening-01`) |
| Manifest | `artifacts/qf_production_01_manifest.json`, SHA-256 `7d297367bebc679b41b8a340b50611c7096c705c608a061595df8f48b6298ab7` (unchanged) |
| Sealed | `2026-11-15T20:46:20Z` at git commit `3f639012021d` |

## Results (VERIFIED)
| Check | Result |
|---|---|
| 23/23 artifact SHA-256 digests | **MATCH** (19 tracked in git, 4 private) |
| Recomputed RFC 6962 Merkle root | `f8a6f8adc192038239302d3531d9364ce7ea5ee36d82eb638c6ee193c50627d9`, **equals the sealed root** |
| Release public key fingerprint | `de10dfb0b9aca07d…5c25`, **matches the manifest's claim** |
| Ed25519 `production_signature` over the manifest | **VALID** |

The per-artifact table is in `IVE_LOCAL_SEAL_DETAIL.txt`. The verbatim tool output is in `IVE_LOCAL_VERIFY_ALL_PRODUCTION.txt`.

## Methods
1. `scripts/assurance/qf_independent_verification_engine.py --verify-all-production` (unmodified).
   **Limitation found:** this mode checks digests and the Merkle root only. Its final line, "MATCH WITH
   SIGNED PRODUCTION SEAL", overstates what it checks, because it does **not** verify the Ed25519 signature.
2. `IVE_LOCAL_seal_check.py` (read-only, included for reproducibility). It repeats check 1 per
   artifact and verifies the signature exactly as the IVE proof-bundle path does: the key is
   `src.admission_receipt.DEFAULT_PUBLIC_KEY_PATH`, the fingerprint must equal
   `public_key_fingerprint_sha256`, and the signature is over `canonical_json_bytes(manifest with
   production_signature="SEALING_IN_PROGRESS")`.

## Private artifacts (not in git, by design)
These were removed from git in `f913aa0` (2026-11-01, NLnet public-tree isolation):
- `modelfiles/Modelfile.athena`
- `models/Modelfile.athena` (byte-identical duplicate of the above)
- `mcp_layer/qf_bot/bot_server.py`
- `mcp_layer/qf_bot/device_auth.py`

This record lists only their paths and digests. No file contents and no network addresses are included.

## Not claimed
- No CircleCI verification of the full set.
- No independent third-party reproduction.
- The record does not show that the private artifacts are correct, only that they are unchanged since the seal.

Nothing in this run changed the manifest, the frozen verification package, QF-SAN-01, the four artifacts,
or the 17 uncommitted Sentinel files.
