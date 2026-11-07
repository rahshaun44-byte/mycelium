//! QuantumFlex Mobile Sentinel — Subsystem 2: Identity Engine
//!
//! Cryptographic signature verification and device identity authentication.
//! Verifies Ed25519 signatures from Yoga workstation and validates peer identity.

use crate::policy::InvariantDecision;
use ed25519_dalek::{Signature, Verifier, VerifyingKey};

pub const PINNED_YOGA_PUBKEY_HEX: &str =
    "c7ec40ec8dcbdba8ee9959451cef938a8ceca16e75621587d3e5077a73073265";

/// Verifies an Ed25519 signature over message bytes against a public key hex.
/// Returns:
/// - InvariantDecision::Allow (1) if signature is cryptographically valid.
/// - InvariantDecision::Deny (2) if signature is invalid / tampered.
/// - InvariantDecision::Unknown (3) if inputs are malformed (bad hex, wrong length).
pub fn verify_ed25519_signature(
    public_key_hex: &str,
    message: &[u8],
    signature_hex: &str,
) -> InvariantDecision {
    if message.is_empty() {
        return InvariantDecision::Unknown;
    }

    let pubkey_bytes = match hex::decode(public_key_hex.trim()) {
        Ok(b) if b.len() == 32 => b,
        _ => return InvariantDecision::Unknown,
    };

    let sig_bytes = match hex::decode(signature_hex.trim()) {
        Ok(b) if b.len() == 64 => b,
        _ => return InvariantDecision::Unknown,
    };

    let verifying_key = match VerifyingKey::from_bytes(pubkey_bytes.as_slice().try_into().unwrap()) {
        Ok(vk) => vk,
        Err(_) => return InvariantDecision::Unknown,
    };

    let signature = match Signature::from_bytes(sig_bytes.as_slice().try_into().unwrap()) {
        sig => sig,
    };

    match verifying_key.verify(message, &signature) {
        Ok(()) => InvariantDecision::Allow,
        Err(_) => InvariantDecision::Deny,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::SigningKey;

    #[test]
    fn test_signature_verification_allow_and_deny() {
        let signing_key = SigningKey::from_bytes(&[42u8; 32]);
        let pubkey_hex = hex::encode(signing_key.verifying_key().to_bytes());
        let message = b"QF-TEST-MESSAGE";
        use ed25519_dalek::Signer;
        let signature = signing_key.sign(message);
        let sig_hex = hex::encode(signature.to_bytes());

        // Valid signature -> Allow
        assert_eq!(
            verify_ed25519_signature(&pubkey_hex, message, &sig_hex),
            InvariantDecision::Allow
        );

        // Tampered signature -> Deny
        let mut tampered_bytes = signature.to_bytes();
        tampered_bytes[0] ^= 0xFF;
        let tampered_hex = hex::encode(tampered_bytes);
        assert_eq!(
            verify_ed25519_signature(&pubkey_hex, message, &tampered_hex),
            InvariantDecision::Deny
        );

        // Malformed inputs -> Unknown
        assert_eq!(
            verify_ed25519_signature("invalid_hex", message, &sig_hex),
            InvariantDecision::Unknown
        );
        assert_eq!(
            verify_ed25519_signature(&pubkey_hex, b"", &sig_hex),
            InvariantDecision::Unknown
        );
    }
}

