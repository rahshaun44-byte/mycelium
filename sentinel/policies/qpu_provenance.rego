package quantumflex.qpu_provenance

import rego.v1

# Deterministic, input-only schema validation for `qpu.provenance` telemetry pulses (W2).
# Hard invariant: no measured, random, or ambient value may widen thresholds or grant authority.
# Credited entropy from any QPU source is strictly 0.

default allow := false

allowed_backends := {
	"ibm_kingston",
	"ibm_marrakesh",
	"ibm_fez",
}

hex64_pattern := "^[0-9a-f]{64}$"

forbidden_keys := {
	"counts",
	"pubs",
	"seed",
	"apikey",
	"api_key",
	"token",
}

has_forbidden_key if {
	some k in forbidden_keys
	input[k] != null
}

valid_hex64(s) if {
	is_string(s)
	regex.match(hex64_pattern, s)
}

valid_isa_hashes if {
	is_array(input.isa_circuit_sha256)
	count(input.isa_circuit_sha256) > 0
	every h in input.isa_circuit_sha256 {
		valid_hex64(h)
	}
}

valid_ghz_fidelity_bps if {
	not "ghz_fidelity_bps" in object.keys(input)
}

valid_ghz_fidelity_bps if {
	input.ghz_fidelity_bps == null
}

valid_ghz_fidelity_bps if {
	is_number(input.ghz_fidelity_bps)
	round(input.ghz_fidelity_bps) == input.ghz_fidelity_bps
	input.ghz_fidelity_bps >= 0
	input.ghz_fidelity_bps <= 10000
}

valid_ucb_bps if {
	not "ucb_bps" in object.keys(input)
}

valid_ucb_bps if {
	input.ucb_bps == null
}

valid_ucb_bps if {
	is_number(input.ucb_bps)
	round(input.ucb_bps) == input.ucb_bps
	input.ucb_bps >= -10000
	input.ucb_bps <= 10000
}

valid_entropy_credit if {
	not "credited_entropy_bits" in object.keys(input)
}

valid_entropy_credit if {
	input.credited_entropy_bits == 0
}

allow if {
	not has_forbidden_key
	input.kind == "qpu.provenance"
	input.principal == "reader-service-id"
	input.backend in allowed_backends
	input.job_status == "DONE"
	is_string(input.job_id)
	count(trim_space(input.job_id)) > 0
	valid_hex64(input.measurement_digest)
	valid_hex64(input.receipt_sha256)
	valid_isa_hashes
	valid_ghz_fidelity_bps
	valid_ucb_bps
	valid_entropy_credit
}
