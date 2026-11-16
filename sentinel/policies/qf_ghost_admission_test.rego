package quantum.admission_test

import rego.v1
import data.quantum.admission

valid_input := {
    "structural": {
        "size_bytes": 512,
        "schema_valid": true,
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "computed_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "anomaly_score": 0.05,
        "contains_injection": false,
    },
    "tls_termination_evidence": {
        "trusted_terminator_attested": true,
        "evidence_source": "trusted_tls_terminator",
        "negotiated_kem": "X25519MLKEM768",
        "mtls_client_verified": true,
        "signature_verified_outside_llm": true,
    },
    "homeostasis": {
        "cpu_percent": 22.5,
        "ram_percent": 48.0,
        "quarantine_used_bytes": 4096,
        "quarantine_max_bytes": 67108864,
    },
    "target_component": "TRUSTED_MESH",
    "triggers_financial_settlement": false,
}

test_valid_input_admits if {
    res := admission.evaluation with input as valid_input
    res.allow == true
    res.verdict == "ADMIT"
    res.route == "TRUSTED_MESH"
    res.quarantine_required == false
    res.pqc_verified == true
    res.structural_valid == true
    count(res.denial_reasons) == 0
}

test_empty_input_fails_closed if {
    res := admission.evaluation with input as {}
    res.allow == false
    res.quarantine_required == true
}

test_classical_x25519_rejected_as_non_pqc if {
    inp := json.patch(valid_input, [
        {"op": "replace", "path": "/tls_termination_evidence/negotiated_kem", "value": "X25519"},
    ])
    res := admission.evaluation with input as inp
    res.allow == false
    res.pqc_verified == false
    "CLASSICAL_X25519_NOT_PQC" in res.denial_reasons
    "PQC_TERMINATION_EVIDENCE_INVALID" in res.denial_reasons
}

test_packet_header_cipher_claim_rejected if {
    inp := json.patch(valid_input, [
        {"op": "replace", "path": "/tls_termination_evidence/evidence_source", "value": "packet_header"},
    ])
    res := admission.evaluation with input as inp
    res.allow == false
    res.pqc_verified == false
    "UNTRUSTED_PACKET_CIPHER_CLAIM" in res.denial_reasons
}

test_oversized_payload_quarantined if {
    inp := json.patch(valid_input, [
        {"op": "replace", "path": "/structural/size_bytes", "value": 1000000},
    ])
    res := admission.evaluation with input as inp
    res.allow == false
    res.verdict == "QUARANTINE"
    res.route == "QF_GHOST_01_QUARANTINE"
    "STRUCTURAL_VALIDATION_FAILED" in res.denial_reasons
}

test_hash_mismatch_quarantined if {
    inp := json.patch(valid_input, [
        {"op": "replace", "path": "/structural/computed_sha256", "value": "0000000000000000000000000000000000000000000000000000000000000000"},
    ])
    res := admission.evaluation with input as inp
    res.allow == false
    res.route == "QF_GHOST_01_QUARANTINE"
}

test_settlement_trigger_always_denied if {
    inp := json.patch(valid_input, [
        {"op": "replace", "path": "/triggers_financial_settlement", "value": true},
    ])
    res := admission.evaluation with input as inp
    res.allow == false
    "SETTLEMENT_OR_TARGET_VIOLATION" in res.denial_reasons
}

test_usdc_settler_target_always_denied if {
    inp := json.patch(valid_input, [
        {"op": "replace", "path": "/target_component", "value": "QuantumFlexUSDCSettler"},
    ])
    res := admission.evaluation with input as inp
    res.allow == false
    "SETTLEMENT_OR_TARGET_VIOLATION" in res.denial_reasons
}

test_quarantine_capacity_exceeded_denies if {
    inp := json.patch(valid_input, [
        {"op": "replace", "path": "/structural/schema_valid", "value": false},
        {"op": "replace", "path": "/homeostasis/quarantine_used_bytes", "value": 67108864},
    ])
    res := admission.evaluation with input as inp
    res.allow == false
    res.verdict == "DENY_CAPACITY_EXCEEDED"
    "HOMEOSTASIS_OR_CAPACITY_BREACH" in res.denial_reasons
}

test_controlled_recovery_requires_explicit_auth_and_fresh_validation if {
    inp := json.patch(valid_input, [
        {"op": "add", "path": "/recovery", "value": {
            "explicit_authorization": true,
            "authorizer_id": "rahshaun_chambers",
            "signature_verified_outside_llm": true,
            "fresh_validation_passed": true,
            "re_evaluated_opa_allow": true,
            "target_component": "TRUSTED_MESH",
            "triggers_financial_settlement": false,
        }},
    ])
    res := admission.evaluation with input as inp
    res.recovery_authorized == true
}

test_controlled_recovery_denies_without_fresh_validation if {
    inp := json.patch(valid_input, [
        {"op": "add", "path": "/recovery", "value": {
            "explicit_authorization": true,
            "authorizer_id": "rahshaun_chambers",
            "signature_verified_outside_llm": true,
            "fresh_validation_passed": false,
            "re_evaluated_opa_allow": true,
            "target_component": "TRUSTED_MESH",
            "triggers_financial_settlement": false,
        }},
    ])
    res := admission.evaluation with input as inp
    res.recovery_authorized == false
}
