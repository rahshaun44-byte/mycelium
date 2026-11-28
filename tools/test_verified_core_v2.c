#include "QuantumFlex_Core_v2.h"
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

/* =========================================================================
   QUANTUMFLEX CORE v2 (M2 + M3): VERIFIED C11 INVARIANT HARNESS
   Exercises KaRaMeL-extracted C11 (src/core/generated_v2/QuantumFlex_Core_v2.c)
   against all M2 & M3 strengthened formal theorems:
     1. Theorem 5 (Unconditional): VerdictToxic collapses ALL 5 states
        (including StateUninitialized).
     2. Theorem 5g (Unconditional): retries_out <= default_max_quarantine_retries (3)
        for ALL states, verdicts, credentials, and arbitrary uint16_t retries
        (including 0..65535).
     3. Rego Alignment: default_max_quarantine_retries == 3.
     4. Theorems 10, 11, 12 (M2): Stateful sequence monotonicity, replay/rollback
        rejection (ERR 8), and multi-chunk reassembly continuity (ERR 9).
     5. Theorems 13..18 (M3): Explicit authorization verification semantics
        (eval_auth_attestation & step_fsm_attested):
        - Two-man attestation requires 2 valid signatures, distinct non-zero
          signer IDs (signer1_id != signer2_id), and fresh non-zero epoch.
        - Same-signer collision never yields two-man attestation and fails
          closed under require_two_man.
        - Stale/zero epoch or missing/invalid primary sig always fails closed.
   ========================================================================= */

static uint64_t total_checks = 0;

static void test_m2_fsm_exhaustive(void) {
    printf("[*] [M2-1/4] Exhaustive FSM Invariant & Unconditional Boundary Verification...\n");
    assert(default_max_quarantine_retries == 3U);

    const engine_state states[5] = {
        StateUninitialized,
        StateActive,
        StateQuarantine,
        StateRecovery,
        StateCollapsed
    };
    const policy_verdict verdicts[4] = {
        VerdictCompliant,
        VerdictDegraded,
        VerdictToxic,
        VerdictSupervisorUnreachable
    };
    const auth_credential creds[3] = {
        CredNone,
        CredOperatorAttestation,
        CredTwoManAttestation
    };
    const uint16_t retry_samples[12] = {
        0, 1, 2, 3, 4, 5, 6, 10, 100, 1000, 32767, 65535
    };

    uint64_t count = 0;
    for (size_t si = 0; si < 5; si++) {
        engine_state cur = states[si];
        for (size_t vi = 0; vi < 4; vi++) {
            policy_verdict ver = verdicts[vi];
            for (size_t ci = 0; ci < 3; ci++) {
                auth_credential crd = creds[ci];
                for (size_t ri = 0; ri < 12; ri++) {
                    uint16_t ret = retry_samples[ri];
                    transition_result r = step_fsm(cur, ver, crd, ret);

                    /* Theorem 5g (UNCONDITIONAL): retries_out <= 3 for ALL inputs */
                    assert(r.retries_out <= default_max_quarantine_retries);

                    /* Theorem 5 (UNCONDITIONAL): VerdictToxic collapses EVERY state (including StateUninitialized) */
                    if (ver == VerdictToxic) {
                        assert(r.next_state == StateCollapsed);
                        assert(r.permitted == false);
                    }

                    /* Theorem 1 & 5c: Collapsed is absorbing and never permitted */
                    if (cur == StateCollapsed) {
                        assert(r.next_state == StateCollapsed);
                        assert(r.permitted == false);
                    }

                    /* Theorem 2 & 5a: Quarantine never permitted; non-compliant never Active */
                    if (cur == StateQuarantine) {
                        assert(r.permitted == false);
                        if (ver != VerdictCompliant) {
                            assert(r.next_state != StateActive);
                        } else {
                            /* Theorem 3: Quarantine + Compliant -> StateRecovery */
                            assert(r.next_state == StateRecovery);
                            assert(r.retries_out == 0U);
                        }
                    }

                    /* Theorem 4 & 5b: Recovery without credential never Active and never permitted */
                    if (cur == StateRecovery && crd == CredNone) {
                        assert(r.next_state != StateActive);
                        assert(r.permitted == false);
                    }

                    /* Theorem 5f: Retry monotonicity up to threshold 3, then collapse */
                    if (cur == StateQuarantine &&
                        (ver == VerdictDegraded || ver == VerdictSupervisorUnreachable)) {
                        if (ret < default_max_quarantine_retries) {
                            assert(r.next_state == StateQuarantine);
                            assert(r.retries_out == (uint16_t)(ret + 1U));
                            assert(r.permitted == false);
                        } else {
                            assert(r.next_state == StateCollapsed);
                            assert(r.retries_out == default_max_quarantine_retries);
                            assert(r.permitted == false);
                        }
                    }

                    count++;
                    total_checks++;
                }
            }
        }
    }

    /* Full uint16_t sweep (0..65535) on StateUninitialized + VerdictToxic and StateQuarantine + Degraded */
    for (uint32_t ret = 0; ret <= 65535U; ret++) {
        transition_result rt = step_fsm(StateUninitialized, VerdictToxic, CredTwoManAttestation, (uint16_t)ret);
        assert(rt.next_state == StateCollapsed);
        assert(rt.permitted == false);
        assert(rt.retries_out <= default_max_quarantine_retries);

        transition_result rq = step_fsm(StateQuarantine, VerdictDegraded, CredOperatorAttestation, (uint16_t)ret);
        assert(rq.retries_out <= default_max_quarantine_retries);
        count += 2;
        total_checks += 2;
    }

    printf("    [+] Discharged %llu FSM & full uint16_t boundary vectors.\n",
           (unsigned long long)count);
}

