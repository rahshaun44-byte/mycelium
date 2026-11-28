#include "quantum-flex/verified_core_v2.h"
#include <string.h>

/* =========================================================================
   QUANTUMFLEX VERIFIED CORE v2 REFERENCE IMPLEMENTATION (Milestones M2–M5)
   Strictly maps to formal invariants in formal/QuantumFlex_Core_v2.fst
   ========================================================================= */

qf_v2_transition_result_t qf_v2_ref_step_fsm(
    uint8_t current,
    uint8_t verdict,
    uint8_t cred,
    uint16_t retries
) {
    qf_v2_transition_result_t res;
    uint16_t clamped_retries = (retries > QF_V2_DEFAULT_MAX_QUARANTINE_RETRIES)
                                   ? QF_V2_DEFAULT_MAX_QUARANTINE_RETRIES
                                   : retries;

    /* ABSORBING TERMINAL SINK (Theorem 1 & 19, Theorem 5g) */
    if (current == QF_V2_STATE_COLLAPSED) {
        res.next_state = QF_V2_STATE_COLLAPSED;
        res.retries_out = clamped_retries;
        res.permitted = false;
        return res;
    }

    /* UNINITIALIZED: Compliant -> Active, Toxic -> Collapsed (Theorem 5), Degraded/Unreachable -> Quarantine */
    if (current == QF_V2_STATE_UNINITIALIZED) {
        if (verdict == QF_V2_VERDICT_COMPLIANT) {
            res.next_state = QF_V2_STATE_ACTIVE;
            res.retries_out = 0;
            res.permitted = true;
        } else if (verdict == QF_V2_VERDICT_TOXIC) {
            res.next_state = QF_V2_STATE_COLLAPSED;
            res.retries_out = 0;
            res.permitted = false;
        } else {
            res.next_state = QF_V2_STATE_QUARANTINE;
            res.retries_out = 0;
            res.permitted = false;
        }
        return res;
    }

    /* ACTIVE: Normal operation. Violations trigger Quarantine or Collapse (Theorem 5) */
    if (current == QF_V2_STATE_ACTIVE) {
        if (verdict == QF_V2_VERDICT_COMPLIANT) {
            res.next_state = QF_V2_STATE_ACTIVE;
            res.retries_out = 0;
            res.permitted = true;
        } else if (verdict == QF_V2_VERDICT_TOXIC) {
            res.next_state = QF_V2_STATE_COLLAPSED;
            res.retries_out = 0;
            res.permitted = false;
        } else {
            res.next_state = QF_V2_STATE_QUARANTINE;
            res.retries_out = 0;
            res.permitted = false;
        }
        return res;
    }

    /* QUARANTINE: Errors increment retry budget up to bound. Recovery mandates StateRecovery (Theorems 2, 5, 20, 21) */
    if (current == QF_V2_STATE_QUARANTINE) {
        if (verdict == QF_V2_VERDICT_COMPLIANT) {
            res.next_state = QF_V2_STATE_RECOVERY;
            res.retries_out = 0;
            res.permitted = false;
        } else if (verdict == QF_V2_VERDICT_TOXIC) {
            res.next_state = QF_V2_STATE_COLLAPSED;
            res.retries_out = QF_V2_DEFAULT_MAX_QUARANTINE_RETRIES;
            res.permitted = false;
        } else {
            if (retries >= QF_V2_DEFAULT_MAX_QUARANTINE_RETRIES) {
                res.next_state = QF_V2_STATE_COLLAPSED;
                res.retries_out = QF_V2_DEFAULT_MAX_QUARANTINE_RETRIES;
                res.permitted = false;
            } else {
                res.next_state = QF_V2_STATE_QUARANTINE;
                res.retries_out = (uint16_t)(retries + 1);
                res.permitted = false;
            }
        }
        return res;
    }

    /* RECOVERY: Post-quarantine clearance. Active requires operator credentials (Theorems 4, 13, 18, 21, 22) */
    if (current == QF_V2_STATE_RECOVERY) {
        if (verdict == QF_V2_VERDICT_COMPLIANT &&
            (cred == QF_V2_CRED_OPERATOR_ATTESTATION || cred == QF_V2_CRED_TWO_MAN_ATTESTATION)) {
            res.next_state = QF_V2_STATE_ACTIVE;
            res.retries_out = 0;
            res.permitted = true;
        } else if (verdict == QF_V2_VERDICT_TOXIC) {
            res.next_state = QF_V2_STATE_COLLAPSED;
            res.retries_out = 0;
            res.permitted = false;
        } else {
            res.next_state = QF_V2_STATE_RECOVERY;
            res.retries_out = 0;
            res.permitted = false;
        }
        return res;
    }

    /* Out of bounds state -> Fail closed to Collapsed (Theorem 5g) */
    res.next_state = QF_V2_STATE_COLLAPSED;
    res.retries_out = clamped_retries;
    res.permitted = false;
    return res;
}

