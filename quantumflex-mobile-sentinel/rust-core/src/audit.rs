//! QuantumFlex Mobile Sentinel — Local Audit Hash Chain
//!
//! Provides tamper-evident, append-only cryptographic hash chaining for all
//! local node invariant decisions (ALLOW, DENY, UNKNOWN).
//!
//! Hash chaining rule:
//! current_hash = SHA-256(prev_hash || sequence || timestamp || event_type || decision_code)

use crate::policy::InvariantDecision;
use sha2::{Digest, Sha256};
use std::sync::Mutex;

pub const GENESIS_HASH: &str = "0000000000000000000000000000000000000000000000000000000000000000";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AuditEntry {
    pub sequence: u64,
    pub timestamp: u64,
    pub event_type: String,
    pub decision: InvariantDecision,
    pub prev_hash: String,
    pub current_hash: String,
}

impl AuditEntry {
    pub fn compute_hash(
        prev_hash: &str,
        sequence: u64,
        timestamp: u64,
        event_type: &str,
        decision: InvariantDecision,
    ) -> String {
        let mut hasher = Sha256::new();
        hasher.update(prev_hash.as_bytes());
        hasher.update(sequence.to_be_bytes());
        hasher.update(timestamp.to_be_bytes());
        hasher.update(event_type.as_bytes());
        hasher.update(decision.to_code().to_be_bytes());
        hex::encode(hasher.finalize())
    }
}

pub struct AuditChain {
    entries: Vec<AuditEntry>,
    latest_hash: String,
}

impl Default for AuditChain {
    fn default() -> Self {
        Self::new()
    }
}

impl AuditChain {
    pub fn new() -> Self {
        Self {
            entries: Vec::new(),
            latest_hash: GENESIS_HASH.to_string(),
        }
    }

    pub fn record(
        &mut self,
        timestamp: u64,
        event_type: &str,
        decision: InvariantDecision,
    ) -> AuditEntry {
        let sequence = self.entries.len() as u64 + 1;
        let prev_hash = self.latest_hash.clone();
        let current_hash = AuditEntry::compute_hash(
            &prev_hash,
            sequence,
            timestamp,
            event_type,
            decision,
        );

        let entry = AuditEntry {
            sequence,
            timestamp,
            event_type: event_type.to_string(),
            decision,
            prev_hash,
            current_hash: current_hash.clone(),
        };

        self.latest_hash = current_hash;
        self.entries.push(entry.clone());
        entry
    }

    pub fn verify_integrity(&self) -> bool {
        let mut prev = GENESIS_HASH;
        for (i, entry) in self.entries.iter().enumerate() {
            let expected_seq = (i + 1) as u64;
            if entry.sequence != expected_seq {
                return false;
            }
            if entry.prev_hash != prev {
                return false;
            }
            let computed = AuditEntry::compute_hash(
                &entry.prev_hash,
                entry.sequence,
                entry.timestamp,
                &entry.event_type,
                entry.decision,
            );
            if computed != entry.current_hash {
                return false;
            }
            prev = &entry.current_hash;
        }
        true
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    pub fn latest_hash(&self) -> &str {
        &self.latest_hash
    }
}

static GLOBAL_AUDIT_CHAIN: Mutex<Option<AuditChain>> = Mutex::new(None);

pub fn record_audit_event(
    timestamp: u64,
    event_type: &str,
    decision: InvariantDecision,
) -> AuditEntry {
    let mut lock = GLOBAL_AUDIT_CHAIN.lock().unwrap();
    if lock.is_none() {
        *lock = Some(AuditChain::new());
    }
    lock.as_mut().unwrap().record(timestamp, event_type, decision)
}

pub fn verify_global_audit_integrity() -> bool {
    let lock = GLOBAL_AUDIT_CHAIN.lock().unwrap();
    match lock.as_ref() {
        Some(chain) => chain.verify_integrity(),
        None => true,
    }
}

pub fn get_audit_summary() -> (usize, String) {
    let lock = GLOBAL_AUDIT_CHAIN.lock().unwrap();
    match lock.as_ref() {
        Some(chain) => (chain.len(), chain.latest_hash().to_string()),
        None => (0, GENESIS_HASH.to_string()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_audit_chain_integrity() {
        let mut chain = AuditChain::new();
        chain.record(1000, "AUTH_SOLVENCY", InvariantDecision::Allow);
        chain.record(1001, "IDENTITY_CHALLENGE", InvariantDecision::Allow);
        chain.record(1002, "TAMPER_DETECTED", InvariantDecision::Deny);

        assert_eq!(chain.len(), 3);
        assert!(chain.verify_integrity());

        // Tamper with an entry
        chain.entries[1].decision = InvariantDecision::Deny;
        assert!(!chain.verify_integrity(), "Tampering must invalidate hash chain");
    }
}
