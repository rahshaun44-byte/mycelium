# QF-SETTLER-HARDENING-01 — Baseline

| Field | Value |
|---|---|
| Baseline commit | `99b97bb431de514bbdab4c2d168576fec0747472` (`feature/sentinel-hardware-ai-v0.4.0`) |
| Date | 2026-11-19 |
| Toolchain | Forge 1.8.5; Python 3.14 (`venv/`) |
| Contract under test | `contracts/QuantumFlexUSDCSettler.sol` (576 lines, unmodified vs HEAD at baseline) |

## Results at baseline (VERIFIED)
- `forge test --match-path "test/solidity/*Settler*" -vv` → **66 passed, 0 failed, 0 skipped** (4 suites). Log: `FORGE_BASELINE_99b97bb.txt` (cached build).
- Regression suite added before any contract edit → **7 failures** reproduced the defects:
  - HR-B (2): refund `nominalDeduction` truncated down; Bob's 950 USDC entitlement fell to 949.999998 after Alice's dust refunds.
  - HR-C (2): `removeAttester` lowered a 2-of-2 threshold to 1-of-1; single-signature settlement then succeeded.
  - HR-D (3): `revokeAttester` left stale keys in `registeredAttesterKeys` (miscount, duplicate on re-add, threshold bound on stale keys).

## Out of scope / untouched
Frozen QF-VER-01 package (`docs/verification_package/`), QF-SAN-01, Pixel StrongBox, g6pro-1, Ollama, OPA, crypto provider, Zero-WAN, and the 17 pre-existing uncommitted files on the Sentinel branch.
