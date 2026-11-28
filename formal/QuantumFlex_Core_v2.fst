module QuantumFlex_Core_v2

open FStar.UInt32
open FStar.UInt16
open FStar.List.Tot.Base

(* =========================================================================
   QUANTUMFLEX VERIFIED CORE v2: STRENGTHENED MATHEMATICAL INVARIANTS (M2–M4)
   Standard References: NIST FIPS 203/204/205, OMB M-26-15, RFC 7748

   M2 Formal Hardening Over v1 (formal/QuantumFlex_Core.fst):
     1. Universal Toxic Collapse: VerdictToxic transitions EVERY state
        (including StateUninitialized) to StateCollapsed. Theorem 5 no longer
        carries the `requires (current =!= StateUninitialized)` exception.
     2. Unconditional Retry Boundedness: retries_out is clamped to
        [0 .. default_max_quarantine_retries] across all branches.
        Theorem 5g (`theorem_retry_bounded`) holds unconditionally for all
        UInt16.t inputs with zero `requires` preconditions.
     3. Rego Policy Alignment: Aligns `default_max_quarantine_retries = 3us`
        with `pqc-immune-daemon/membrane_health.rego` (`recovery_map.max_retries = 3`).
     4. Stateful Wire Stream Monotonicity & Reassembly Integrity:
        Adds `eval_wire_stream_step` enforcing strict sequence-ID monotonicity
        (anti-replay / anti-rollback) and multi-chunk reassembly continuity.

   M3 Explicit Authorization Verification Semantics:
     5. Explicit Credential Construction (`eval_auth_attestation`):
        Derives `auth_credential` from verified signature results, distinct
        non-zero signer IDs (`signer1_id <> signer2_id`), epoch freshness
        (`current_epoch <> 0ul /\ attestation_epoch == current_epoch`), and
        policy `require_two_man`.
     6. End-to-End Attested FSM Transition (`step_fsm_attested`):
        Composes `eval_auth_attestation` with `step_fsm` so C11 callers cannot
        bypass signature/epoch/distinct-signer checks via raw enum labels.

   M4 Inductive Multi-Step State-Transition Trace Proofs:
     7. Arbitrary-Length Trace Semantics (`run_trace`):
        Inductive proofs over arbitrary event sequences (`list trace_event`)
        establishing that:
        - `StateCollapsed` is permanently terminal over all trace lengths.
        - Retry counters remain bounded (`<= 3`) across all trace lengths.
        - No multi-step trace from `StateQuarantine` can reach `StateActive`
          or grant operational permission without first entering `StateRecovery`
          and presenting a valid, epoch-fresh operator attestation.
        - Any trace without valid operator attestation starting in
          `{StateQuarantine, StateRecovery, StateCollapsed}` never reaches
          `StateActive` and never grants operational permission.
   ========================================================================= *)

noextract
type krml_attribute =
  | CIntEnum : string -> krml_attribute
  | CExport  : string -> krml_attribute

(* --- Stratum 1: Finite State Machine Invariant Types --- *)

[@ (CIntEnum "qf_v2_engine_state_t") ]
type engine_state =
  | StateUninitialized : engine_state
  | StateActive        : engine_state
  | StateQuarantine    : engine_state
  | StateRecovery      : engine_state
  | StateCollapsed     : engine_state

[@ (CIntEnum "qf_v2_policy_verdict_t") ]
type policy_verdict =
  | VerdictCompliant             : policy_verdict
  | VerdictDegraded              : policy_verdict
  | VerdictToxic                 : policy_verdict
  | VerdictSupervisorUnreachable : policy_verdict

[@ (CIntEnum "qf_v2_auth_cred_t") ]
type auth_credential =
  | CredNone                : auth_credential
  | CredOperatorAttestation : auth_credential
  | CredTwoManAttestation   : auth_credential

type transition_result = {
  next_state  : engine_state;
  retries_out : FStar.UInt16.t;
  permitted   : bool;
}

(* Aligned with pqc-immune-daemon/membrane_health.rego recovery_map.max_retries = 3 *)
let default_max_quarantine_retries : FStar.UInt16.t = 3us

(* Deterministic FSM Transition Function (M2 Hardened) *)
[@ (CExport "qf_core_v2_step_fsm") ]
val step_fsm :
  current:engine_state ->
  verdict:policy_verdict ->
  cred:auth_credential ->
  retries:FStar.UInt16.t ->
  transition_result

