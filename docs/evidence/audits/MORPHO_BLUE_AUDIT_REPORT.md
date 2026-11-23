# QF-AUDIT-007: Morpho Blue Singleton Lending Core Invariant Audit

**Target:** Morpho Blue (`morpho-org/morpho-blue`)  
**Pinned Source Commit:** `339a885801972740eb27f51da110a4675b839d42`  
**Audit Entity:** QuantumFlex Autonomous Security Research Unit  
**Date:** November 22, 2026  
**Governing Policy:** [QuantumFlex Security Research Policy (QF-SEC-POLICY-001)](file:///home/quant/mycelium/docs/legal/QUANTUMFLEX_RESEARCH_POLICY.md)  
**Program Terms Checked:** Morpho Immunefi / Cantina Bug Bounty (`https://immunefi.com/bug-bounty/morpho/`, `https://cantina.xyz`). Confirmed local-only testing rules and standard exclusions (third-party oracle failures, privileged role trust assumptions, previously disclosed issues, and theoretical findings without a working PoC).  
**Live-Contract Foundry Suite:** [`test/audit/QF007_MorphoBlueAudit.t.sol`](file:///home/quant/mycelium/audit_targets/morpho-blue/morpho-blue/test/audit/QF007_MorphoBlueAudit.t.sol)  
**Halmos Symbolic Suite:** [`test/audit/QF007_HalmosMorphoProof.t.sol`](file:///home/quant/mycelium/audit_targets/morpho-blue/morpho-blue/test/audit/QF007_HalmosMorphoProof.t.sol)

---

## 1. Executive Verdict: **No Exploitable Invariant Violation Found**

The live `Morpho.sol` singleton lending core, `SharesMathLib.sol`, `MathLib.sol`, and `UtilsLib.sol` were compiled from pinned commit `339a885` (`solc 0.8.19`) and tested locally with a Foundry suite that exercises the live contract (**4 tests, 1,500 fuzz runs**). A small Halmos suite was also run, but it does **not** exercise `Morpho.sol`; see §2a for what it actually checks.

- **Virtual Shares & Rounding Safety:** `supply -> withdraw` never yields rounding profit (`redeemed <= supplied`), and `borrow -> repay` always requires repayment $\ge$ borrowed principal.
- **Bad Debt Socialization:** Full collateral seizure (`collateral == 0`) strictly zeroes `borrowShares` and deducts `badDebtAssets` equally from `totalBorrowAssets` and `totalSupplyAssets`, preserving exact cash liquidity (`totalSupplyAssets - totalBorrowAssets`).
- **Callback & Flash Loan Reentrancy:** Morpho's lockless Checks-Effects-Callback-TransferFrom architecture (`onMorphoSupply`, `onMorphoSupplyCollateral`, `onMorphoFlashLoan`) atomically enforces token solvency; unpaid callbacks strictly revert the entire transaction.
- **Immunefi / Cantina Submission:** **NOT RECOMMENDED** (clean negative exploitability result).

---

## 2. Verified Security Properties

| Security Property | Contract / Lines | Verification Method | Result |
| :--- | :--- | :--- | :--- |
| **1. Supply/Borrow/Repay/Withdraw Solvency** | `Morpho.sol:169-298` | Foundry 500-run Fuzz (`test_SupplyWithdrawBorrowRepaySolvency_Fuzz`) | **PASS** — `totalBorrowAssets <= totalSupplyAssets` and `balanceOf(morpho) >= cash`. |
| **2. Virtual Shares Round-Trip No-Profit** | `SharesMathLib.sol:20-44` | Foundry 500-run Fuzz (`test_SharesMathRoundTripNoProfit_Fuzz`) | **PASS** — `redeemed <= supplied` across all fuzzed market states. |
| **3. Bad Debt Socialization Conservation** | `Morpho.sol:390-403` | Foundry 500-run fuzz against live `Morpho.sol` (`test_BadDebtSocializationConservation_Fuzz`) | **PASS** — Cash liquidity conserved; borrower debt & collateral zeroed. (The Halmos check of the same name does not test `Morpho.sol`; see §2a.) |
| **4. Interest Accrual Liquidity Conservation** | `Morpho.sol:483-509` | None that reaches the contract | **NOT VERIFIED** — The only check is a Halmos arithmetic identity on local variables, `(a+i)-(b+i) = a-b`; it never calls `_accrueInterest`. Morpho's own Certora specs (`certora/specs/AccrueInterest*.spec`) cover this property. |
| **5. Callback Flash Leverage & Reentrancy** | `Morpho.sol:192,317,422-432` | Foundry (`test_CallbackFlashLeverageAndReentrantSupplyWithdraw`) | **PASS** — Reentrant `supply->withdraw`, flash leverage, and nested `flashLoan` preserve balance; unpaid callbacks revert. |
| **6. `UtilsLib` Input & Underflow Guards** | `UtilsLib.sol` | Halmos (calls the real library) | **PASS** — `zeroFloorSub` bounded in `[0, x]`; `exactlyOneZero` is an XOR. These are three-line helpers; the result is real but low-value. |

## 2a. Scope and Limits of the Halmos Suite (corrected 2026-11-22)

An earlier version of this report described all four Halmos checks as verifying `Morpho.sol`. That was wrong. What each check actually does:

| Check | What it exercises | What it shows |
| :--- | :--- | :--- |
| `check_accrueInterestPreservesLiquidity` | Local `uint128` arithmetic only | That adding the same `interest` to two values leaves their difference unchanged. True for any numbers; says nothing about `Morpho.sol`. |
| `check_badDebtSocializationPreservesLiquidity` | Local arithmetic; calls `SharesMathLib.toAssetsUp` only to produce a value that is then subtracted from both sides | The same identity for subtraction. Does not call `Morpho.sol` or its liquidation path. |
| `check_zeroFloorSubBounds` | Real `UtilsLib.zeroFloorSub` | Output is in `[0, x]`. |
| `check_exactlyOneZeroGuard` | Real `UtilsLib.exactlyOneZero` | It is an XOR of the two zero-tests. |

The substantive evidence in this report is the Foundry suite against the live contract (§2, rows 1–3 and 5). Morpho Blue already ships Certora formal specifications for the core accounting properties (`certora/specs/`, e.g. `AccrueInterest.spec`, `AssetsAccounting.spec`, `ConsistentState.spec`); this work does not extend them.

---

## 3. Reproducible Verification Output

### A. Foundry Integration & Fuzz Execution (`forge test --match-contract QF007_MorphoBlueAudit --fuzz-runs 500 -vv`)
```
Ran 4 tests for test/audit/QF007_MorphoBlueAudit.t.sol:QF007_MorphoBlueAudit
[PASS] test_BadDebtSocializationConservation_Fuzz(uint64,uint16) (runs: 500, μ: 522255, ~: 522324)
[PASS] test_CallbackFlashLeverageAndReentrantSupplyWithdraw() (gas: 1768214)
[PASS] test_SharesMathRoundTripNoProfit_Fuzz(uint64,uint64) (runs: 500, μ: 294595, ~: 294542)
[PASS] test_SupplyWithdrawBorrowRepaySolvency_Fuzz(uint64,uint64,uint32) (runs: 500, μ: 584269, ~: 584242)
Suite result: ok. 4 passed; 0 failed; 0 skipped; finished in 63.68ms
```

### B. Halmos Symbolic Execution (`halmos --contract QF007_HalmosMorphoProof`) — see §2a: two of these four checks do not exercise `Morpho.sol`
```
Running 4 tests for test/audit/QF007_HalmosMorphoProof.t.sol:QF007_HalmosMorphoProof
[PASS] check_accrueInterestPreservesLiquidity(uint128,uint128,uint128) (paths: 11, time: 0.24s, bounds: [])
[PASS] check_badDebtSocializationPreservesLiquidity(uint64,uint64,uint64,uint64) (paths: 17, time: 0.15s, bounds: [])
[PASS] check_exactlyOneZeroGuard(uint256,uint256) (paths: 1, time: 0.00s, bounds: [])
[PASS] check_zeroFloorSubBounds(uint256,uint256) (paths: 5, time: 0.12s, bounds: [])
Symbolic test result: 4 passed; 0 failed; time: 0.52s
```
