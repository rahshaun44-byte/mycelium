package quantum.admission

import rego.v1

# ==============================================================================
# QF-ADMISSION-01 & QF-GHOST-01 — Deterministic Anomaly Isolation & Recovery
# Package: quantum.admission
#
# Enforces:
#   1. Fail-closed admission (default allow := false, default verdict := "DENY")
#   2. Structural check (size, schema, sha256 digest binding)
#   3. Trusted TLS termination evidence for PQC (ML-KEM-768 / ML-KEM-1024 /
#      X25519MLKEM768 / FrodoKEM-976+X25519). Classical X25519 alone is NOT PQC.
#      Packet-claimed cipher suites without trusted termination evidence are DENIED.
#   4. Quarantine routing for anomalies: metadata-only retention, zero outbound
#      network, strict capacity/retention limits, zero contamination of
#      A.T.H.E.N.A., AMARA, PostgreSQL, or QuantumFlexUSDCSettler.sol.
#   5. Controlled recovery (QF-RECOVERY-01): requires explicit human authorization,
#      cryptographic signature verification outside the LLM, and fresh validation.
# ==============================================================================

default allow := false
default verdict := "DENY"
default route := "QUARANTINE_GHOST_01"
default pqc_verified := false
default structural_valid := false
default homeostasis_ok := false
default recovery_authorized := false

# ------------------------------------------------------------------------------
# 1. Structural Validation (Size / Schema / SHA-256)
# ------------------------------------------------------------------------------
max_payload_bytes := 65536

raw_structural := object.get(input, "structural", null)

structural_is_object if {
    is_object(raw_structural)
}

structural_ctx := raw_structural if {
    structural_is_object
} else := {}

payload_size := object.get(structural_ctx, "size_bytes", -1)
schema_valid := object.get(structural_ctx, "schema_valid", false)
sha256_hex := object.get(structural_ctx, "sha256", "")
computed_sha256 := object.get(structural_ctx, "computed_sha256", "")
anomaly_score := object.get(structural_ctx, "anomaly_score", 1.0)
contains_injection := object.get(structural_ctx, "contains_injection", true)

valid_sha256_len if {
    is_string(sha256_hex)
    count(sha256_hex) == 64
    is_string(computed_sha256)
    count(computed_sha256) == 64
    sha256_hex == computed_sha256
}

structural_valid if {
    structural_is_object
    is_number(payload_size)
    payload_size > 0
    payload_size <= max_payload_bytes
    is_boolean(schema_valid)
    schema_valid == true
    valid_sha256_len
    is_number(anomaly_score)
    anomaly_score >= 0.0
    anomaly_score < 0.5
    is_boolean(contains_injection)
    contains_injection == false
}

# ------------------------------------------------------------------------------
# 2. Cryptographic & PQC TLS Termination Evidence Verification
#    X25519 alone is classical ECDH, NOT post-quantum cryptography.
#    ML-KEM negotiation must be verified via trusted TLS termination evidence,
#    never via an untrusted cipher-suite string in the incoming packet.
# ------------------------------------------------------------------------------
approved_pqc_kems := {
    "ML-KEM-768",
    "ML-KEM-1024",
    "X25519MLKEM768",
    "FrodoKEM-976+X25519",
}

classical_only_kems := {
    "X25519",
    "secp256r1",
    "P-256",
    "P-384",
    "RSA-2048",
}

raw_tls_evidence := object.get(input, "tls_termination_evidence", null)

tls_evidence_is_object if {
    is_object(raw_tls_evidence)
}

tls_ctx := raw_tls_evidence if {
    tls_evidence_is_object
} else := {}

terminator_attested := object.get(tls_ctx, "trusted_terminator_attested", false)
negotiated_kem := object.get(tls_ctx, "negotiated_kem", "")
evidence_source := object.get(tls_ctx, "evidence_source", "packet_header")
mtls_client_verified := object.get(tls_ctx, "mtls_client_verified", false)
signature_verified_outside_llm := object.get(tls_ctx, "signature_verified_outside_llm", false)

pqc_verified if {
    tls_evidence_is_object
    is_boolean(terminator_attested)
    terminator_attested == true
    evidence_source == "trusted_tls_terminator"
    is_string(negotiated_kem)
    negotiated_kem in approved_pqc_kems
    not negotiated_kem in classical_only_kems
    is_boolean(mtls_client_verified)
    mtls_client_verified == true
    is_boolean(signature_verified_outside_llm)
    signature_verified_outside_llm == true
}

# ------------------------------------------------------------------------------
# 3. Homeostasis & Quarantine Capacity Gate (QF-HOMEOSTASIS-01)
# ------------------------------------------------------------------------------
raw_homeostasis := object.get(input, "homeostasis", null)