let step_fsm current verdict cred retries =
  match current with
  (* ABSORBING TERMINAL SINK: Collapsed stays Collapsed; retries clamped to bound *)
  | StateCollapsed ->
      let clamped =
        if retries > default_max_quarantine_retries then default_max_quarantine_retries
        else retries
      in
      { next_state = StateCollapsed; retries_out = clamped; permitted = false }

  (* UNINITIALIZED: Enters Active on compliance, Collapses immediately on Toxic,
     Quarantines on Degraded/SupervisorUnreachable *)
  | StateUninitialized ->
      (match verdict with
       | VerdictCompliant ->
           { next_state = StateActive; retries_out = 0us; permitted = true }
       | VerdictToxic ->
           { next_state = StateCollapsed; retries_out = 0us; permitted = false }
       | VerdictDegraded | VerdictSupervisorUnreachable ->
           { next_state = StateQuarantine; retries_out = 0us; permitted = false })

  (* ACTIVE: Normal operation. Any violation triggers immediate Quarantine or Collapse *)
  | StateActive ->
      (match verdict with
       | VerdictCompliant ->
           { next_state = StateActive; retries_out = 0us; permitted = true }
       | VerdictDegraded | VerdictSupervisorUnreachable ->
           { next_state = StateQuarantine; retries_out = 0us; permitted = false }
       | VerdictToxic ->
           { next_state = StateCollapsed; retries_out = 0us; permitted = false })

  (* QUARANTINE: Errors increment retry budget up to bound. Recovery mandates StateRecovery *)
  | StateQuarantine ->
      (match verdict with
       | VerdictCompliant ->
           { next_state = StateRecovery; retries_out = 0us; permitted = false }
       | VerdictToxic ->
           { next_state = StateCollapsed; retries_out = default_max_quarantine_retries; permitted = false }
       | VerdictDegraded | VerdictSupervisorUnreachable ->
           if retries >= default_max_quarantine_retries then
             { next_state = StateCollapsed; retries_out = default_max_quarantine_retries; permitted = false }
           else
             { next_state = StateQuarantine; retries_out = FStar.UInt16.add retries 1us; permitted = false })

  (* RECOVERY: Post-quarantine clearance. Active requires operator cryptographic attestation *)
  | StateRecovery ->
      (match verdict, cred with
       | VerdictCompliant, CredOperatorAttestation ->
           { next_state = StateActive; retries_out = 0us; permitted = true }
       | VerdictCompliant, CredTwoManAttestation ->
           { next_state = StateActive; retries_out = 0us; permitted = true }
       | VerdictToxic, _ ->
           { next_state = StateCollapsed; retries_out = 0us; permitted = false }
       | _, _ ->
           { next_state = StateRecovery; retries_out = 0us; permitted = false })


(* --- Stratum 1B (M3): Explicit Authorization Verification Semantics --- *)

type auth_attestation_input = {
  require_two_man   : bool;
  current_epoch     : FStar.UInt32.t;
  attestation_epoch : FStar.UInt32.t;
  sig1_valid        : bool;
  signer1_id        : FStar.UInt16.t;
  sig2_valid        : bool;
  signer2_id        : FStar.UInt16.t;
}

[@ (CExport "qf_core_v2_eval_auth_attestation") ]
val eval_auth_attestation : inp:auth_attestation_input -> auth_credential
let eval_auth_attestation inp =
  if inp.current_epoch = 0ul || inp.attestation_epoch <> inp.current_epoch then
    CredNone
  else if not inp.sig1_valid || inp.signer1_id = 0us then
    CredNone
  else if inp.sig2_valid && inp.signer2_id <> 0us && inp.signer1_id <> inp.signer2_id then
    CredTwoManAttestation
  else if not inp.require_two_man then
    CredOperatorAttestation
  else
    CredNone

(* End-to-End Attested FSM Transition: eliminates raw enum injection *)
[@ (CExport "qf_core_v2_step_fsm_attested") ]
val step_fsm_attested :
  current:engine_state ->
  verdict:policy_verdict ->
  auth_inp:auth_attestation_input ->
  retries:FStar.UInt16.t ->
  transition_result

let step_fsm_attested current verdict auth_inp retries =
  let cred = eval_auth_attestation auth_inp in
  step_fsm current verdict cred retries


(* --- Mathematical Invariant Proofs (Discharged via Z3 SMT) --- *)

