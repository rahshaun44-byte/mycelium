module QuantumFlex_USDCSettler_Escrow

(* =========================================================================
   QUANTUMFLEX VERIFIED SETTLER: PRO-RATA REFUND ESCROW FAIRNESS SPECIFICATION
   Target Contract: contracts/QuantumFlexUSDCSettler.sol (refundEscrow)
   Formal Toolchain: F* (2026.09.27) + Z3 SMT Theorem Prover
   
   Property SEC-01: Pro-Rata Refund Fairness & Non-Dilution Invariant
     For any active escrow pool with total recorded deposits T0 > 0 and available
     escrow A0 > 0, an escrow refund of amount r <= floor(d * A0 / T0) by a depositor
     with balance d <= T0 using nominal deduction Delta = ceilDiv(r * T0, A0)
     satisfies:
       1. Delta <= d (nominal deduction never exceeds depositor balance)
       2. A1 * T0 >= A0 * T1 (where A1 = A0 - r and T1 = T0 - Delta)
          i.e., remaining depositors' relative entitlement A1 / T1 is NEVER diluted:
          A1 / T1 >= A0 / T0.
       3. Conversely, standard floor division Delta_floor = (r * T0) / A0 strictly
          violates non-dilution on non-exact divisibility (admitting depositor drain).
       4. EVM uint256 bounded correctness:
          - OpenZeppelin's Math.ceilDiv unchecked block never overflows uint256
          - Solidity 0.8 checked arithmetic fails-closed (reverts on multiplication overflow)
          - No state underflow: A1 >= 0 and T1 >= 0 on all successful paths
   ========================================================================= *)

(* --- Definition of OpenZeppelin Math.ceilDiv --- *)
let ceil_div (a: nat) (b: pos) : nat =
  if a = 0 then 0
  else (a - 1) / b + 1

(* --- Lemma 1: Fundamental Ceiling Division Property --- *)
val lemma_ceil_div_spec : a:nat -> b:pos -> Lemma
  (ensures (
    let q = ceil_div a b in
    q * b >= a /\
    (a > 0 ==> (q - 1) * b < a)
  ))
let lemma_ceil_div_spec a b =
  if a = 0 then ()
  else
    let q = (a - 1) / b in
    assert ((a - 1) == q * b + (a - 1) % b);
    assert ((a - 1) % b >= 0);
    assert ((a - 1) % b < b);
    assert (ceil_div a b == q + 1);
    assert ((q + 1) * b == q * b + b);
    assert (q * b + b == (a - 1 - (a - 1) % b) + b);
    assert ((a - 1 - (a - 1) % b) + b == a + (b - 1 - (a - 1) % b));
    assert (b - 1 - (a - 1) % b >= 0)

(* --- Lemma 2: Ceiling Lower Bound --- *)
val lemma_ceil_div_lower_bound : a:nat -> b:pos -> Lemma
  (ensures (ceil_div a b * b >= a))
let lemma_ceil_div_lower_bound a b =
  lemma_ceil_div_spec a b

(* --- State Structure for Settlement Escrow --- *)
noeq
type escrow_pool_state = {
  total_deposits   : pos; (* T0: sum of all recorded deposits *)
  available_escrow : pos; (* A0: physical USDC balance in contract *)
}

noeq
type refund_request = {
  depositor_balance : pos; (* d: recorded deposit for msg.sender *)
  refund_amount     : pos; (* r: requested USDC payout *)
}

(* Preconditions enforced by QuantumFlexUSDCSettler.refundEscrow *)
let valid_refund_preconditions (st: escrow_pool_state) (req: refund_request) : bool =
  req.depositor_balance <= st.total_deposits &&
  req.refund_amount <= req.depositor_balance &&
  (
    let max_refund = (req.depositor_balance * st.available_escrow) / st.total_deposits in
    req.refund_amount <= max_refund
  )

(* Nominal deduction computed by OpenZeppelin Math.ceilDiv *)
let compute_nominal_deduction (st: escrow_pool_state) (req: refund_request) : nat =
  ceil_div (req.refund_amount * st.total_deposits) st.available_escrow

