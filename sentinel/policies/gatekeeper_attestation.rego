package quantumflex.telemetry.gatekeeper

import rego.v1

# PCR 10 / IMA Gatekeeper.
# Input is prepared by quantumflex-telemetry (PcrReplayEngine).
# allow → invariant Y. not allow → Ghost sink h.
# Ghost output has zero authority. It is not an admission candidate
# until a later A(Δx, k) pass. H_attack = 0.

default allow := false

# Complete assignment: a clean allow cannot still route to Ghost.
# A default of true plus `route_to_ghost { not allow }` would leave
# route_to_ghost true even when allow succeeded.
default route_to_ghost := false

route_to_ghost if {
	not allow
}

# ------------------------------------------------------------------------------
# 1. Hardware quote and cryptographic nonce validation
# ------------------------------------------------------------------------------

# Boolean rules are undefined when their body fails. Default them so
# ghost_node_manifest can always embed a real true/false.
default valid_pcr_replay := false
default valid_attestation_nonce := false

valid_pcr_replay if {
	input.pcr_matches == true
	input.replayed_pcr10 == input.expected_pcr10
	not input.anomaly
}

valid_attestation_nonce if {
	expected_nonce := data.active_epoch_nonces[input.node_uuid]
	input.epoch_nonce == expected_nonce
}

# ------------------------------------------------------------------------------
# 2. Linux IMA binary & library path verification
# ------------------------------------------------------------------------------

unauthorized_entries contains violation if {
	some record in input.ima_records
	expected_hash := data.golden_manifest[record.file_path]
	record.file_hash != expected_hash
	violation := {
		"file_path": record.file_path,
		"executed_hash": record.file_hash,
		"expected_hash": expected_hash,
		"reason": "Hash mismatch against golden manifest",
	}
}

unregistered_binaries contains violation if {
	some record in input.ima_records
	not data.golden_manifest[record.file_path]
	violation := {
		"file_path": record.file_path,
		"executed_hash": record.file_hash,
		"reason": "Binary path not present in golden manifest",
	}
}

runtime_execution_violations := array.concat(
	[v | some v in unauthorized_entries],
	[v | some v in unregistered_binaries],
)

# ------------------------------------------------------------------------------
# 3. Deterministic Gatekeeper verdict
# ------------------------------------------------------------------------------
# Philosophy: Y = f(x - h) + k
# Spec:       Y_t = F(A(x_t, k_t), k_t)
# h ≠ 0 → x_q. Recovery never grants authority.

allow if {
	valid_pcr_replay
	valid_attestation_nonce
	count(runtime_execution_violations) == 0
}

# ------------------------------------------------------------------------------
# 4. Malformed-input normalisation (forensics only, never grants allow)
# ------------------------------------------------------------------------------
# Missing or mistyped fields used to leave ghost_node_manifest undefined, so the
# dispatcher raised "missing manifest" and the evidence was dropped. These helpers
# only shape the Ghost payload; allow still reads raw input and stays false.

_in := input if {
	is_object(input)
} else := {}

_string_fields := ["node_uuid", "epoch_nonce", "replayed_pcr10", "expected_pcr10"]

_field(key) := v if {
	v := object.get(_in, key, null)
	is_string(v)
} else := "<missing>" if {
	object.get(_in, key, null) == null
} else := sprintf("<invalid:%s>", [type_name(object.get(_in, key, null))])

malformed_input_problems contains "input:not_object" if not is_object(input)

malformed_input_problems contains sprintf("%s:missing", [key]) if {
	some key in _string_fields
	object.get(_in, key, null) == null
}

malformed_input_problems contains sprintf("%s:not_string", [key]) if {
	some key in _string_fields
	v := object.get(_in, key, null)
	v != null
	not is_string(v)
}

malformed_input_problems contains "pcr_matches:not_boolean" if not is_boolean(object.get(_in, "pcr_matches", null))

malformed_input_problems contains "ima_records:not_array" if not is_array(object.get(_in, "ima_records", null))

_records_count := count(_in.ima_records) if {
	is_array(_in.ima_records)
} else := 0

_structural_anomaly := {
	"reason": "malformed_input",
	"problems": sort([p | some p in malformed_input_problems]),
	"reported_anomaly": object.get(_in, "anomaly", null),
} if {
	count(malformed_input_problems) > 0
} else := object.get(_in, "anomaly", null)

# Forensic payload for the Ghost entropy sink. Undefined when allow.
# Always defined when not allow, including malformed input.
# Do not feed this object into f. Do not credit it as KEM entropy.
ghost_node_manifest := {
	"node_uuid": _field("node_uuid"),
	"timestamp_epoch_nonce": _field("epoch_nonce"),
	"pcr_integrity_pass": valid_pcr_replay,
	"nonce_freshness_pass": valid_attestation_nonce,
	"structural_anomaly": _structural_anomaly,
	"execution_violations": runtime_execution_violations,
	"raw_records_count": _records_count,
	"entropy_action": "ABSORB_INTO_GHOST_SINK",
	"h_attack": 0,
} if not allow

# Ledger commit only on allow. Undefined when routed to Ghost.
ledger_commit_manifest := {
	"node_uuid": input.node_uuid,
	"verified_pcr10": input.replayed_pcr10,
	"records_committed": count(input.ima_records),
	"state_root": crypto.sha256(concat(":", [input.node_uuid, input.replayed_pcr10, input.epoch_nonce])),
	"status": "DETERMINISTIC_INVARIANT_PRESERVED",
} if allow
