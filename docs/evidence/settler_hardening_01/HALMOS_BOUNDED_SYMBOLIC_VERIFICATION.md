# QuantumFlexUSDCSettler — Halmos Bounded Symbolic & F* Verification Report

| Parameter | Specification |
|---|---|
| Target Contract | `contracts/QuantumFlexUSDCSettler.sol` |
| Verification Tools | Halmos v0.3.3 (`uv tool install halmos`), F* 2026.09.27 + Z3 |
| Worktree / Branch | `/home/quant/mycelium/.worktrees/halmos-settler` (`exp/halmos-settler`) |
| Commits | `cbd5c40` (Halmos), `b49d8a8` (F* + Z3) |
| SMT Solvers | Yices 2 / Z3 |
| Host Safety Isolation | `systemd-run --user --scope -p MemoryHigh=1500M -p MemoryMax=2G` |
| Solver Bounds | `solver-threads = 1`, `solver-max-memory = 768`, `solver-timeout-assertion = 15000` |
| Execution Environment | `qfx-yoga` (AMD Ryzen AI 5 340, 14 GiB RAM + 8 GiB NVMe swap) |

---

## 1. Executive Summary

Formal verification of the `QuantumFlexUSDCSettler` core security properties was conducted using a two-tier approach:
1. **Halmos Bounded Symbolic Execution (`cbd5c40`):** Translates compiled Solidity bytecode assertions and state constraints into First-Order Logic SMT bitvector problems across reachable execution paths.
2. **F* + Z3 Inductive Machine Proof (`b49d8a8`):** Machine-checks the unbounded mathematical specification model matching OpenZeppelin's `Math.ceilDiv` rounding semantics (`0.321s`), distinct from compiled EVM bytecode.

---

## 2. Halmos Bounded Symbolic Verification Results (`cbd5c40`)

| Property | Symbol / Function | Paths | Result | Execution Time |
|---|---|---|---|---|
| **Property 2** | `check_strictModeLockAndNoUsdcEmergencyDrain` | 3 | **Bounded Symbolic PASS** | 0.05s |
| **Property 3** | `check_governanceGuardrailsAndZeroShotFailClosed` | 48 | **Bounded Symbolic PASS** | 1.65s |
| **Property 1a** | `check_refundEscrow_zeroOrOverDepositAlwaysReverts` | 3 | **Bounded Symbolic PASS** | 0.08s |
| **Property 1b** | `check_refundEscrow_proRataFairnessAndNoDilution` | — | **SMT Nonlinear Timeout** | Timed out (Yices 61.7s / Z3 67.0s; closed by F* + Z3) |

### Detailed Property Analysis

1. **Property 2 (Strict Mode Lock & Emergency Drain Protection):**
   - *Theorem:* Once `strictMode` is enabled, no caller (including contract owner) can toggle it off, and neither `emergencyDrain` nor arbitrary token rescue calls can withdraw deposited USDC escrow funds.
   - *Status:* **Bounded Symbolic PASS** across all 3 symbolic execution branches.

2. **Property 3 (Governance Guardrails & Fail-Closed Invariants):**
   - *Theorem:* Owner parameter adjustments cannot exceed hardcoded protocol floors: `feeBps <= 500` (5%), `minCorrelationBps >= 7000` (70%). Attestation verification strictly reverts when active attesters fall below quorum threshold.
   - *Status:* **Bounded Symbolic PASS** across all 48 reachable symbolic branch paths.

3. **Property 1a (Refund Boundary Conditions):**
   - *Theorem:* Any refund request where `req == 0` or `req > depositorBalance` reverts unconditionally without altering contract state or token balances.
   - *Status:* **Bounded Symbolic PASS** across all 3 paths.