uint8_t qf_v2_ref_eval_auth_attestation(qf_v2_auth_attestation_input_t inp) {
    /* Theorem 16: Zero epoch or epoch mismatch fails closed to CredNone */
    if (inp.current_epoch == 0 || inp.attestation_epoch != inp.current_epoch) {
        return QF_V2_CRED_NONE;
    }

    /* Theorem 15: Primary signature invalid or zero signer ID fails closed */
    if (!inp.sig1_valid || inp.signer1_id == 0) {
        return QF_V2_CRED_NONE;
    }

    /* Valid distinct secondary signature upgrades to Two-Man (Theorems 13 & 18) */
    if (inp.sig2_valid && inp.signer2_id != 0 && inp.signer1_id != inp.signer2_id) {
        return QF_V2_CRED_TWO_MAN_ATTESTATION;
    }

    /* Single operator attestation path */
    if (!inp.require_two_man) {
        return QF_V2_CRED_OPERATOR_ATTESTATION;
    }

    /* Require two-man but valid secondary signature missing or colliding (Theorems 14/17) */
    return QF_V2_CRED_NONE;
}

qf_v2_transition_result_t qf_v2_ref_step_fsm_attested(
    uint8_t current,
    uint8_t verdict,
    qf_v2_auth_attestation_input_t auth_inp,
    uint16_t retries
) {
    uint8_t cred = qf_v2_ref_eval_auth_attestation(auth_inp);
    return qf_v2_ref_step_fsm(current, verdict, cred, retries);
}

uint8_t qf_v2_ref_eval_crypto_asset(
    qf_v2_policy_criteria_t policy,
    qf_v2_crypto_asset_descriptor_t asset
) {
    if (asset.is_revoked && !policy.allow_revoked) {
        return QF_V2_VERDICT_TOXIC;
    }
    if (asset.security_level < policy.min_required_level) {
        return QF_V2_VERDICT_DEGRADED;
    }
    return QF_V2_VERDICT_COMPLIANT;
}

qf_v2_frame_verdict_t qf_v2_ref_eval_wire_bounds(qf_v2_wire_frame_meta_t frame) {
    qf_v2_frame_verdict_t v;
    if (frame.chunk_len == 0 || frame.chunk_len > QF_V2_MAX_CHUNK_LEN) {
        v.tag = 1; v.reason = 3; return v;
    }
    if (frame.total_chunks == 0 || frame.total_chunks > QF_V2_MAX_TOTAL_CHUNKS) {
        v.tag = 1; v.reason = 3; return v;
    }
    if (frame.chunk_idx >= frame.total_chunks) {
        v.tag = 1; v.reason = 3; return v;
    }
    if (frame.seq_id >= QF_V2_MAX_SEQUENCE_ID) {
        v.tag = 1; v.reason = 7; return v;
    }
    v.tag = 0; v.reason = 0;
    return v;
}