static void test_m3_auth_attestation_exhaustive(void) {
    printf("[*] [M3-2/4] Exhaustive M3 Authorization Verification Semantics (Theorems 13..18)...\n");

    const uint32_t epochs[4] = { 0U, 1U, 42U, 0xFFFFFFFEU };
    const uint16_t signer_ids[5] = { 0U, 1U, 2U, 77U, 65535U };
    const policy_verdict verdicts[4] = {
        VerdictCompliant,
        VerdictDegraded,
        VerdictToxic,
        VerdictSupervisorUnreachable
    };

    uint64_t count = 0;
    for (int req2 = 0; req2 <= 1; req2++) {
        for (size_t cei = 0; cei < 4; cei++) {
            uint32_t cur_ep = epochs[cei];
            for (size_t aei = 0; aei < 4; aei++) {
                uint32_t att_ep = epochs[aei];
                for (int s1v = 0; s1v <= 1; s1v++) {
                    for (size_t id1i = 0; id1i < 5; id1i++) {
                        uint16_t id1 = signer_ids[id1i];
                        for (int s2v = 0; s2v <= 1; s2v++) {
                            for (size_t id2i = 0; id2i < 5; id2i++) {
                                uint16_t id2 = signer_ids[id2i];
                                auth_attestation_input inp = {
                                    .require_two_man = (bool)req2,
                                    .current_epoch = cur_ep,
                                    .attestation_epoch = att_ep,
                                    .sig1_valid = (bool)s1v,
                                    .signer1_id = id1,
                                    .sig2_valid = (bool)s2v,
                                    .signer2_id = id2
                                };

                                auth_credential cred = eval_auth_attestation(inp);

                                /* Theorem 13: Two-man attestation requires dual valid sigs, distinct non-zero IDs, fresh non-zero epoch */
                                if (cred == CredTwoManAttestation) {
                                    assert(inp.sig1_valid == true);
                                    assert(inp.sig2_valid == true);
                                    assert(inp.signer1_id != 0U);
                                    assert(inp.signer2_id != 0U);
                                    assert(inp.signer1_id != inp.signer2_id);
                                    assert(inp.current_epoch != 0U);
                                    assert(inp.attestation_epoch == inp.current_epoch);
                                }

                                /* Theorem 14: Same-signer collision never yields CredTwoManAttestation, and fails closed under require_two_man */
                                if (inp.signer1_id == inp.signer2_id) {
                                    assert(cred != CredTwoManAttestation);
                                    if (inp.require_two_man) {
                                        assert(cred == CredNone);
                                    }
                                }

                                /* Theorem 15: Stale, future, or zero epoch always fails closed */
                                if (inp.current_epoch == 0U || inp.attestation_epoch != inp.current_epoch) {
                                    assert(cred == CredNone);
                                }

                                /* Theorem 16: Missing/invalid primary signature or zero signer1_id always fails closed */
                                if (!inp.sig1_valid || inp.signer1_id == 0U) {
                                    assert(cred == CredNone);
                                }

                                /* Theorem 17: Under two-man policy, single signer or invalid secondary signer fails closed */
                                if (inp.require_two_man &&
                                    (!inp.sig2_valid || inp.signer2_id == 0U || inp.signer1_id == inp.signer2_id)) {
                                    assert(cred == CredNone);
                                }

                                /* Theorem 18: End-to-end step_fsm_attested from StateRecovery */
                                for (size_t vi = 0; vi < 4; vi++) {
                                    transition_result tr = step_fsm_attested(StateRecovery, verdicts[vi], inp, 0U);
                                    if (tr.next_state == StateActive || tr.permitted) {
                                        assert(verdicts[vi] == VerdictCompliant);
                                        assert(inp.current_epoch != 0U);
                                        assert(inp.attestation_epoch == inp.current_epoch);
                                        assert(inp.sig1_valid == true);
                                        assert(inp.signer1_id != 0U);
                                        if (inp.require_two_man) {
                                            assert(inp.sig2_valid == true);
                                            assert(inp.signer2_id != 0U);
                                            assert(inp.signer1_id != inp.signer2_id);
                                        }
                                    }
                                    count++;
                                    total_checks++;
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    printf("    [+] Discharged %llu M3 authorization & attested recovery vectors.\n",
           (unsigned long long)count);
}

static void test_m2_crypto_policy(void) {
    printf("[*] [M2-3/4] Exhaustive Cryptographic Asset Policy Verification...\n");
    const crypto_security_level levels[3] = {
        LevelLegacyDeprecated,
        LevelStandardClassical,
        LevelPostQuantumFips
    };
    uint64_t count = 0;
    for (size_t mi = 0; mi < 3; mi++) {
        for (int allow_rev = 0; allow_rev <= 1; allow_rev++) {
            for (size_t ai = 0; ai < 3; ai++) {
                for (int is_rev = 0; is_rev <= 1; is_rev++) {
                    policy_criteria pol = { levels[mi], (bool)allow_rev };
                    crypto_asset_descriptor ast = { 768U, levels[ai], (bool)is_rev };
                    policy_verdict v = eval_crypto_asset(pol, ast);

                    /* Theorem 6: Revoked + allow_revoked==false -> VerdictToxic */
                    if (ast.is_revoked && !pol.allow_revoked) {
                        assert(v == VerdictToxic);
                    }
                    /* Theorem 7: Strict PQC rejects legacy deprecated */
                    if (pol.min_required_level == LevelPostQuantumFips &&
                        ast.security_level == LevelLegacyDeprecated) {
                        assert(v == VerdictDegraded || v == VerdictToxic);
                    }
                    count++;
                    total_checks++;
                }
            }
        }
    }
    printf("    [+] Discharged %llu cryptographic policy vectors.\n",
           (unsigned long long)count);
}

static void test_m2_stateful_wire_stream(void) {
    printf("[*] [M2-4/4] Stateful Wire Stream Monotonicity, Anti-Replay & Reassembly Verification...\n");
    uint64_t count = 0;

    wire_stream_state st = {
        .has_prev_seq = false,
        .last_accepted_seq_id = 0U,
        .in_reassembly = false,
        .active_msg_seq_id = 0U,
        .expected_chunk_idx = 0U,
        .expected_total_chunks = 0U
    };

    /* 1. Accept initial single-chunk message at seq_id = 10 */
    wire_frame_meta f1 = { .chunk_len = 512U, .chunk_idx = 0U, .total_chunks = 1U, .seq_id = 10U };
    wire_stream_result r1 = eval_wire_stream_step(st, f1);
    assert(r1.verdict.tag == FrameValid);
    assert(r1.msg_complete == true);
    assert(r1.next_stream.has_prev_seq == true);
    assert(r1.next_stream.last_accepted_seq_id == 10U);
    st = r1.next_stream;
    count++;

    /* 2. Theorem 10: Replay of seq_id == 10 must be rejected with ERR 8 */
    wire_stream_result r_replay = eval_wire_stream_step(st, f1);
    assert(r_replay.verdict.tag == FrameInvalid);
    assert(r_replay.verdict.reason == 8U);
    assert(r_replay.msg_complete == false);
    count++;

    /* 3. Theorem 10: Rollback to seq_id == 5 must be rejected with ERR 8 */
    wire_frame_meta f_rollback = { .chunk_len = 512U, .chunk_idx = 0U, .total_chunks = 1U, .seq_id = 5U };
    wire_stream_result r_rollback = eval_wire_stream_step(st, f_rollback);
    assert(r_rollback.verdict.tag == FrameInvalid);
    assert(r_rollback.verdict.reason == 8U);
    assert(r_rollback.msg_complete == false);
    count++;

    /* 4. Theorem 12: Starting a new message at chunk_idx = 1 (instead of 0) must fail with ERR 9 */
    wire_frame_meta f_bad_start = { .chunk_len = 512U, .chunk_idx = 1U, .total_chunks = 3U, .seq_id = 11U };
    wire_stream_result r_bad_start = eval_wire_stream_step(st, f_bad_start);
    assert(r_bad_start.verdict.tag == FrameInvalid);
    assert(r_bad_start.verdict.reason == 9U);
    count++;

    /* 5. Multi-chunk message (3 chunks) at seq_id = 11 */
    wire_frame_meta c0 = { .chunk_len = 1450U, .chunk_idx = 0U, .total_chunks = 3U, .seq_id = 11U };
    wire_stream_result rc0 = eval_wire_stream_step(st, c0);
    assert(rc0.verdict.tag == FrameValid);
    assert(rc0.msg_complete == false);
    assert(rc0.next_stream.in_reassembly == true);
    assert(rc0.next_stream.expected_chunk_idx == 1U);
    st = rc0.next_stream;
    count++;

    /* Theorem 12: Mid-stream chunk skip (chunk_idx = 2 when expecting 1) -> ERR 9 */
    wire_frame_meta c_skip = { .chunk_len = 1450U, .chunk_idx = 2U, .total_chunks = 3U, .seq_id = 11U };
    wire_stream_result r_skip = eval_wire_stream_step(st, c_skip);
    assert(r_skip.verdict.tag == FrameInvalid && r_skip.verdict.reason == 9U);
    count++;

    /* Theorem 12: Mid-stream total_chunks mutation (total_chunks = 4 when expecting 3) -> ERR 9 */
    wire_frame_meta c_mut = { .chunk_len = 1450U, .chunk_idx = 1U, .total_chunks = 4U, .seq_id = 11U };
    wire_stream_result r_mut = eval_wire_stream_step(st, c_mut);
    assert(r_mut.verdict.tag == FrameInvalid && r_mut.verdict.reason == 9U);
    count++;

    /* Theorem 12: Mid-stream seq_id splice (seq_id = 12 when active is 11) -> ERR 9 */
    wire_frame_meta c_splice = { .chunk_len = 1450U, .chunk_idx = 1U, .total_chunks = 3U, .seq_id = 12U };
    wire_stream_result r_splice = eval_wire_stream_step(st, c_splice);
    assert(r_splice.verdict.tag == FrameInvalid && r_splice.verdict.reason == 9U);
    count++;

    /* Valid chunk 1 and chunk 2 complete the message and advance watermark to 11 */
    wire_frame_meta c1 = { .chunk_len = 1450U, .chunk_idx = 1U, .total_chunks = 3U, .seq_id = 11U };
    wire_stream_result rc1 = eval_wire_stream_step(st, c1);
    assert(rc1.verdict.tag == FrameValid && rc1.msg_complete == false);
    st = rc1.next_stream;

    wire_frame_meta c2 = { .chunk_len = 400U, .chunk_idx = 2U, .total_chunks = 3U, .seq_id = 11U };
    wire_stream_result rc2 = eval_wire_stream_step(st, c2);
    assert(rc2.verdict.tag == FrameValid && rc2.msg_complete == true);
    assert(rc2.next_stream.in_reassembly == false);
    assert(rc2.next_stream.last_accepted_seq_id == 11U);
    st = rc2.next_stream;
    count += 2;

    /* 6. 10,000 monotonic + adversarial stream vectors */
    for (uint32_t s = 12U; s < 10012U; s++) {
        wire_frame_meta fw = { .chunk_len = (uint16_t)((s % 1450U) + 1U), .chunk_idx = 0U, .total_chunks = 1U, .seq_id = s };
        wire_stream_result rw = eval_wire_stream_step(st, fw);
        assert(rw.verdict.tag == FrameValid && rw.msg_complete == true);
        assert(rw.next_stream.last_accepted_seq_id > st.last_accepted_seq_id);
        st = rw.next_stream;

        wire_stream_result rr = eval_wire_stream_step(st, fw);
        assert(rr.verdict.tag == FrameInvalid && rr.verdict.reason == 8U);
        count += 2;
        total_checks += 2;
    }

    total_checks += 10;
    printf("    [+] Discharged %llu stateful wire stream & anti-replay vectors.\n",
           (unsigned long long)count);
}

static void test_m4_inductive_traces(void) {
    printf("[*] [M4-5/5] Multi-Step Inductive State-Transition Trace Verification (Theorems 19..22)...\n");
    uint64_t count = 0;

    const policy_verdict verdicts[4] = {
        VerdictCompliant,
        VerdictDegraded,
        VerdictToxic,
        VerdictSupervisorUnreachable
    };

    /* 1. Theorem 19: StateCollapsed is permanently terminal over 2,500 multi-step traces of length 16 */
    for (uint32_t t = 0; t < 2500U; t++) {
        engine_state st = StateCollapsed;
        uint16_t retries = (uint16_t)(t % 10U);
        for (uint32_t step = 0; step < 16U; step++) {
            policy_verdict v = verdicts[(t + step) % 4U];
            auth_attestation_input inp = {
                .require_two_man = ((step & 1U) != 0U),
                .current_epoch = step + 1U,
                .attestation_epoch = step + 1U,
                .sig1_valid = true,
                .signer1_id = 10U,
                .sig2_valid = true,
                .signer2_id = 20U
            };
            transition_result r = step_fsm_attested(st, v, inp, retries);
            assert(r.next_state == StateCollapsed);
            assert(r.permitted == false);
            assert(r.retries_out <= default_max_quarantine_retries);
            st = r.next_state;
            retries = r.retries_out;
            count++;
            total_checks++;
        }
    }

    /* 2. Theorem 21 & 22: From StateQuarantine, 2,500 unauthenticated multi-step traces of length 16
       never reach StateActive and never set permitted == true */
    for (uint32_t t = 0; t < 2500U; t++) {
        engine_state st = StateQuarantine;
        uint16_t retries = 0U;
        for (uint32_t step = 0; step < 16U; step++) {
            policy_verdict v = verdicts[(t + step * 3U) % 4U];
            /* Unauthenticated input: either stale epoch, same signer under two-man, or invalid primary sig */
            auth_attestation_input unauth = {
                .require_two_man = true,
                .current_epoch = 100U,
                .attestation_epoch = (step % 2U == 0U) ? 99U : 100U,
                .sig1_valid = true,
                .signer1_id = 7U,
                .sig2_valid = true,
                .signer2_id = 7U /* Same signer collision -> CredNone under Theorem 14/17 */
            };
            assert(eval_auth_attestation(unauth) == CredNone);
            transition_result r = step_fsm_attested(st, v, unauth, retries);
            assert(r.next_state != StateActive);
            assert(r.permitted == false);
            assert(r.retries_out <= default_max_quarantine_retries);
            st = r.next_state;
            retries = r.retries_out;
            count++;
            total_checks++;
        }
    }

    /* 3. Theorem 21 positive & boundary trace: Quarantine -> Recovery -> Active requires both
       compliant verdict into Recovery AND valid authenticated attestation out of Recovery */
    for (uint32_t t = 0; t < 2000U; t++) {
        engine_state st = StateQuarantine;
        uint16_t retries = 0U;
        bool visited_recovery = false;
        bool had_valid_auth = false;

        for (uint32_t step = 0; step < 8U; step++) {
            policy_verdict v = ((t + step) % 3U == 0U) ? VerdictCompliant : VerdictDegraded;
            bool give_valid_auth = (step == 5U);
            auth_attestation_input inp = {
                .require_two_man = true,
                .current_epoch = 500U,
                .attestation_epoch = give_valid_auth ? 500U : 499U,
                .sig1_valid = give_valid_auth,
                .signer1_id = 1U,
                .sig2_valid = give_valid_auth,
                .signer2_id = 2U
            };
            auth_credential c = eval_auth_attestation(inp);
            transition_result r = step_fsm(st, v, c, retries);
            if (st == StateRecovery || r.next_state == StateRecovery) {
                visited_recovery = true;
            }
            if (st == StateRecovery && r.next_state == StateActive &&
                (c == CredOperatorAttestation || c == CredTwoManAttestation)) {
                had_valid_auth = true;
            }
            if (r.next_state == StateActive || r.permitted) {
                assert(visited_recovery == true);
                assert(had_valid_auth == true);
            }
            st = r.next_state;
            retries = r.retries_out;
            count++;
            total_checks++;
        }
    }

    printf("    [+] Discharged %llu M4 multi-step inductive trace steps.\n",
           (unsigned long long)count);
}

int main(void) {
    printf("================================================================================\n");
    printf("QUANTUMFLEX CORE v2 (M2–M4): STRENGTHENED FORMAL INVARIANT C11 VERIFICATION\n");
    printf("================================================================================\n");
    test_m2_fsm_exhaustive();
    test_m3_auth_attestation_exhaustive();
    test_m2_crypto_policy();
    test_m2_stateful_wire_stream();
    test_m4_inductive_traces();
    printf("================================================================================\n");
    printf("[PASS] ALL %llu M2–M4 STRENGTHENED INVARIANT CHECKS VERIFIED IN EXTRACTED C11\n",
           (unsigned long long)total_checks);
    printf("================================================================================\n");
    return 0;
}