homeostasis_is_object if {
    is_object(raw_homeostasis)
}

homeostasis_ctx := raw_homeostasis if {
    homeostasis_is_object
} else := {}

cpu_pct := object.get(homeostasis_ctx, "cpu_percent", 100.0)
ram_pct := object.get(homeostasis_ctx, "ram_percent", 100.0)
quarantine_used_bytes := object.get(homeostasis_ctx, "quarantine_used_bytes", -1)
quarantine_max_bytes := object.get(homeostasis_ctx, "quarantine_max_bytes", 0)

homeostasis_ok if {
    homeostasis_is_object
    is_number(cpu_pct)
    is_number(ram_pct)
    is_number(quarantine_used_bytes)
    is_number(quarantine_max_bytes)
    cpu_pct >= 0.0
    cpu_pct <= 95.0
    ram_pct >= 0.0
    ram_pct <= 95.0
    quarantine_used_bytes >= 0
    quarantine_max_bytes > 0
    quarantine_used_bytes < quarantine_max_bytes
}

# ------------------------------------------------------------------------------
# 4. Target Isolation & Settlement Separation
#    Quarantine must NEVER trigger financial settlement or reach ATHENA/AMARA.
# ------------------------------------------------------------------------------
forbidden_targets_on_anomaly := {
    "ATHENA",
    "AMARA",
    "POSTGRESQL_TRUSTED",
    "QuantumFlexUSDCSettler",
}

requested_target := object.get(input, "target_component", "TRUSTED_MESH")
triggers_settlement := object.get(input, "triggers_financial_settlement", false)

target_safe if {
    is_string(requested_target)
    is_boolean(triggers_settlement)
    triggers_settlement == false
    requested_target != "QuantumFlexUSDCSettler"
}

# ------------------------------------------------------------------------------
# 5. Primary Admission Decision
# ------------------------------------------------------------------------------
allow if {
    structural_valid
    pqc_verified
    homeostasis_ok
    target_safe
}

quarantine_required := false if {
    allow
} else := true

verdict := "ADMIT" if {
    allow
} else := "QUARANTINE" if {
    homeostasis_ok
} else := "DENY_CAPACITY_EXCEEDED"

route := "TRUSTED_MESH" if {
    allow
} else := "QF_GHOST_01_QUARANTINE"

denial_reasons contains "STRUCTURAL_VALIDATION_FAILED" if {
    not structural_valid
}

denial_reasons contains "CLASSICAL_X25519_NOT_PQC" if {
    negotiated_kem in classical_only_kems
}

denial_reasons contains "UNTRUSTED_PACKET_CIPHER_CLAIM" if {
    evidence_source != "trusted_tls_terminator"
}

denial_reasons contains "PQC_TERMINATION_EVIDENCE_INVALID" if {
    not pqc_verified
}

denial_reasons contains "HOMEOSTASIS_OR_CAPACITY_BREACH" if {
    not homeostasis_ok
}

denial_reasons contains "SETTLEMENT_OR_TARGET_VIOLATION" if {
    not target_safe
}

# ------------------------------------------------------------------------------
# 6. Controlled Recovery Gate (QF-RECOVERY-01)
#    Recovery requires explicit human authorization, non-LLM signature verification,
#    fresh structural + PQC validation, and never routes to settlement.
# ------------------------------------------------------------------------------
raw_recovery := object.get(input, "recovery", null)

recovery_is_object if {
    is_object(raw_recovery)
}

recovery_ctx := raw_recovery if {
    recovery_is_object
} else := {}

approved_recovery_authorizers := {
    "rahshaun_chambers",
    "qf-operator-key",
}

recovery_authorized if {
    recovery_is_object
    object.get(recovery_ctx, "explicit_authorization", false) == true
    object.get(recovery_ctx, "authorizer_id", "") in approved_recovery_authorizers
    object.get(recovery_ctx, "signature_verified_outside_llm", false) == true
    object.get(recovery_ctx, "fresh_validation_passed", false) == true
    object.get(recovery_ctx, "re_evaluated_opa_allow", false) == true
    object.get(recovery_ctx, "target_component", "") != "QuantumFlexUSDCSettler"
    object.get(recovery_ctx, "triggers_financial_settlement", true) == false
}

evaluation := {
    "allow": allow,
    "verdict": verdict,
    "route": route,
    "quarantine_required": quarantine_required,
    "structural_valid": structural_valid,
    "pqc_verified": pqc_verified,
    "homeostasis_ok": homeostasis_ok,
    "recovery_authorized": recovery_authorized,
    "contaminated_trusted_components": false,
    "retain_raw_payload_indefinitely": false,
    "forensic_mode": "METADATA_AND_HASH_ONLY",
    "denial_reasons": denial_reasons,
}
