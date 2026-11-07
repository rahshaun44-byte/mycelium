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
    CString::new("QuantumFlex Mobile Sentinel v0.2.0 (ARM64 Mesh Node)")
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
    let output = env.new_string("QuantumFlex Mobile Sentinel v0.2.0 [Mesh Engine]");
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

    policy::evaluate_solvency(resources as u64, obligations as u64, true).to_code()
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
pub extern "system" fn Java_com_quantumflex_sentinel_NativeBridge_shutdown(
    _env: JNIEnv,
    _class: JClass,
) {
    // Graceful release of native background resources
}