qf_v2_wire_stream_result_t qf_v2_ref_eval_wire_stream_step(
    qf_v2_wire_stream_state_t stream,
    qf_v2_wire_frame_meta_t frame
) {
    qf_v2_wire_stream_result_t res;
    memset(&res, 0, sizeof(res));

    qf_v2_frame_verdict_t bounds = qf_v2_ref_eval_wire_bounds(frame);
    if (bounds.tag != 0) {
        res.verdict = bounds;
        res.next_stream = stream;
        res.msg_complete = false;
        return res;
    }

    if (stream.in_reassembly) {
        /* In-flight message continuity check (Theorem 12, reason 9) */
        if (frame.seq_id != stream.active_msg_seq_id ||
            frame.total_chunks != stream.expected_total_chunks ||
            frame.chunk_idx != stream.expected_chunk_idx) {
            res.verdict.tag = 1;
            res.verdict.reason = 9;
            res.next_stream = stream;
            res.msg_complete = false;
            return res;
        }

        uint16_t next_idx = (uint16_t)(frame.chunk_idx + 1);
        if (next_idx == frame.total_chunks) {
            /* Message complete */
            res.verdict.tag = 0;
            res.verdict.reason = 0;
            res.next_stream.has_prev_seq = true;
            res.next_stream.last_accepted_seq_id = frame.seq_id;
            res.next_stream.in_reassembly = false;
            res.next_stream.active_msg_seq_id = 0;
            res.next_stream.expected_chunk_idx = 0;
            res.next_stream.expected_total_chunks = 0;
            res.msg_complete = true;
            return res;
        } else {
            /* Intermediate chunk */
            res.verdict.tag = 0;
            res.verdict.reason = 0;
            res.next_stream.has_prev_seq = stream.has_prev_seq;
            res.next_stream.last_accepted_seq_id = stream.last_accepted_seq_id;
            res.next_stream.in_reassembly = true;
            res.next_stream.active_msg_seq_id = frame.seq_id;
            res.next_stream.expected_chunk_idx = next_idx;
            res.next_stream.expected_total_chunks = frame.total_chunks;
            res.msg_complete = false;
            return res;
        }
    } else {
        /* Not currently in reassembly */
        if (frame.chunk_idx != 0) {
            res.verdict.tag = 1;
            res.verdict.reason = 9;
            res.next_stream = stream;
            res.msg_complete = false;
            return res;
        }

        /* Anti-replay & strict monotonicity check (Theorems 10 & 11, reason 8) */
        if (stream.has_prev_seq && frame.seq_id <= stream.last_accepted_seq_id) {
            res.verdict.tag = 1;
            res.verdict.reason = 8;
            res.next_stream = stream;
            res.msg_complete = false;
            return res;
        }

        if (frame.total_chunks == 1) {
            /* Single chunk message complete */
            res.verdict.tag = 0;
            res.verdict.reason = 0;
            res.next_stream.has_prev_seq = true;
            res.next_stream.last_accepted_seq_id = frame.seq_id;
            res.next_stream.in_reassembly = false;
            res.next_stream.active_msg_seq_id = 0;
            res.next_stream.expected_chunk_idx = 0;
            res.next_stream.expected_total_chunks = 0;
            res.msg_complete = true;
            return res;
        } else {
            /* Multi-chunk message initiated */
            res.verdict.tag = 0;
            res.verdict.reason = 0;
            res.next_stream.has_prev_seq = stream.has_prev_seq;
            res.next_stream.last_accepted_seq_id = stream.last_accepted_seq_id;
            res.next_stream.in_reassembly = true;
            res.next_stream.active_msg_seq_id = frame.seq_id;
            res.next_stream.expected_chunk_idx = 1;
            res.next_stream.expected_total_chunks = frame.total_chunks;
            res.msg_complete = false;
            return res;
        }
    }
}