4. **Property 1b (Pro-Rata Fairness & Non-Dilution Invariant):**
   - *Theorem:* In a pool with remaining available funds $A_0$ and total recorded deposits $T_0$, Alice's refund leaves Bob with $A_1 \cdot T_0 \ge A_0 \cdot T_1$ (Bob's relative pool share is never diluted).
   - *SMT Finding:* Evaluating 256-bit symbolic division in `Math.ceilDiv(req * totalRecordedDeposits, availableEscrow)` with unconstrained symbolic variables in both numerator and denominator produces a non-linear integer arithmetic problem that exceeds the solver bitvector timeout threshold (15s).
   - *Complementary Assurance:* Closed via F* + Z3 mathematical specification proof (`b49d8a8`) and empirically tested via Foundry property-based fuzz testing (`testFuzz_HRB_Refund_ConservesPoolRatio`, 50,000 runs passed, 0 failures).

---

## 3. Operational Guidelines for Future Verification

To prevent host resource contention and Out-Of-Memory (OOM) kernel panics on `qfx-yoga`:
1. Always run Halmos inside a user systemd cgroup scope:
   ```bash
   systemd-run --user --scope -p MemoryHigh=1500M -p MemoryMax=2G -- \
     env FOUNDRY_DYNAMIC_TEST_LINKING=false \
     halmos --contract QuantumFlexUSDCSettler_Halmos
   ```
2. Retain `solver-threads = 1` in `halmos.toml` to prevent spawning unmanaged solver subprocesses.

---

## 4. Machine-Checked Unbounded Specification Proof (F* + Z3, `b49d8a8`)

While Halmos bounded symbolic execution timed out on Property 1b due to 256-bit bitvector non-linear division complexity, the mathematical specification model matching OpenZeppelin's `Math.ceilDiv` has been **formally proved and machine-checked** using F* (2026.09.27) and the Z3 SMT solver in module [`formal/QuantumFlex_USDCSettler_Escrow.fst`](file:///home/quant/mycelium/formal/QuantumFlex_USDCSettler_Escrow.fst) (`0.321s`), distinct from compiled EVM bytecode.

### Key Theorems Discharged

1. **OpenZeppelin `ceilDiv` Property (`lemma_ceil_div_spec`):**
   $$\forall a \in \mathbb{N}, b \in \mathbb{N}^+: \quad \left\lceil \frac{a}{b} \right\rceil \cdot b \ge a$$
   *Status:* **DISCHARGED** (100% SMT verified).

2. **Nominal Deduction Bound (`lemma_nominal_deduction_le_deposit`):**
   $$\forall r \le \left\lfloor \frac{d \cdot A_0}{T_0} \right\rfloor: \quad \Delta = \left\lceil \frac{r \cdot T_0}{A_0} \right\rceil \le d$$
   Proves the contract's clamp `if (nominalDeduction > depositsOf[msg.sender]) nominalDeduction = depositsOf[msg.sender];` never activates under valid preconditions.
   *Status:* **DISCHARGED** (100% SMT verified).

3. **Unbounded Non-Dilution Invariant (`theorem_pro_rata_fairness_non_dilution`):**
   $$(A_0 - r) \cdot T_0 \ge A_0 \cdot (T_0 - \Delta) \iff A_1 \cdot T_0 \ge A_0 \cdot T_1$$
   *Status:* **DISCHARGED** (100% SMT verified in 0.321s).

4. **Necessity of Ceiling Division (`theorem_floor_division_dilutes`):**
   Proves by machine-checked counterexample ($T_0=10, A_0=9, d=5, r=4$) that using standard truncation/floor division strictly dilutes remaining depositors ($A_1 T_0 = 50 < 54 = A_0 T_1$), establishing the mathematical necessity of `Math.ceilDiv`.
   *Status:* **DISCHARGED** (100% SMT verified).

5. **Bounded EVM `uint256` & Overflow Safety (`theorem_bounded_evm_settler_invariants`):**
   - Proves OpenZeppelin's internal `unchecked { return SafeCast.toUint(a > 0) * ((a - 1) / b + 1); }` never overflows $2^{256} - 1$.
   - Solidity 0.8 checked multiplication fails-closed (reverts on overflow).
   - All state balances $A_1$, $T_1$, $d_1$ fit within `uint256` without underflow or overflow.
   *Status:* **DISCHARGED** (100% SMT verified).