(* Theorem 1: Terminal Collapse is an Absorbing Sink *)
val theorem_collapse_is_absorbing :
  verdict:policy_verdict -> cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (let r = step_fsm StateCollapsed verdict cred retries in
         r.next_state == StateCollapsed /\ r.permitted == false)
let theorem_collapse_is_absorbing verdict cred retries = ()

(* Theorem 2: Quarantine Errors Can Never Jump Directly to Active *)
val theorem_quarantine_error_never_active :
  verdict:policy_verdict -> cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (requires (verdict =!= VerdictCompliant))
        (ensures (let r = step_fsm StateQuarantine verdict cred retries in
                  r.next_state =!= StateActive /\ r.permitted == false))
let theorem_quarantine_error_never_active verdict cred retries = ()

(* Theorem 3: Quarantine Recovery Must Route via StateRecovery, Never Directly to Active *)
val theorem_quarantine_recovery_routes_to_recovery :
  cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (let r = step_fsm StateQuarantine VerdictCompliant cred retries in
         r.next_state == StateRecovery /\ r.permitted == false)
let theorem_quarantine_recovery_routes_to_recovery cred retries = ()

(* Theorem 4: Recovery to Active Strictly Requires Authorized Operator Credentials *)
val theorem_recovery_to_active_requires_authorization :
  verdict:policy_verdict -> cred:auth_credential ->
  Lemma (requires (cred == CredNone))
        (ensures (let r = step_fsm StateRecovery verdict cred 0us in
                  r.next_state =!= StateActive /\ r.permitted == false))
let theorem_recovery_to_active_requires_authorization verdict cred = ()

(* Theorem 5 (M2 Hardened — UNCONDITIONAL):
   Toxic Verdict from EVERY State (including StateUninitialized) Triggers Terminal Collapse *)
val theorem_toxic_verdict_always_collapses :
  current:engine_state -> cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (ensures (let r = step_fsm current VerdictToxic cred retries in
                  r.next_state == StateCollapsed /\ r.permitted == false))
let theorem_toxic_verdict_always_collapses current cred retries = ()

(* Theorem 5a: State Quarantine Never Grants Operational Permission *)
val theorem_quarantine_never_permitted :
  verdict:policy_verdict -> cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (let r = step_fsm StateQuarantine verdict cred retries in
         r.permitted == false)
let theorem_quarantine_never_permitted verdict cred retries = ()

(* Theorem 5b: State Recovery Without Operator Credentials Never Grants Operational Permission *)
val theorem_recovery_never_permitted_without_auth :
  verdict:policy_verdict -> cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (requires (cred == CredNone))
        (ensures (let r = step_fsm StateRecovery verdict cred retries in
                  r.permitted == false))
let theorem_recovery_never_permitted_without_auth verdict cred retries = ()

(* Theorem 5c: State Collapsed Never Grants Operational Permission *)
val theorem_collapsed_never_permitted :
  verdict:policy_verdict -> cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (let r = step_fsm StateCollapsed verdict cred retries in
         r.permitted == false)
let theorem_collapsed_never_permitted verdict cred retries = ()

(* Theorem 5d: Operational Permission Implies Compliance and Authorization *)
val theorem_active_requires_compliance_and_authorization :
  current:engine_state -> verdict:policy_verdict -> cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (let r = step_fsm current verdict cred retries in
         r.permitted == true ==>
           (verdict == VerdictCompliant /\
            (current == StateActive \/ current == StateUninitialized \/
             (current == StateRecovery /\ (cred == CredOperatorAttestation \/ cred == CredTwoManAttestation)))))
let theorem_active_requires_compliance_and_authorization current verdict cred retries = ()

(* Theorem 5e: Active State Escalation Requires Compliance and Authorization *)
val theorem_active_state_requires_compliance :
  current:engine_state -> verdict:policy_verdict -> cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (let r = step_fsm current verdict cred retries in
         r.next_state == StateActive ==>
           (verdict == VerdictCompliant /\
            (current == StateActive \/ current == StateUninitialized \/
             (current == StateRecovery /\ (cred == CredOperatorAttestation \/ cred == CredTwoManAttestation)))))
let theorem_active_state_requires_compliance current verdict cred retries = ()

