#ifndef QUANTUMFLEX_VERIFIED_CORE_V2_H
#define QUANTUMFLEX_VERIFIED_CORE_V2_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Engine states */
typedef enum {
    QF_V2_STATE_UNINITIALIZED = 0,
    QF_V2_STATE_ACTIVE        = 1,
    QF_V2_STATE_QUARANTINE    = 2,
    QF_V2_STATE_RECOVERY      = 3,
    QF_V2_STATE_COLLAPSED     = 4
} qf_v2_engine_state_t;

/* Policy verdicts */
typedef enum {
    QF_V2_VERDICT_COMPLIANT              = 0,
    QF_V2_VERDICT_DEGRADED               = 1,
    QF_V2_VERDICT_TOXIC                  = 2,
    QF_V2_VERDICT_SUPERVISOR_UNREACHABLE = 3
} qf_v2_policy_verdict_t;

/* Auth credentials */
typedef enum {
    QF_V2_CRED_NONE                  = 0,
    QF_V2_CRED_OPERATOR_ATTESTATION = 1,
    QF_V2_CRED_TWO_MAN_ATTESTATION  = 2
} qf_v2_auth_cred_t;

/* Transition result */
typedef struct {
    uint8_t  next_state;
    uint16_t retries_out;
    bool     permitted;
} qf_v2_transition_result_t;

/* M3: Auth attestation input */
typedef struct {
    bool     require_two_man;
    uint32_t current_epoch;
    uint32_t attestation_epoch;
    bool     sig1_valid;
    uint16_t signer1_id;
    bool     sig2_valid;
    uint16_t signer2_id;
} qf_v2_auth_attestation_input_t;

/* Crypto security level */
typedef enum {
    QF_V2_LEVEL_LEGACY_DEPRECATED = 0,
    QF_V2_LEVEL_STANDARD_CLASSICAL = 1,
    QF_V2_LEVEL_POST_QUANTUM_FIPS  = 2
} qf_v2_security_level_t;

typedef struct {
    uint16_t asset_id;
    uint8_t  security_level;
    bool     is_revoked;
} qf_v2_crypto_asset_descriptor_t;

typedef struct {
    uint8_t min_required_level;
    bool    allow_revoked;
} qf_v2_policy_criteria_t;

/* Wire frame metadata */
typedef struct {
    uint16_t chunk_len;
    uint16_t chunk_idx;
    uint16_t total_chunks;
    uint32_t seq_id;
} qf_v2_wire_frame_meta_t;

typedef struct {
    uint8_t  tag;    /* 0 = Valid, 1 = Invalid */
    uint16_t reason;
} qf_v2_frame_verdict_t;

typedef struct {
    bool     has_prev_seq;
    uint32_t last_accepted_seq_id;
    bool     in_reassembly;
    uint32_t active_msg_seq_id;
    uint16_t expected_chunk_idx;
    uint16_t expected_total_chunks;
} qf_v2_wire_stream_state_t;

typedef struct {
    qf_v2_frame_verdict_t     verdict;
    qf_v2_wire_stream_state_t next_stream;
    bool                      msg_complete;
} qf_v2_wire_stream_result_t;

#define QF_V2_DEFAULT_MAX_QUARANTINE_RETRIES ((uint16_t)3)
#define QF_V2_MAX_CHUNK_LEN                  ((uint16_t)1450)
#define QF_V2_MAX_TOTAL_CHUNKS               ((uint16_t)64)
#define QF_V2_MAX_SEQUENCE_ID                ((uint32_t)0xFFFFFFFEU)

/* Core reference API functions */
qf_v2_transition_result_t qf_v2_ref_step_fsm(
    uint8_t current,
    uint8_t verdict,
    uint8_t cred,
    uint16_t retries
);

uint8_t qf_v2_ref_eval_auth_attestation(
    qf_v2_auth_attestation_input_t inp
);

qf_v2_transition_result_t qf_v2_ref_step_fsm_attested(
    uint8_t current,
    uint8_t verdict,
    qf_v2_auth_attestation_input_t auth_inp,
    uint16_t retries
);

uint8_t qf_v2_ref_eval_crypto_asset(
    qf_v2_policy_criteria_t policy,
    qf_v2_crypto_asset_descriptor_t asset
);

qf_v2_frame_verdict_t qf_v2_ref_eval_wire_bounds(
    qf_v2_wire_frame_meta_t frame
);

qf_v2_wire_stream_result_t qf_v2_ref_eval_wire_stream_step(
    qf_v2_wire_stream_state_t stream,
    qf_v2_wire_frame_meta_t frame
);

#ifdef __cplusplus
}
#endif

#endif /* QUANTUMFLEX_VERIFIED_CORE_V2_H */
