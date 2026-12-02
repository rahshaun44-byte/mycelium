package quantumflex.qpu_provenance_test

import data.quantumflex.qpu_provenance
import rego.v1

valid_kingston_pulse := {
	"kind": "qpu.provenance",
	"principal": "reader-service-id",
	"credited_entropy_bits": 0,
	"job_id": "dbl33e56p51s73cnltvg",
	"backend": "ibm_kingston",
	"job_status": "DONE",
	"measurement_digest": "e11c0805011cee51b7057c5a5fa78851653dde6553cc494678cb92bc99a79c0b",
	"receipt_sha256": "ba993844a0d2692d6c0957a5042b8a5b02ec693b519777cd0614e2a95a5235c7",
	"isa_circuit_sha256": ["aec1b60c5812dca11d4ea9dc716266edbf5ccd3a7c8cfff25a51084ebdfc6795"],
	"ghz_fidelity_bps": 9355,
	"ucb_bps": -4174,
}

valid_fez_pulse := {
	"kind": "qpu.provenance",
	"principal": "reader-service-id",
	"credited_entropy_bits": 0,
	"job_id": "db8r00tckpjs73b1i2b0",
	"backend": "ibm_fez",
	"job_status": "DONE",
	"measurement_digest": "4f5a08825d9c82fc47001eda9798f9f0fbbc819d8f32f1ca4c5d831993021527",
	"receipt_sha256": "33b60bf8fcc62435de69c893a60284f4d52c89b55474b8abcca0d662072dc6c8",
	"isa_circuit_sha256": ["80664a4c02309fc876b10e7df622149d780cdaa0742d7b2fc9b498572d4bf9da"],
	"ghz_fidelity_bps": null,
	"ucb_bps": null,
}

test_allow_valid_kingston_pulse if {
	qpu_provenance.allow with input as valid_kingston_pulse
}

test_allow_valid_fez_pulse_with_null_metrics if {
	qpu_provenance.allow with input as valid_fez_pulse
}

test_deny_unlisted_backend if {
	not qpu_provenance.allow with input as object.union(valid_kingston_pulse, {"backend": "ibm_unknown"})
}

test_deny_malformed_measurement_digest if {
	not qpu_provenance.allow with input as object.union(valid_kingston_pulse, {"measurement_digest": "deadbeef"})
}

test_deny_empty_isa_hashes if {
	not qpu_provenance.allow with input as object.union(valid_kingston_pulse, {"isa_circuit_sha256": []})
}

test_deny_out_of_range_fidelity_bps if {
	not qpu_provenance.allow with input as object.union(valid_kingston_pulse, {"ghz_fidelity_bps": 10001})
}

test_deny_out_of_range_ucb_bps if {
	not qpu_provenance.allow with input as object.union(valid_kingston_pulse, {"ucb_bps": -10001})
}

test_deny_nonzero_entropy_credit if {
	not qpu_provenance.allow with input as object.union(valid_kingston_pulse, {"credited_entropy_bits": 1})
}

test_deny_wrong_principal if {
	not qpu_provenance.allow with input as object.union(valid_kingston_pulse, {"principal": "owner-personal-key"})
}

test_deny_raw_counts_present if {
	not qpu_provenance.allow with input as object.union(valid_kingston_pulse, {"counts": {"ghz_zzz": [1, 2]}})
}

test_deny_seed_field_present if {
	not qpu_provenance.allow with input as object.union(valid_kingston_pulse, {"seed": "leaked"})
}