(* Theorem 5f: Quarantine Retry Counter Is Monotonic and Collapses at Threshold Without Overflow *)
val theorem_retry_monotonic :
  verdict:policy_verdict -> cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (requires (verdict == VerdictDegraded \/ verdict == VerdictSupervisorUnreachable))
        (ensures (let r = step_fsm StateQuarantine verdict cred retries in
                  if retries < default_max_quarantine_retries then
                    FStar.UInt16.v r.retries_out == FStar.UInt16.v retries + 1 /\
                    r.next_state == StateQuarantine /\ r.permitted == false
                  else
                    r.next_state == StateCollapsed /\
                    r.retries_out == default_max_quarantine_retries /\
                    r.permitted == false))
let theorem_retry_monotonic verdict cred retries = ()

(* Theorem 5g (M2 Hardened — UNCONDITIONAL):
   Output Retry Counter Is Strictly Bounded for ALL States, Verdicts, and Arbitrary Input Retries *)
val theorem_retry_bounded :
  current:engine_state -> verdict:policy_verdict -> cred:auth_credential -> retries:FStar.UInt16.t ->
  Lemma (ensures (let r = step_fsm current verdict cred retries in
                  FStar.UInt16.v r.retries_out <= FStar.UInt16.v default_max_quarantine_retries))
let theorem_retry_bounded current verdict cred retries = ()

(* --- M3 Authorization Verification Theorems (Theorems 13–18) --- *)

(* Theorem 13 (M3): Two-Man Attestation Strictly Requires Dual Valid Signatures,
   Distinct Non-Zero Signer IDs, and Fresh Non-Zero Epoch *)
val theorem_two_man_requires_dual_valid_distinct_fresh :
  inp:auth_attestation_input ->
  Lemma (ensures (eval_auth_attestation inp == CredTwoManAttestation ==>
                    (inp.sig1_valid == true /\
                     inp.sig2_valid == true /\
                     inp.signer1_id <> 0us /\
                     inp.signer2_id <> 0us /\
                     inp.signer1_id <> inp.signer2_id /\
                     inp.current_epoch <> 0ul /\
                     inp.attestation_epoch == inp.current_epoch)))
let theorem_two_man_requires_dual_valid_distinct_fresh inp = ()

(* Theorem 14 (M3): Same-Signer Collision Can Never Produce Two-Man Attestation,
   and Fails Closed Under Two-Man Policy *)
val theorem_same_signer_never_two_man :
  inp:auth_attestation_input ->
  Lemma (requires (inp.signer1_id == inp.signer2_id))
        (ensures (eval_auth_attestation inp =!= CredTwoManAttestation /\
                  (inp.require_two_man == true ==> eval_auth_attestation inp == CredNone)))
let theorem_same_signer_never_two_man inp = ()

(* Theorem 15 (M3): Stale, Future, or Zero Epoch Always Fails Closed and Cannot Exit Recovery *)
val theorem_stale_or_zero_epoch_fails_closed :
  verdict:policy_verdict -> inp:auth_attestation_input -> retries:FStar.UInt16.t ->
  Lemma (requires (inp.current_epoch == 0ul \/ inp.attestation_epoch <> inp.current_epoch))
        (ensures (eval_auth_attestation inp == CredNone /\
                  (let r = step_fsm_attested StateRecovery verdict inp retries in
                   r.next_state =!= StateActive /\ r.permitted == false)))
let theorem_stale_or_zero_epoch_fails_closed verdict inp retries = ()

(* Theorem 16 (M3): Missing or Invalid Primary Signature or Zero Signer1 ID Always Fails Closed *)
val theorem_invalid_primary_sig_fails_closed :
  verdict:policy_verdict -> inp:auth_attestation_input -> retries:FStar.UInt16.t ->
  Lemma (requires (inp.sig1_valid == false \/ inp.signer1_id == 0us))
        (ensures (eval_auth_attestation inp == CredNone /\
                  (let r = step_fsm_attested StateRecovery verdict inp retries in
                   r.next_state =!= StateActive /\ r.permitted == false)))
let theorem_invalid_primary_sig_fails_closed verdict inp retries = ()

(* Theorem 17 (M3): Under Two-Man Policy, Single-Signer or Invalid Secondary Signer Cannot Authorize Recovery *)
val theorem_two_man_policy_rejects_single_signer_recovery :
  verdict:policy_verdict -> inp:auth_attestation_input -> retries:FStar.UInt16.t ->
  Lemma (requires (inp.require_two_man == true /\
                   (inp.sig2_valid == false \/ inp.signer2_id == 0us \/ inp.signer1_id == inp.signer2_id)))
        (ensures (eval_auth_attestation inp == CredNone /\
                  (let r = step_fsm_attested StateRecovery verdict inp retries in
                   r.next_state =!= StateActive /\ r.permitted == false)))
