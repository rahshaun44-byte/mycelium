# QF-SETTLER-HARDENING-01 — Implementation

| Field | Value |
|---|---|
| Implementation commit | `eba445d9b805ba58a37d93e0166d4c0b9b3a909e` |
| Branch | `settler-hardening-01` (from `99b97bb`; **not merged** into the Sentinel branch) |
| Files changed | `contracts/QuantumFlexUSDCSettler.sol` (+52/−23), `test/solidity/QuantumFlexUSDCSettler_HardeningRegression.t.sol` (new, 15 tests) |

## Changes (operator-approved 2026-11-19)
1. **Refund rounding (P0):** `nominalDeduction = Math.ceilDiv(amount * T, A)`. Since `amount <= floor(d*A/T)`, the ceiling is `<= d`; the clamp is defensive only. Fuzzed by `testFuzz_HRB_Refund_ConservesPoolRatio`.
2. **No silent threshold downgrade (P0):** `removeAttester` reverts `RemovalBreaksThreshold(threshold, remaining)` when `0 < remaining < threshold`. The owner must call `setAttestationThreshold` first.
3. **Stale attester keys (P1):** revoke/remove use O(1) swap-and-pop via private `attesterKeyIndex`; counts, re-registration and threshold bounds reflect active keys only.
4. **Settlement policy (P1):** unchanged (`corr >= min OR witness < 0`). The negative-witness path is documented in the contract as an explicit policy exception (no correlation check, including `correlationBps == 0`) and pinned by `test_HRA_*`.

## Retained security decisions (operator-confirmed)
- **Emergency revoke** never reverts and never lowers the threshold. If active keys < threshold, settlement stays blocked (fail-closed) until the owner lowers the threshold or adds a key.
- **Removing the final attester** is permitted: zero keys means no valid signature can exist (fail-closed).
- **Deployment:** a new storage mapping requires a fresh constructor deploy (no proxy in use).

## Verification at implementation commit (VERIFIED)
| Run | Result | Log |
|---|---|---|
| Settler Forge suites, `--force` fresh build | 81/81 pass | `FORGE_TEST_RESULTS.txt` |
| Entire Forge project | 83/83 pass | `FORGE_FULL_PROJECT_RESULTS.txt` |
| Python settlement tests (8 files) | 58/58 pass | `PYTHON_TEST_RESULTS.txt` |
| QF-SAN-01 sweep (9 files, read-only check) | 54/54 pass | `QFSAN01_REGRESSION_CHECK.txt` |
| Full pytest suite | 1216 pass, 1 fail, 2 skip | `PYTHON_FULL_SUITE_RESULTS.txt` |

**The one full-suite failure is unrelated to this change:** `tests/test_milestone4_trust_roots.py::test_09_live_cross_device_agreement` is a live test against the running witness. The witness's latest Pixel checkpoint (seq 5750, signed 2026-11-13T21:09-05:00) predates the Pixel StrongBox re-enrollment (2026-11-17T10:39Z, pinned leaf SPKI `6b0ce64ae90c9180…`), so it verifies against the new key as `INVALID_STRONGBOX_SIGNATURE`. Clearing it needs a fresh Pixel checkpoint (frozen subsystem, operator action), not a code change.

## Not claimed
No external audit, no on-chain deployment, and no independent reproduction. `scripts/amara_memory.py` still says "29/29" (stale; intentionally excluded from this commit).
