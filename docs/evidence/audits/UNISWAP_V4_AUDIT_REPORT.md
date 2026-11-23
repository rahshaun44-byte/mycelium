# QF-AUDIT-005: Uniswap V4 Core Flash Accounting & Hook Settlement Invariant Audit

**Target:** Uniswap V4 Core (`v4-core`)  
**Pinned Source Commit:** `e50237c43811bd9b526eff40f26772152a42daba` (Tag: `v4.0.0`)  
**Audit Entity:** QuantumFlex Autonomous Security Research Unit  
**Date:** November 22, 2026  
**Governing Policy:** [QuantumFlex Security Research Policy (QF-SEC-POLICY-001)](file:///home/quant/mycelium/docs/legal/QUANTUMFLEX_RESEARCH_POLICY.md)  
**Integration Test Suite:** [`test/audit/QF005_HookFlashAccountingAudit.t.sol`](file:///home/quant/mycelium/audit_targets/uniswap-v4/v4-core/test/audit/QF005_HookFlashAccountingAudit.t.sol)  
**Halmos Symbolic Suite:** [`test/audit/QF005_HalmosFlashAccountingProof.t.sol`](file:///home/quant/mycelium/audit_targets/uniswap-v4/v4-core/test/audit/QF005_HalmosFlashAccountingProof.t.sol)

---

## 1. Executive Summary & Verdict

This audit investigated whether interactions between **Uniswap V4 hooks**, **EIP-1153 transient storage**, **flash accounting (`CurrencyDelta` / `NonzeroDeltaCount`)**, **native ETH transfers**, and **ERC6909 claims** can violate settlement or solvency invariants in the live `PoolManager` implementation (`v4.0.0`, commit `e50237c`).

### Verdict: **NO EXPLOITABLE INVARIANT VIOLATION FOUND (Negative Exploitability Result)**
- **Solvency & Settlement Invariants:** Held across **7 integration/fuzz tests** (including 1,000 randomized fuzz runs against live `PoolManager`) and **5 Halmos symbolic theorems** (37 symbolic execution paths).
- **Immunefi Bounty Submission:** **NOT RECOMMENDED.** All probed attack surfaces in `PoolManager.sol`, `Hooks.sol`, `ProtocolFees.sol`, and `Currency.sol` enforce strict conservation and fail-closed settlement. One documented integrator caveat (`CURRENCY_SLOT` cross-unlock persistence on `sync()`) was empirically reproduced and confirmed to be explicitly mitigated in the protocol's integration contract comments (`PoolManager.sol:346`).

---

## 2. Security Surfaces Audited & Results

| Security Property / Surface | Code Reference | Verification Method | Result |
| :--- | :--- | :--- | :--- |
| **1. Hook Return Delta Zero-Sum Conservation** | `Hooks.sol:229,311`, `BalanceDelta.sol:34-46` | Foundry 1,000-run Fuzz + Halmos Theorem 1 (15 paths) | **PASS** — $\Delta_{\text{caller}} + \Delta_{\text{hook}} \equiv \Delta_{\text{pool}}$ strictly enforced. |
| **2. `beforeSwap` Exact-In / Exact-Out Sign Guard** | `Hooks.sol:272-278` | Halmos Theorem 2 (9 paths) | **PASS** — Hooks cannot flip exact-in to exact-out or vice versa. |
| **3. Unsettled Hook Delta Enforcement** | `PoolManager.sol:111,179,222` | Foundry Integration (`test_UnsettledHookDeltaRevertsUnlock`) | **PASS** — Reverts `unlock()` with `CurrencyNotSettled`. |
| **4. Reentrant Hook JIT Liquidity During Swap** | `PoolManager.sol:144-225`, `Hooks.sol:170-174` | Foundry Integration (`test_ReentrantHookModifyLiquidityDuringSwap`) | **PASS** — `noSelfCall` prevents infinite recursion; token conservation & `NonzeroDeltaCount == 0` hold. |
| **5. Native ETH Reentrant `take()` / `settle()`** | `PoolManager.sol:289-305`, `Currency.sol:45-53` | Foundry Integration (`test_NativeEthReentrantTakeAndSettle`) | **PASS** — Delta debited before ETH call; ETH solvency preserved. |
| **6. Cross-Unlock Transient `CURRENCY_SLOT` State** | `PoolManager.sol:277-286,346-360` | Foundry Integration (`test_TransientSyncDirtySlotCrossUnlockDoS`) | **INFO / KNOWN CAVEAT** — Unsettled `sync(ERC20)` persists across `unlock()`; naive native `settle{value}` reverts with `NonzeroNativeValue` unless `sync(ADDRESS_ZERO)` is called first. |
| **7. `clear()` Positive-Only Dust Forfeiture** | `PoolManager.sol:308-317` | Foundry Integration + Halmos Theorem 3 (4 paths) | **PASS** — Strictly cannot forgive negative deltas (debt). |
| **8. ERC6909 Claim ID Canonicalization** | `PoolManager.sol:320-334`, `Currency.sol:110-118` | Foundry Integration + Halmos Theorem 4 (1 path) | **PASS** — Upper 96 dirty bits stripped via `fromId().toId()`. |
| **9. `NonzeroDeltaCount` Bijection** | `PoolManager.sol:366-376`, `NonzeroDeltaCount.sol` | Halmos Theorem 5 (8 paths) | **PASS** — `NonzeroDeltaCount == 0 <==> all deltas == 0`. |

---

## 3. Notable Architectural Observation (Informational)

### `QF-UNI4-NOTE-001`: Cross-`unlock()` Transient `CURRENCY_SLOT` Persistence
- **Location:** [`PoolManager.sol#L277-L286`](file:///home/quant/mycelium/audit_targets/uniswap-v4/v4-core/src/PoolManager.sol#L277-L286) and [`PoolManager.sol#L346-L360`](file:///home/quant/mycelium/audit_targets/uniswap-v4/v4-core/src/PoolManager.sol#L346-L360).
- **Behavior:** `sync(Currency)` does not require `onlyWhenUnlocked`, and `unlock()` does not clear `CurrencyReserves.CURRENCY_SLOT` upon exit. Consequently, if any prior call within the same EVM transaction (e.g., an ERC-4337 bundler step, multicall, or hook callback) calls `sync(ERC20)` without a matching `settle()`, `CURRENCY_SLOT` remains set to that ERC20 address. A subsequent `unlock()` that attempts to settle native ETH by calling `settle{value: amount}()` without first calling `sync(CurrencyLibrary.ADDRESS_ZERO)` will revert with `NonzeroNativeValue()`.
- **Severity:** **Informational / Known Integrator Footgun.**
- **Mitigation Status:** Explicitly documented by Uniswap Labs at `PoolManager.sol:346` (`// if settling native, integrators should still call sync first to avoid DoS attack vectors`). Confirmed that calling `sync(CurrencyLibrary.ADDRESS_ZERO)` immediately before `settle{value: amount}()` fully prevents the revert.

---

## 4. Reproducible Verification Output

### A. Foundry Integration Suite (`forge test --match-contract QF005_HookFlashAccountingAudit -vv`)
```
Ran 7 tests for test/audit/QF005_HookFlashAccountingAudit.t.sol:QF005_HookFlashAccountingAudit
[PASS] test_ClearCannotForgiveNegativeDelta() (gas: 58176)
[PASS] test_ERC6909MintBurnIdAliasSafety() (gas: 84064)
[PASS] test_HookSwapDeltaConservation_Fuzz(int64,int64,int64,int64) (runs: 1000, μ: 409545, ~: 410898)
[PASS] test_NativeEthReentrantTakeAndSettle() (gas: 417231)
[PASS] test_ReentrantHookModifyLiquidityDuringSwap() (gas: 507819)
[PASS] test_TransientSyncDirtySlotCrossUnlockDoS() (gas: 87116)
[PASS] test_UnsettledHookDeltaRevertsUnlock() (gas: 243191)
Suite result: ok. 7 passed; 0 failed; 0 skipped; finished in 57.33ms
```

### B. Halmos Symbolic Verification (`halmos --contract QF005_HalmosFlashAccountingProof`)
```
Running 5 tests for test/audit/QF005_HalmosFlashAccountingProof.t.sol:QF005_HalmosFlashAccountingProof
[PASS] check_balanceDeltaHookZeroSumConservation(int128,int128,int128,int128) (paths: 15, time: 0.18s, bounds: [])
[PASS] check_beforeSwapDeltaSignPreservation(int128,int128) (paths: 9, time: 0.02s, bounds: [])
[PASS] check_clearCannotForgiveNegativeDelta(int128,uint256) (paths: 4, time: 0.01s, bounds: [])
[PASS] check_erc6909CanonicalIdNoAlias(uint256) (paths: 1, time: 0.00s, bounds: [])
[PASS] check_nonzeroDeltaCountBijection(int128,int128) (paths: 8, time: 0.02s, bounds: [])
Symbolic test result: 5 passed; 0 failed; time: 0.26s
```