let theorem_two_man_policy_rejects_single_signer_recovery verdict inp retries = ()

(* Theorem 18 (M3): End-to-End Attested Recovery Soundness *)
val theorem_attested_recovery_to_active_soundness :
  verdict:policy_verdict -> inp:auth_attestation_input -> retries:FStar.UInt16.t ->
  Lemma (ensures (let r = step_fsm_attested StateRecovery verdict inp retries in
                  (r.next_state == StateActive \/ r.permitted == true) ==>
                    (verdict == VerdictCompliant /\
                     inp.current_epoch <> 0ul /\
                     inp.attestation_epoch == inp.current_epoch /\
                     inp.sig1_valid == true /\
                     inp.signer1_id <> 0us /\
                     (inp.require_two_man == true ==>
                        (inp.sig2_valid == true /\
                         inp.signer2_id <> 0us /\
                         inp.signer1_id <> inp.signer2_id)))))
let theorem_attested_recovery_to_active_soundness verdict inp retries = ()


(* --- Stratum 1C (M4): Multi-Step Inductive State-Transition Trace Proofs --- *)

noextract
type trace_event = {
  ev_verdict : policy_verdict;
  ev_auth    : auth_attestation_input;
}

noextract
type trace_accum = {
  tr_state          : engine_state;
  tr_retries        : FStar.UInt16.t;
  tr_any_permitted  : bool;
  tr_visited_recov  : bool;
  tr_had_valid_auth : bool;
}

noextract
let step_trace_once (acc: trace_accum) (ev: trace_event) : trace_accum =
  let cred = eval_auth_attestation ev.ev_auth in
  let r = step_fsm acc.tr_state ev.ev_verdict cred acc.tr_retries in
  let entered_recov = acc.tr_visited_recov || (acc.tr_state = StateRecovery) || (r.next_state = StateRecovery) in
  let authorized_exit =
    acc.tr_had_valid_auth ||
    (acc.tr_state = StateRecovery && r.next_state = StateActive &&
     (cred = CredOperatorAttestation || cred = CredTwoManAttestation))
  in
  {
    tr_state          = r.next_state;
    tr_retries        = r.retries_out;
    tr_any_permitted  = acc.tr_any_permitted || r.permitted;
    tr_visited_recov  = entered_recov;
    tr_had_valid_auth = authorized_exit;
  }

noextract
let rec run_trace (acc: trace_accum) (events: list trace_event)
  : Tot trace_accum (decreases events)
  = match events with
    | [] -> acc
    | ev :: rest -> run_trace (step_trace_once acc ev) rest

noextract
let rec all_unauthenticated (events: list trace_event)
  : Tot bool (decreases events)
  = match events with
    | [] -> true
    | ev :: rest -> (eval_auth_attestation ev.ev_auth = CredNone) && all_unauthenticated rest

(* Theorem 19 (M4 Inductive): StateCollapsed Is Permanently Terminal Across Arbitrary-Length Traces *)
noextract
let rec theorem_trace_collapsed_permanently_terminal
  (acc: trace_accum) (events: list trace_event)
  : Lemma
      (requires (acc.tr_state == StateCollapsed /\ acc.tr_any_permitted == false))
      (ensures (let out = run_trace acc events in
                out.tr_state == StateCollapsed /\ out.tr_any_permitted == false))
      (decreases events)
  = match events with
    | [] -> ()
    | ev :: rest ->
        theorem_trace_collapsed_permanently_terminal (step_trace_once acc ev) rest

(* Theorem 20 (M4 Inductive): Retry Counter Remains Strictly Bounded Across Arbitrary-Length Traces *)
noextract
let rec theorem_trace_retry_always_bounded
  (acc: trace_accum) (events: list trace_event)
  : Lemma
      (requires (FStar.UInt16.v acc.tr_retries <= FStar.UInt16.v default_max_quarantine_retries))
      (ensures (let out = run_trace acc events in
                FStar.UInt16.v out.tr_retries <= FStar.UInt16.v default_max_quarantine_retries))
      (decreases events)
  = match events with
    | [] -> ()
    | ev :: rest ->
        theorem_trace_retry_always_bounded (step_trace_once acc ev) rest

