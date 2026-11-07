//! QuantumFlex Mobile Sentinel — Subsystem 3: Mesh Engine
//!
//! Mesh communication validation, freshness checks, and ledger-tip synchronization.
//! Enforces:
//! - Freshness window: |current_epoch - timestamp| <= max_skew (default 60s). Stale -> Unknown.
//! - Authenticated ledger tip verification: Signed canonical block tip from Yoga.
//! - Missing or unreachable workstation response -> Unknown.

use crate::identity::verify_ed25519_signature;
use crate::policy::InvariantDecision;

pub const DEFAULT_MAX_SKEW_SECONDS: u64 = 60;

/// Verifies a signed ledger tip frame from Yoga workstation.
///
/// Gates:
/// 1. Missing / Unreachable check: If message or signature is empty -> Unknown (3).
/// 2. Freshness Gate: If |current_epoch - tip_timestamp| > max_skew -> Unknown (3).
/// 3. Cryptographic Signature Gate:
///    - Valid signature -> Allow (1)
///    - Corrupted / invalid signature -> Deny (2)
///    - Malformed payload / hex -> Unknown (3)
pub fn verify_ledger_tip(
    current_epoch: u64,
    tip_timestamp: u64,
    canonical_message: &[u8],
    signature_hex: &str,
    public_key_hex: &str,
    max_skew_seconds: u64,
) -> InvariantDecision {
    if canonical_message.is_empty() || signature_hex.is_empty() || public_key_hex.is_empty() {
        return InvariantDecision::Unknown;
    }

    // Freshness check: fail-closed to Unknown if stale or from the future beyond skew
    let skew = if current_epoch >= tip_timestamp {
        current_epoch - tip_timestamp
    } else {
        tip_timestamp - current_epoch
    };

    if skew > max_skew_seconds {
        return InvariantDecision::Unknown;
    }

    // Cryptographic verification
    verify_ed25519_signature(public_key_hex, canonical_message, signature_hex)
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{Signer, SigningKey};

    #[test]
    fn test_ledger_tip_verification_fresh_and_valid() {
        let signing_key = SigningKey::from_bytes(&[7u8; 32]);
        let pubkey_hex = hex::encode(signing_key.verifying_key().to_bytes());
        let msg = b"QF-LEDGER-TIP-v1\nID:2\nTIMESTAMP:1000\nPREV_HASH:00\nCURRENT_HASH:ff";
        let sig = signing_key.sign(msg);
        let sig_hex = hex::encode(sig.to_bytes());

        // Fresh and valid -> Allow
        assert_eq!(
            verify_ledger_tip(1020, 1000, msg, &sig_hex, &pubkey_hex, 60),
            InvariantDecision::Allow
        );

        // Stale timestamp (> 60s skew) -> Unknown
        assert_eq!(
            verify_ledger_tip(1100, 1000, msg, &sig_hex, &pubkey_hex, 60),
            InvariantDecision::Unknown
        );

        // Tampered signature -> Deny
        let mut bad_sig = sig.to_bytes();
        bad_sig[0] ^= 0x55;
        assert_eq!(
            verify_ledger_tip(1020, 1000, msg, &hex::encode(bad_sig), &pubkey_hex, 60),
            InvariantDecision::Deny
        );

        // Missing message -> Unknown
        assert_eq!(
            verify_ledger_tip(1020, 1000, b"", &sig_hex, &pubkey_hex, 60),
            InvariantDecision::Unknown
        );
    }
}

