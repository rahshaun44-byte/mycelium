//! QuantumFlex Mobile Sentinel — Subsystem 1: Policy Engine
//!
//! Deterministic, fail-closed invariant gating with explicit three-valued logic:
//! - Allow = 1
//! - Deny = 2
//! - Unknown = 3 (Fail-Closed Default)
//!
//! This module has ZERO network or cryptographic dependencies and operates
//! unconditionally whether the node is online, offline, or in an unauthenticated state.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(i32)]
pub enum InvariantDecision {
    Allow = 1,
    Deny = 2,
    Unknown = 3,
}

impl InvariantDecision {
    pub fn to_code(self) -> i32 {
        self as i32
    }

    pub fn from_code(code: i32) -> Self {
        match code {
            1 => InvariantDecision::Allow,
            2 => InvariantDecision::Deny,
            _ => InvariantDecision::Unknown,
        }
    }

    pub fn is_allowed(self) -> bool {
        matches!(self, InvariantDecision::Allow)
    }
}

/// Evaluates Universal Solvency Invariant (R >= O).
/// Fail-closed: missing, stale, or invalid measurements evaluate strictly to Unknown.
pub fn evaluate_solvency(
    resources: u64,
    obligations: u64,
    measurement_valid: bool,
) -> InvariantDecision {
    if !measurement_valid {
        return InvariantDecision::Unknown;
    }

    if resources >= obligations {
        InvariantDecision::Allow
    } else {
        InvariantDecision::Deny
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_solvency_allow() {
        assert_eq!(evaluate_solvency(1000, 500, true), InvariantDecision::Allow);
        assert_eq!(evaluate_solvency(500, 500, true), InvariantDecision::Allow);
    }

    #[test]
    fn test_solvency_deny() {
        assert_eq!(evaluate_solvency(499, 500, true), InvariantDecision::Deny);
        assert_eq!(evaluate_solvency(0, 1, true), InvariantDecision::Deny);
    }

    #[test]
    fn test_solvency_unknown_fail_closed() {
        assert_eq!(evaluate_solvency(1000, 500, false), InvariantDecision::Unknown);
        assert_eq!(evaluate_solvency(0, 0, false), InvariantDecision::Unknown);
    }
}