(* Theorem 21 (M4 Inductive): No Multi-Step Trace from Quarantine/Recovery/Collapsed Can Reach
   StateActive or Grant Permission Without Visiting StateRecovery AND Presenting Valid Auth *)
noextract
let rec theorem_trace_quarantine_to_active_requires_recovery_and_auth
  (acc: trace_accum) (events: list trace_event)
  : Lemma
      (requires (
        (acc.tr_state == StateQuarantine \/ acc.tr_state == StateRecovery \/ acc.tr_state == StateCollapsed) /\
        (acc.tr_any_permitted == true ==> (acc.tr_visited_recov == true /\ acc.tr_had_valid_auth == true))
      ))
      (ensures (
        let out = run_trace acc events in
        (out.tr_state == StateActive ==> (out.tr_visited_recov == true /\ out.tr_had_valid_auth == true)) /\
        (out.tr_any_permitted == true ==> (out.tr_visited_recov == true /\ out.tr_had_valid_auth == true))
      ))
      (decreases events)
  = match events with
    | [] -> ()
    | ev :: rest ->
        let next_acc = step_trace_once acc ev in
        if next_acc.tr_state = StateActive then (
          (* Once StateActive is reached from Recovery with valid auth, tr_visited_recov and tr_had_valid_auth are permanently latched true *)
          let rec latch_lemma (a: trace_accum) (evs: list trace_event)
            : Lemma
                (requires (a.tr_visited_recov == true /\ a.tr_had_valid_auth == true))
                (ensures (let o = run_trace a evs in o.tr_visited_recov == true /\ o.tr_had_valid_auth == true))
                (decreases evs)
            = match evs with
              | [] -> ()
              | e :: r -> latch_lemma (step_trace_once a e) r
          in
          latch_lemma next_acc rest
        ) else
          theorem_trace_quarantine_to_active_requires_recovery_and_auth next_acc rest

(* Theorem 22 (M4 Inductive): An Unauthenticated Trace Starting in Quarantine, Recovery, or Collapsed
   Never Reaches StateActive and Never Grants Operational Permission Over Any Trace Length *)
noextract
let rec theorem_trace_unauthenticated_never_active_or_permitted
  (acc: trace_accum) (events: list trace_event)
  : Lemma
      (requires (
        (acc.tr_state == StateQuarantine \/ acc.tr_state == StateRecovery \/ acc.tr_state == StateCollapsed) /\
        acc.tr_any_permitted == false /\
        all_unauthenticated events == true
      ))
      (ensures (
        let out = run_trace acc events in
        (out.tr_state == StateQuarantine \/ out.tr_state == StateRecovery \/ out.tr_state == StateCollapsed) /\
        out.tr_state =!= StateActive /\
        out.tr_any_permitted == false
      ))
      (decreases events)
  = match events with
    | [] -> ()
    | ev :: rest ->
        theorem_trace_unauthenticated_never_active_or_permitted (step_trace_once acc ev) rest


(* --- Stratum 2: Decoupled Cryptographic Policy Evaluation --- *)

[@ (CIntEnum "qf_v2_crypto_level_t") ]
type crypto_security_level =
  | LevelLegacyDeprecated : crypto_security_level
  | LevelStandardClassical : crypto_security_level
  | LevelPostQuantumFips   : crypto_security_level

type crypto_asset_descriptor = {
  asset_id       : FStar.UInt16.t;
  security_level : crypto_security_level;
  is_revoked     : bool;
}

type policy_criteria = {
  min_required_level : crypto_security_level;
  allow_revoked      : bool;
}

[@ (CExport "qf_core_v2_eval_crypto_asset") ]
val eval_crypto_asset : policy:policy_criteria -> asset:crypto_asset_descriptor -> policy_verdict
let eval_crypto_asset policy asset =
  if asset.is_revoked && not policy.allow_revoked then
    VerdictToxic
  else
    match policy.min_required_level, asset.security_level with
    | LevelPostQuantumFips, LevelPostQuantumFips -> VerdictCompliant
    | LevelPostQuantumFips, _                    -> VerdictDegraded
    | LevelStandardClassical, LevelLegacyDeprecated -> VerdictDegraded
    | _, _ -> VerdictCompliant

(* Theorem 6: Revoked Cryptographic Primitives Always Yield VerdictToxic When Revocation Disallowed *)
val theorem_revoked_primitive_is_toxic :
  policy:policy_criteria -> asset:crypto_asset_descriptor ->
  Lemma (requires (asset.is_revoked == true /\ policy.allow_revoked == false))
        (ensures (eval_crypto_asset policy asset == VerdictToxic))
