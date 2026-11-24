package quantumflex.telemetry.gatekeeper_test

import data.quantumflex.telemetry.gatekeeper as gk
import rego.v1

golden := {
	"/usr/lib/systemd/systemd": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
	"/usr/bin/quantumflex-relay": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
}

nonces := {"node-a": "6e6f6e63652d31"}

clean_input := {
	"node_uuid": "node-a",
	"epoch_nonce": "6e6f6e63652d31",
	"replayed_pcr10": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
	"expected_pcr10": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
	"pcr_matches": true,
	"ima_records": [
		{
			"file_path": "/usr/lib/systemd/systemd",
			"file_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
			"algorithm": "sha256",
		},
		{
			"file_path": "/usr/bin/quantumflex-relay",
			"file_hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
			"algorithm": "sha256",
		},
	],
}

test_allow_clean_invariant if {
	gk.allow with input as clean_input with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	not gk.route_to_ghost with input as clean_input with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	gk.ledger_commit_manifest.status == "DETERMINISTIC_INVARIANT_PRESERVED" with input as clean_input with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	not gk.ghost_node_manifest with input as clean_input with data.golden_manifest as golden with data.active_epoch_nonces as nonces
}

test_pcr_mismatch_routes_to_ghost if {
	inp := object.union(clean_input, {"pcr_matches": false, "expected_pcr10": "ff"})
	not gk.allow with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	gk.route_to_ghost with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	gk.ghost_node_manifest.entropy_action == "ABSORB_INTO_GHOST_SINK" with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	gk.ghost_node_manifest.h_attack == 0 with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	not gk.ledger_commit_manifest with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
}

test_anomaly_blocks_allow if {
	inp := object.union(clean_input, {"anomaly": {"reason": "hash chain broken"}})
	not gk.allow with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	gk.route_to_ghost with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
}

test_stale_nonce_is_ghost if {
	inp := object.union(clean_input, {"epoch_nonce": "deadbeef"})
	not gk.allow with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
}

test_hash_mismatch_against_golden if {
	inp := json.patch(clean_input, [{
		"op": "replace",
		"path": "/ima_records/1/file_hash",
		"value": "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
	}])
	not gk.allow with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	count(gk.runtime_execution_violations) == 1 with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
}

test_unregistered_binary if {
	inp := json.patch(clean_input, [{
		"op": "add",
		"path": "/ima_records/-",
		"value": {
			"file_path": "/tmp/evil",
			"file_hash": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
			"algorithm": "sha256",
		},
	}])
	not gk.allow with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	gk.route_to_ghost with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
}

test_missing_nonce_table_fail_closed if {
	not gk.allow with input as clean_input with data.golden_manifest as golden with data.active_epoch_nonces as {}
}

# ------------------------------------------------------------------------------
# Malformed input: must route to Ghost AND carry a forensic manifest the
# dispatcher can deserialize (strings for ids, usize count, array of violations).
# Before 2026-11-24 the manifest was undefined here, so the dispatcher raised
# "missing manifest" and the evidence was dropped.
# ------------------------------------------------------------------------------

assert_malformed_manifest(inp) if {
	not gk.allow with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	gk.route_to_ghost with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	m := gk.ghost_node_manifest with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	is_string(m.node_uuid)
	is_string(m.timestamp_epoch_nonce)
	is_array(m.execution_violations)
	is_number(m.raw_records_count)
	m.entropy_action == "ABSORB_INTO_GHOST_SINK"
	m.h_attack == 0
	m.structural_anomaly.reason == "malformed_input"
	count(m.structural_anomaly.problems) > 0
}

test_empty_input_keeps_evidence if {
	assert_malformed_manifest({})
	m := gk.ghost_node_manifest with input as {} with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	m.node_uuid == "<missing>"
	m.raw_records_count == 0

	# Exact list: a missing field is "missing", never also "not_string".
	m.structural_anomaly.problems == [
		"epoch_nonce:missing",
		"expected_pcr10:missing",
		"ima_records:not_array",
		"node_uuid:missing",
		"pcr_matches:not_boolean",
		"replayed_pcr10:missing",
	]
}

test_wrong_types_keep_evidence if {
	inp := {"pcr_matches": "yes", "ima_records": "x", "node_uuid": 7}
	assert_malformed_manifest(inp)
	m := gk.ghost_node_manifest with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	m.node_uuid == "<invalid:number>"
	"pcr_matches:not_boolean" in m.structural_anomaly.problems
	"ima_records:not_array" in m.structural_anomaly.problems
}

test_non_object_input_keeps_evidence if {
	assert_malformed_manifest("garbage")
	assert_malformed_manifest([1, 2, 3])
}

test_malformed_keeps_reported_anomaly if {
	inp := {"anomaly": {"reason": "hash chain broken"}}
	m := gk.ghost_node_manifest with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	m.structural_anomaly.reported_anomaly == {"reason": "hash chain broken"}
}

test_well_formed_anomaly_unchanged if {
	inp := object.union(clean_input, {"anomaly": {"reason": "hash chain broken"}})
	m := gk.ghost_node_manifest with input as inp with data.golden_manifest as golden with data.active_epoch_nonces as nonces
	m.structural_anomaly == {"reason": "hash chain broken"}
	m.node_uuid == "node-a"
	m.raw_records_count == 2
}
