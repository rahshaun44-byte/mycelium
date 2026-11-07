pub mod policy;
pub mod identity;
pub mod mesh;
pub mod audit;

use std::ffi::{c_char, CString};
use jni::JNIEnv;
use jni::objects::{JClass, JString};
use jni::sys::{jboolean, jint, jlong, jstring};
use policy::InvariantDecision;

// =========================================================================
// Native C ABI Exports
// =========================================================================

#[no_mangle]
pub extern "C" fn qflex_evaluate_solvency(
    resources: u64,
    obligations: u64,
    measurement_valid: bool,
) -> i32 {
    policy::evaluate_solvency(resources, obligations, measurement_valid).to_code()
}

#[no_mangle]
pub extern "C" fn qflex_version() -> *mut c_char {
    CString::new("QuantumFlex Mobile Sentinel v0.3.0 (Autonomous Node Integrity)")
        .unwrap()
        .into_raw()
}

// =========================================================================
// JNI Exports for com.quantumflex.sentinel.NativeBridge
// =========================================================================

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_initialize(
    _env: JNIEnv,
    _class: JClass,
) -> jboolean {
    1 // JNI_TRUE
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_getVersion(
    env: JNIEnv,
    _class: JClass,
) -> jstring {
    let output = env.new_string("QuantumFlex Mobile Sentinel v0.3.0 [Autonomous Node Integrity]");
    match output {
        Ok(s) => s.into_raw(),
        Err(_) => std::ptr::null_mut(),
    }
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_evaluateSolvency(
    _env: JNIEnv,
    _class: JClass,
    resources: jlong,
    obligations: jlong,
    measurement_valid: jboolean,
) -> jint {
    if resources < 0 || obligations < 0 || measurement_valid == 0 {
        return InvariantDecision::Unknown.to_code();
    }

    let decision = policy::evaluate_solvency(resources as u64, obligations as u64, true);
    decision.to_code()
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_verifySignature(
    mut env: JNIEnv,
    _class: JClass,
    public_key_hex: JString,
    message: JString,
    signature_hex: JString,
) -> jint {
    let pub_key: String = match env.get_string(&public_key_hex) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let msg: String = match env.get_string(&message) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let sig: String = match env.get_string(&signature_hex) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };

    identity::verify_ed25519_signature(&pub_key, msg.as_bytes(), &sig).to_code()
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_verifyLedgerTip(
    mut env: JNIEnv,
    _class: JClass,
    current_epoch: jlong,
    tip_timestamp: jlong,
    canonical_message: JString,
    signature_hex: JString,
    public_key_hex: JString,
    max_skew_seconds: jlong,
) -> jint {
    if current_epoch < 0 || tip_timestamp < 0 || max_skew_seconds < 0 {
        return InvariantDecision::Unknown.to_code();
    }

    let msg: String = match env.get_string(&canonical_message) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let sig: String = match env.get_string(&signature_hex) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let pub_key: String = match env.get_string(&public_key_hex) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };

    mesh::verify_ledger_tip(
        current_epoch as u64,
        tip_timestamp as u64,
        msg.as_bytes(),
        &sig,
        &pub_key,
        max_skew_seconds as u64,
    )
    .to_code()
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_verifyCommandAuthorization(
    mut env: JNIEnv,
    _class: JClass,
    current_epoch: jlong,
    expires_at: jlong,
    canonical_command: JString,
    signature_hex: JString,
    public_key_hex: JString,
) -> jint {
    if current_epoch < 0 || expires_at < 0 {
        return InvariantDecision::Unknown.to_code();
    }

    let msg: String = match env.get_string(&canonical_command) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let sig: String = match env.get_string(&signature_hex) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let pub_key: String = match env.get_string(&public_key_hex) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };

    if msg.is_empty() || sig.is_empty() || pub_key.is_empty() {
        return InvariantDecision::Unknown.to_code();
    }

    // Expiration check: if current time past expiration -> Deny
    if current_epoch as u64 > expires_at as u64 {
        return InvariantDecision::Deny.to_code();
    }

    identity::verify_ed25519_signature(&pub_key, msg.as_bytes(), &sig).to_code()
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_computeAuditHash(
    mut env: JNIEnv,
    _class: JClass,
    prev_hash: JString,
    sequence: jlong,
    timestamp: jlong,
    event_type: JString,
    decision_code: jint,
) -> jstring {
    let prev: String = match env.get_string(&prev_hash) {
        Ok(s) => s.into(),
        Err(_) => audit::GENESIS_HASH.to_string(),
    };
    let ev: String = match env.get_string(&event_type) {
        Ok(s) => s.into(),
        Err(_) => "UNKNOWN".to_string(),
    };
    let decision = InvariantDecision::from_code(decision_code);
    let hash = audit::AuditEntry::compute_hash(
        &prev,
        sequence as u64,
        timestamp as u64,
        &ev,
        decision,
    );

    match env.new_string(&hash) {
        Ok(s) => s.into_raw(),
        Err(_) => std::ptr::null_mut(),
    }
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_verifyAuditEntry(
    mut env: JNIEnv,
    _class: JClass,
    prev_hash: JString,
    sequence: jlong,
    timestamp: jlong,
    event_type: JString,
    decision_code: jint,
    current_hash: JString,
) -> jboolean {
    let prev: String = match env.get_string(&prev_hash) {
        Ok(s) => s.into(),
        Err(_) => return 0,
    };
    let ev: String = match env.get_string(&event_type) {
        Ok(s) => s.into(),
        Err(_) => return 0,
    };
    let cur: String = match env.get_string(&current_hash) {
        Ok(s) => s.into(),
        Err(_) => return 0,
    };
    let decision = InvariantDecision::from_code(decision_code);
    let computed = audit::AuditEntry::compute_hash(
        &prev,
        sequence as u64,
        timestamp as u64,
        &ev,
        decision,
    );

    if computed == cur {
        1
    } else {
        0
    }
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_verifyBoundTicket(
    mut env: JNIEnv,
    _class: JClass,
    expected_node_id: JString,
    expected_session_id: JString,
    expected_op: JString,
    canonical_ticket: JString,
    _issued_epoch: jlong,
    expires_epoch: jlong,
    current_epoch: jlong,
    elapsed_ms: jlong,
    max_duration_ms: jlong,
    signature_hex: JString,
    public_key_hex: JString,
) -> jint {
    let exp_node: String = match env.get_string(&expected_node_id) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let exp_sess: String = match env.get_string(&expected_session_id) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let exp_op: String = match env.get_string(&expected_op) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let ticket: String = match env.get_string(&canonical_ticket) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let sig: String = match env.get_string(&signature_hex) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };
    let pub_key: String = match env.get_string(&public_key_hex) {
        Ok(s) => s.into(),
        Err(_) => return InvariantDecision::Unknown.to_code(),
    };

    if ticket.is_empty() || sig.is_empty() || pub_key.is_empty() {
        return InvariantDecision::Unknown.to_code();
    }

    // Monotonic clock deadline check
    if elapsed_ms > max_duration_ms {
        return InvariantDecision::Deny.to_code();
    }

    // Wall-clock expiration check
    if current_epoch > expires_epoch {
        return InvariantDecision::Deny.to_code();
    }

    // Ticket semantic binding checks
    if !ticket.contains(&format!("NODE_ID:{}", exp_node)) {
        return InvariantDecision::Deny.to_code();
    }
    if !ticket.contains(&format!("SESSION:{}", exp_sess)) {
        return InvariantDecision::Deny.to_code();
    }
    if !ticket.contains(&format!("OP:{}", exp_op)) {
        return InvariantDecision::Deny.to_code();
    }

    // Cryptographic signature check
    identity::verify_ed25519_signature(&pub_key, ticket.as_bytes(), &sig).to_code()
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_recordAuditEvent(
    mut env: JNIEnv,
    _class: JClass,
    timestamp: jlong,
    event_type: JString,
    decision_code: jint,
) -> jstring {
    let ev: String = match env.get_string(&event_type) {
        Ok(s) => s.into(),
        Err(_) => "UNKNOWN_EVENT".to_string(),
    };
    let decision = InvariantDecision::from_code(decision_code);
    let entry = audit::record_audit_event(timestamp as u64, &ev, decision);

    match env.new_string(&entry.current_hash) {
        Ok(s) => s.into_raw(),
        Err(_) => std::ptr::null_mut(),
    }
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_verifyAuditIntegrity(
    _env: JNIEnv,
    _class: JClass,
) -> jboolean {
    if audit::verify_global_audit_integrity() {
        1
    } else {
        0
    }
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_getAuditSummary(
    env: JNIEnv,
    _class: JClass,
) -> jstring {
    let (count, tip_hash) = audit::get_audit_summary();
    let summary = format!("count={};tip_hash={}", count, tip_hash);
    match env.new_string(&summary) {
        Ok(s) => s.into_raw(),
        Err(_) => std::ptr::null_mut(),
    }
}

#[no_mangle]
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_shutdown(
    _env: JNIEnv,
    _class: JClass,
) {
    // Graceful release of native background resources
}