let theorem_revoked_primitive_is_toxic policy asset = ()

(* Theorem 7: Strict PQC Mode Strictly Rejects Deprecated Primitives *)
val theorem_strict_pqc_rejects_deprecated :
  policy:policy_criteria -> asset:crypto_asset_descriptor ->
  Lemma (requires (policy.min_required_level == LevelPostQuantumFips /\
                   asset.security_level == LevelLegacyDeprecated))
        (ensures (eval_crypto_asset policy asset == VerdictDegraded \/
                  eval_crypto_asset policy asset == VerdictToxic))
let theorem_strict_pqc_rejects_deprecated policy asset = ()


(* --- Stratum 3: Wire Framing Bounds, Stateful Sequence Monotonicity & Reassembly --- *)

let max_chunk_len    : FStar.UInt16.t = 1450us
let max_total_chunks : FStar.UInt16.t = 64us
let max_sequence_id  : FStar.UInt32.t = 4294967294ul

type wire_frame_meta = {
  chunk_len    : FStar.UInt16.t;
  chunk_idx    : FStar.UInt16.t;
  total_chunks : FStar.UInt16.t;
  seq_id       : FStar.UInt32.t;
}

[@ (CIntEnum "qf_v2_wire_error_t") ]
type frame_verdict =
  | FrameValid   : frame_verdict
  | FrameInvalid : reason:FStar.UInt16.t -> frame_verdict

(* Single-frame stateless bounds check *)
[@ (CExport "qf_core_v2_eval_wire_bounds") ]
val eval_wire_bounds : frame:wire_frame_meta -> frame_verdict
let eval_wire_bounds frame =
  if frame.chunk_len = 0us || frame.chunk_len > max_chunk_len then
    FrameInvalid 3us (* ERR_CHUNK_BOUNDS *)
  else if frame.total_chunks = 0us || frame.total_chunks > max_total_chunks then
    FrameInvalid 3us (* ERR_CHUNK_BOUNDS *)
  else if frame.chunk_idx >= frame.total_chunks then
    FrameInvalid 3us (* ERR_CHUNK_BOUNDS *)
  else if frame.seq_id >= max_sequence_id then
    FrameInvalid 7us (* ERR_SEQ_EXHAUSTED *)
  else
    FrameValid

(* Stateful stream tracker for anti-replay monotonicity and multi-chunk reassembly *)
type wire_stream_state = {
  has_prev_seq         : bool;
  last_accepted_seq_id : FStar.UInt32.t;
  in_reassembly        : bool;
  active_msg_seq_id    : FStar.UInt32.t;
  expected_chunk_idx   : FStar.UInt16.t;
  expected_total_chunks: FStar.UInt16.t;
}

type wire_stream_result = {
  verdict      : frame_verdict;
  next_stream  : wire_stream_state;
  msg_complete : bool;
}

[@ (CExport "qf_core_v2_eval_wire_stream_step") ]
val eval_wire_stream_step :
  stream:wire_stream_state ->
  frame:wire_frame_meta ->
  wire_stream_result

let eval_wire_stream_step stream frame =
  match eval_wire_bounds frame with
  | FrameInvalid code ->
      { verdict = FrameInvalid code; next_stream = stream; msg_complete = false }
  | FrameValid ->
      if stream.in_reassembly then
        if frame.seq_id <> stream.active_msg_seq_id ||
           frame.total_chunks <> stream.expected_total_chunks ||
           frame.chunk_idx <> stream.expected_chunk_idx then
          { verdict = FrameInvalid 9us (* ERR_REASSEMBLY_MISMATCH *);
            next_stream = stream;
            msg_complete = false }
        else
          let next_idx = FStar.UInt16.add frame.chunk_idx 1us in
          if next_idx = frame.total_chunks then
            { verdict = FrameValid;
              next_stream = {
                has_prev_seq = true;
                last_accepted_seq_id = frame.seq_id;
                in_reassembly = false;
                active_msg_seq_id = 0ul;
                expected_chunk_idx = 0us;
                expected_total_chunks = 0us;
              };
              msg_complete = true }
          else
            { verdict = FrameValid;
              next_stream = {
                stream with
                expected_chunk_idx = next_idx;
              };
              msg_complete = false }
      else
        if frame.chunk_idx <> 0us then
          { verdict = FrameInvalid 9us (* ERR_REASSEMBLY_MISMATCH *);
            next_stream = stream;
            msg_complete = false }
        else if stream.has_prev_seq && frame.seq_id <= stream.last_accepted_seq_id then
          { verdict = FrameInvalid 8us (* ERR_SEQ_REPLAY_OR_ROLLBACK *);
            next_stream = stream;
            msg_complete = false }
        else if frame.total_chunks = 1us then
          { verdict = FrameValid;
            next_stream = {
              has_prev_seq = true;
              last_accepted_seq_id = frame.seq_id;
              in_reassembly = false;
              active_msg_seq_id = 0ul;
              expected_chunk_idx = 0us;
              expected_total_chunks = 0us;
            };
            msg_complete = true }
        else
          { verdict = FrameValid;
            next_stream = {
              stream with
              in_reassembly = true;
              active_msg_seq_id = frame.seq_id;
              expected_chunk_idx = 1us;
              expected_total_chunks = frame.total_chunks;
            };
            msg_complete = false }