(* --- Lemma 3: Upper Bound on Nominal Deduction (Never Exceeds Depositor Balance) --- *)
val lemma_nominal_deduction_le_deposit : st:escrow_pool_state -> req:refund_request -> Lemma
  (requires (valid_refund_preconditions st req))
  (ensures (compute_nominal_deduction st req <= req.depositor_balance))
let lemma_nominal_deduction_le_deposit st req =
  let t0 = st.total_deposits in
  let a0 = st.available_escrow in
  let d = req.depositor_balance in
  let r = req.refund_amount in
  let max_refund = (d * a0) / t0 in
  assert (r <= max_refund);
  assert (r * t0 <= max_refund * t0);
  assert (max_refund * t0 <= d * a0);
  assert (r * t0 <= d * a0);
  let num = r * t0 in
  assert (num <= d * a0);
  if num = 0 then ()
  else begin
    assert (num - 1 < d * a0);
    assert ((num - 1) / a0 < d);
    assert (((num - 1) / a0) + 1 <= d);
    assert (ceil_div num a0 <= d)
  end

(* --- Theorem 1: Pro-Rata Fairness & Non-Dilution Invariant ---
    Under all valid preconditions, the remaining pool entitlement is monotonically
    conserved or strengthened:
      A1 * T0 >= A0 * T1
    meaning no remaining depositor's pro-rata share is diluted. *)
val theorem_pro_rata_fairness_non_dilution : st:escrow_pool_state -> req:refund_request -> Lemma
  (requires (valid_refund_preconditions st req))
  (ensures (
    let t0 = st.total_deposits in
    let a0 = st.available_escrow in
    let r  = req.refund_amount in
    let delta = compute_nominal_deduction st req in
    lemma_nominal_deduction_le_deposit st req;
    let a1 = a0 - r in
    let t1 = t0 - delta in
    a1 >= 0 /\ t1 >= 0 /\
    (a1 * t0 >= a0 * t1)
  ))
let theorem_pro_rata_fairness_non_dilution st req =
  let t0 = st.total_deposits in
  let a0 = st.available_escrow in
  let r  = req.refund_amount in
  lemma_nominal_deduction_le_deposit st req;
  let delta = compute_nominal_deduction st req in
  lemma_ceil_div_lower_bound (r * t0) a0;
  assert (delta * a0 >= r * t0);
  let a1 = a0 - r in
  let t1 = t0 - delta in
  assert (a1 * t0 == a0 * t0 - r * t0);
  assert (a0 * t1 == a0 * t0 - a0 * delta);
  assert (a0 * delta >= r * t0);
  assert (a0 * t0 - r * t0 >= a0 * t0 - a0 * delta);
  assert (a1 * t0 >= a0 * t1)

(* --- Theorem 2: Floor Division Dilution Counterexample ---
    Demonstrates that standard truncation (floor division) admits a mathematical
    counterexample where remaining depositors are diluted (A1 * T0 < A0 * T1).
    This establishes the necessity of Math.ceilDiv in QuantumFlexUSDCSettler.sol. *)
val theorem_floor_division_dilutes : unit -> Lemma
  (ensures (
    let t0 : pos = 10 in
    let a0 : pos = 9 in
    let d  : pos = 5 in
    let r  : pos = 4 in
    let st : escrow_pool_state = { total_deposits = t0; available_escrow = a0 } in
    let req : refund_request = { depositor_balance = d; refund_amount = r } in
    valid_refund_preconditions st req /\
    (
      (* Truncating nominal deduction (floor division) *)
      let delta_floor = (r * t0) / a0 in
      let a1 = a0 - r in
      let t1 = t0 - delta_floor in
      (* Strictly diluted: A1 * T0 < A0 * T1 (50 < 54) *)
      a1 * t0 < a0 * t1
    ) /\
    (
      (* OpenZeppelin ceilDiv protects the pool: A1 * T0 >= A0 * T1 (50 >= 45) *)
      let delta_ceil = compute_nominal_deduction st req in
      let a1 = a0 - r in
      let t1 = t0 - delta_ceil in
      a1 * t0 >= a0 * t1
    )
  ))
let theorem_floor_division_dilutes () = ()


(* =========================================================================
   PART II: EVM UINT256 BOUNDED ARITHMETIC & OVERFLOW VERIFICATION
   Validating Solidity 0.8.24 checked arithmetic & unchecked block safety
   ========================================================================= *)

let max_uint256 : pos = 115792089237316195423570985008687907853269984665640564039457584007913129639935

type uint256 = x:nat{x <= max_uint256}
type uint256_pos = x:pos{x <= max_uint256}

(* Theorem 3: OpenZeppelin Math.ceilDiv Internal Unchecked Safety
    Proves that for any valid uint256 inputs a and b, the internal expression:
      ((a - 1) / b + 1)
    never overflows max_uint256, proving OZ Math.sol line 133 cannot wrap around. *)
val theorem_ceil_div_no_uint256_overflow : a:uint256_pos -> b:uint256_pos -> Lemma
  (ensures (ceil_div a b <= max_uint256))
let theorem_ceil_div_no_uint256_overflow a b =
  assert (a - 1 < max_uint256);
  assert (b >= 1);
  assert ((a - 1) / b <= a - 1);
  assert ((a - 1) / b + 1 <= a);
  assert (a <= max_uint256)

(* Solidity 0.8 Checked Arithmetic Boundary:
   Multiplication amountUSDC * totalRecordedDeposits is checked; if it exceeds
   max_uint256, EVM execution immediately panics (Panic 0x11), failing closed.
   On all non-panicking execution paths:
     req.refund_amount * st.total_deposits <= max_uint256 *)
let checked_multiplication_succeeds (st: escrow_pool_state) (req: refund_request) : bool =
  req.refund_amount * st.total_deposits <= max_uint256

(* Theorem 4: Bounded End-to-End Invariant
   On all reachable EVM states where inputs fit in uint256 and multiplication
   does not panic, the contract:
     1. Never underflows depositsOf[msg.sender] (delta <= d)
     2. Never underflows totalRecordedDeposits (delta <= T0)
     3. Never underflows USDC contract balance (r <= A0)
     4. Guarantees non-dilution: A1 * T0 >= A0 * T1 *)
val theorem_bounded_evm_settler_invariants :
  t0:uint256_pos ->
  a0:uint256_pos ->
  d:uint256_pos ->
  r:uint256_pos ->
  Lemma
  (requires (
    let st : escrow_pool_state = { total_deposits = t0; available_escrow = a0 } in
    let req : refund_request = { depositor_balance = d; refund_amount = r } in
    valid_refund_preconditions st req /\
    checked_multiplication_succeeds st req
  ))
  (ensures (
    let st : escrow_pool_state = { total_deposits = t0; available_escrow = a0 } in
    let req : refund_request = { depositor_balance = d; refund_amount = r } in
    let delta = compute_nominal_deduction st req in
    lemma_nominal_deduction_le_deposit st req;
    theorem_pro_rata_fairness_non_dilution st req;
    (* 1. Nominal deduction fits in uint256 and does not exceed depositor balance *)
    delta <= d /\ delta <= max_uint256 /\
    (* 2. New depositor balance fits in uint256 *)
    d - delta >= 0 /\ d - delta <= max_uint256 /\
    (* 3. New total deposits fits in uint256 *)
    t0 - delta >= 0 /\ t0 - delta <= max_uint256 /\
    (* 4. New available escrow fits in uint256 *)
    a0 - r >= 0 /\ a0 - r <= max_uint256 /\
    (* 5. Pro-rata non-dilution invariant holds *)
    (a0 - r) * t0 >= a0 * (t0 - delta)
  ))
let theorem_bounded_evm_settler_invariants t0 a0 d r =
  let st : escrow_pool_state = { total_deposits = t0; available_escrow = a0 } in
  let req : refund_request = { depositor_balance = d; refund_amount = r } in
  lemma_nominal_deduction_le_deposit st req;
  theorem_pro_rata_fairness_non_dilution st req
