#include "QuantumFlex_Core_v2.h"
#include <stdalign.h>
#include <stddef.h>
#include <stdio.h>

/* =========================================================================
   Milestone M7 (Priority 3): C11 / Python ctypes ABI Layout Audit Tool
   Emits exact C11 sizeof, alignof, and field offsetof for every struct
   exported across the KaRaMeL C11 <-> Python ctypes FFI boundary.
   ========================================================================= */

int main(void) {
    printf("{\n");

    printf("  \"transition_result\": {\"size\": %zu, \"align\": %zu, \"fields\": {\"next_state\": %zu, \"retries_out\": %zu, \"permitted\": %zu}},\n",
           sizeof(transition_result), alignof(transition_result),
           offsetof(transition_result, next_state),
           offsetof(transition_result, retries_out),
           offsetof(transition_result, permitted));

    printf("  \"auth_attestation_input\": {\"size\": %zu, \"align\": %zu, \"fields\": {\"require_two_man\": %zu, \"current_epoch\": %zu, \"attestation_epoch\": %zu, \"sig1_valid\": %zu, \"signer1_id\": %zu, \"sig2_valid\": %zu, \"signer2_id\": %zu}},\n",
           sizeof(auth_attestation_input), alignof(auth_attestation_input),
           offsetof(auth_attestation_input, require_two_man),
           offsetof(auth_attestation_input, current_epoch),
           offsetof(auth_attestation_input, attestation_epoch),
           offsetof(auth_attestation_input, sig1_valid),
           offsetof(auth_attestation_input, signer1_id),
           offsetof(auth_attestation_input, sig2_valid),
           offsetof(auth_attestation_input, signer2_id));

    printf("  \"crypto_asset_descriptor\": {\"size\": %zu, \"align\": %zu, \"fields\": {\"asset_id\": %zu, \"security_level\": %zu, \"is_revoked\": %zu}},\n",
           sizeof(crypto_asset_descriptor), alignof(crypto_asset_descriptor),
           offsetof(crypto_asset_descriptor, asset_id),
           offsetof(crypto_asset_descriptor, security_level),
           offsetof(crypto_asset_descriptor, is_revoked));

    printf("  \"policy_criteria\": {\"size\": %zu, \"align\": %zu, \"fields\": {\"min_required_level\": %zu, \"allow_revoked\": %zu}},\n",
           sizeof(policy_criteria), alignof(policy_criteria),
           offsetof(policy_criteria, min_required_level),
           offsetof(policy_criteria, allow_revoked));

    printf("  \"wire_frame_meta\": {\"size\": %zu, \"align\": %zu, \"fields\": {\"chunk_len\": %zu, \"chunk_idx\": %zu, \"total_chunks\": %zu, \"seq_id\": %zu}},\n",
           sizeof(wire_frame_meta), alignof(wire_frame_meta),
           offsetof(wire_frame_meta, chunk_len),
           offsetof(wire_frame_meta, chunk_idx),
           offsetof(wire_frame_meta, total_chunks),
           offsetof(wire_frame_meta, seq_id));

    printf("  \"frame_verdict\": {\"size\": %zu, \"align\": %zu, \"fields\": {\"tag\": %zu, \"reason\": %zu}},\n",
           sizeof(frame_verdict), alignof(frame_verdict),
           offsetof(frame_verdict, tag),
           offsetof(frame_verdict, reason));

    printf("  \"wire_stream_state\": {\"size\": %zu, \"align\": %zu, \"fields\": {\"has_prev_seq\": %zu, \"last_accepted_seq_id\": %zu, \"in_reassembly\": %zu, \"active_msg_seq_id\": %zu, \"expected_chunk_idx\": %zu, \"expected_total_chunks\": %zu}},\n",
           sizeof(wire_stream_state), alignof(wire_stream_state),
           offsetof(wire_stream_state, has_prev_seq),
           offsetof(wire_stream_state, last_accepted_seq_id),
           offsetof(wire_stream_state, in_reassembly),
           offsetof(wire_stream_state, active_msg_seq_id),
           offsetof(wire_stream_state, expected_chunk_idx),
           offsetof(wire_stream_state, expected_total_chunks));

    printf("  \"wire_stream_result\": {\"size\": %zu, \"align\": %zu, \"fields\": {\"verdict\": %zu, \"next_stream\": %zu, \"msg_complete\": %zu}}\n",
           sizeof(wire_stream_result), alignof(wire_stream_result),
           offsetof(wire_stream_result, verdict),
           offsetof(wire_stream_result, next_stream),
           offsetof(wire_stream_result, msg_complete));

    printf("}\n");
    return 0;
}