(* Theorem 8: Out-of-bounds chunks are strictly rejected *)
val theorem_wire_bounds_enforced : frame:wire_frame_meta ->
  Lemma (requires (frame.chunk_len = 0us \/ frame.chunk_len > max_chunk_len \/
                   frame.total_chunks = 0us \/ frame.total_chunks > max_total_chunks \/
                   frame.chunk_idx >= frame.total_chunks))
        (ensures (eval_wire_bounds frame == FrameInvalid 3us))
let theorem_wire_bounds_enforced frame = ()

(* Theorem 9: Sequence rollover past 0xFFFFFFFE is strictly rejected *)
val theorem_seq_rollover_rejected : frame:wire_frame_meta ->
  Lemma (requires (frame.chunk_len > 0us /\ frame.chunk_len <= max_chunk_len /\
                   frame.total_chunks > 0us /\ frame.total_chunks <= max_total_chunks /\
                   frame.chunk_idx < frame.total_chunks /\
                   frame.seq_id >= max_sequence_id))
        (ensures (eval_wire_bounds frame == FrameInvalid 7us))
let theorem_seq_rollover_rejected frame = ()

(* Theorem 10 (M2): Replay or Rollback Sequence IDs Are Strictly Rejected *)
val theorem_seq_replay_or_rollback_rejected :
  stream:wire_stream_state -> frame:wire_frame_meta ->
  Lemma (requires (eval_wire_bounds frame == FrameValid /\
                   stream.in_reassembly == false /\
                   frame.chunk_idx == 0us /\
                   stream.has_prev_seq == true /\
                   frame.seq_id <= stream.last_accepted_seq_id))
        (ensures (let r = eval_wire_stream_step stream frame in
                  r.verdict == FrameInvalid 8us /\
                  r.msg_complete == false /\
                  r.next_stream == stream))
let theorem_seq_replay_or_rollback_rejected stream frame = ()

(* Theorem 11 (M2): Accepted New Message Strictly Advances Sequence Watermark *)
val theorem_new_message_strictly_advances_seq :
  stream:wire_stream_state -> frame:wire_frame_meta ->
  Lemma (requires (stream.in_reassembly == false /\
                   stream.has_prev_seq == true))
        (ensures (let r = eval_wire_stream_step stream frame in
                  (r.verdict == FrameValid /\ r.msg_complete == true) ==>
                    (r.next_stream.has_prev_seq == true /\
                     FStar.UInt32.v r.next_stream.last_accepted_seq_id > FStar.UInt32.v stream.last_accepted_seq_id)))
let theorem_new_message_strictly_advances_seq stream frame = ()

(* Theorem 12 (M2): Out-of-Order or Desynchronized Reassembly Chunks Are Strictly Rejected *)
val theorem_reassembly_mismatch_rejected :
  stream:wire_stream_state -> frame:wire_frame_meta ->
  Lemma (requires (eval_wire_bounds frame == FrameValid /\
                   stream.in_reassembly == true /\
                   (frame.seq_id <> stream.active_msg_seq_id \/
                    frame.total_chunks <> stream.expected_total_chunks \/
                    frame.chunk_idx <> stream.expected_chunk_idx)))
        (ensures (let r = eval_wire_stream_step stream frame in
                  r.verdict == FrameInvalid 9us /\
                  r.msg_complete == false /\
                  r.next_stream == stream))
let theorem_reassembly_mismatch_rejected stream frame = ()
