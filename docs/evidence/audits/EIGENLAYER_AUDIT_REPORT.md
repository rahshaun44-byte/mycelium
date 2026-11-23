# QF-AUDIT-008: EigenLayer Core Restaking, Delegation & Slashing Accounting Audit

- **Audit ID:** `QF-AUDIT-008`
- **Target:** EigenLayer Core Contracts (`StrategyManager.sol`, `DelegationManager.sol`, `AllocationManager.sol`, `AllocationManagerView.sol`, `StrategyBase.sol`, `SlashingLib.sol`, `Snapshots.sol`, `Pausable.sol`)
- **Repository:** `https://github.com/Layr-Labs/eigenlayer-contracts`
- **Pinned Commit:** `29b57bf1010366d840b55213634efe72f66b6358` (`fix: correct queued slash share accounting (#1759)`)
- **Bounty Program:** Immunefi — `https://immunefi.com/bug-bounty/eigenlayer/` (Max Bounty: \$2,000,000; scope and standard exclusions verified prior to local testing)
- **Rules of Engagement:** `QF-SEC-POLICY-001` (Good-Faith Research / Local-Only Simulation; zero live mainnet/testnet RPC interaction or broadcasts)
- **Verdict:** **Clean negative exploitability result — Do NOT submit to Immunefi**

---

## 1. Executive Summary

We audited EigenLayer's live unmocked core restaking, delegation, allocation, and slashing stack (`StrategyManager`, `DelegationManager`, `AllocationManager`, `AllocationManagerView`, `StrategyBase`, `PermissionController`, `PauserRegistry`) deployed behind `TransparentUpgradeableProxy` in a local-only Foundry harness, complemented by Halmos symbolic verification over EigenLayer's `Snapshots` and `Pausable` primitives.

Across **1,024 live-contract Foundry fuzz runs** (4 tests × 256 runs) and **4 Halmos symbolic theorems** (39 paths, `0.33s`), **no exploitable invariant violation or solvency break was found**:

| Security Property | Verification Method | Result | Notes |
| --- | --- | --- | --- |
| `StrategyBase` deposit/withdraw round-trip & donation resistance | Foundry live-contract fuzz (256 runs) | **PASS** | Virtual offsets (`SHARES_OFFSET = 1e3`, `BALANCE_OFFSET = 1e3`) and `NewSharesZero()` guard prevent free-value extraction and inflation griefing. |
| Active + queued withdrawal slashing & redistribution solvency | Foundry live-contract fuzz (256 runs) | **PASS** | `out_staker1 + out_staker2 + out_redistributed <= deposited`; `clearBurnOrRedistributableShares` never over-slashes or reverts; residual strategy balance covers remaining shares. |
| Post-slash `DepositScalingFactor` (DSF) forgiveness | Foundry live-contract fuzz (256 runs) | **PASS** | New post-slash depositors never receive inflated shares (`<= deposited`) and suffer at most WAD truncation precision (`<= shares / 1e17 + 2` wei). |
| `AllocationManager` magnitude conservation & over-slash guard | Foundry live-contract fuzz (256 runs) | **PASS** | `encumberedMagnitude == sum(operatorSet magnitudes) <= maxMagnitude`; slashing OperatorSet 0 leaves OperatorSet 1 unaffected; `wadsToSlash > WAD` reverts. |
| `Snapshots.DefaultWadHistory` exactness & same-block overwrite | Halmos symbolic (14 paths, `0.05s`) | **PASS** | Proved exact checkpoint lookup across `[0, b1)`, `[b1, b2)`, `[b2, ∞)` and in-place same-block overwrite. |
| `Snapshots.DefaultZeroHistory` cumulative queue monotonicity | Halmos symbolic (16 paths, `0.07s`) | **PASS** | Proved `upperLookup(q1) <= upperLookup(q2)` for all `q1 <= q2` and zero default before first snapshot. |
| `Pausable` monotonic bitmap enforcement | Halmos symbolic (9 paths, `0.19s`) | **PASS** | Proved `pause()` never clears a paused bit and `unpause()` never sets an unpaused bit for any symbolic `uint8` bit index. |

---

## 2. Technical Observations (Non-Exploitable / By Design)

1. **DSF WAD-Precision Truncation on Post-Slash Delegation (`SlashingLib.sol:100`):**
   When a new staker delegates to an operator with historical slashing (`slashingFactor < WAD`), `dsf._scalingFactor = WAD.divWad(slashingFactor)` truncates to 18-decimal WAD precision. Multiplying back by `slashingFactor` in `calcWithdrawable` introduces a strictly non-inflationary downward rounding delta bounded by `shares / 1e17 + 2` wei (`< 1e-17` relative). This is known and documented in EigenLayer's own unit test tolerances (`APPROX_REL_DIFF = 1e8` in `DelegationUnit.t.sol`).
2. **Queued Slashable Share Accounting (`DelegationManager.sol:484-486`):**
   In commit `29b57bf`, `_removeSharesAndQueueWithdrawal` computes `slashableScaledShares = withdrawableShares.divWad(slashingFactor)` rather than raw `scaledShares`. Because integer floor division guarantees `slashableScaledShares <= scaledShares`, queued withdrawal slashing cannot over-count slashable shares or trigger `WithdrawalAmountExceedsTotalDeposits` during `clearBurnOrRedistributableShares`.
3. **SMT Solver Scope Note:**
   OpenZeppelin `Math.mulDiv` (used inside `SlashingLib.mulWad`, `divWad`, `mulWadRoundUp`, `calcSlashedAmount`) relies on 512-bit modular-inverse Newton-Raphson assembly that causes Z3 bitvector timeouts in Halmos. Accordingly, all `SlashingLib` arithmetic paths were fuzz-tested against the live deployed contracts in Foundry (1,024 runs), while Halmos formally verified the SMT-tractable real EigenLayer `Snapshots` and `Pausable` contracts.

---

## 3. Reproducible Verification Artifacts

- **Foundry Live-Contract Fuzz Suite:** `audit_targets/eigenlayer/foundry_audit/test/QF008_EigenLayerCoreAudit.t.sol`
- **Halmos Symbolic Verification Suite:** `audit_targets/eigenlayer/foundry_audit/test/QF008_HalmosEigenLayerProof.t.sol`
- **Machine-Readable Dossier:** `docs/evidence/audits/EIGENLAYER_AUDIT_DOSSIER.json`
