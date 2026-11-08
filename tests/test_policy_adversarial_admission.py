#!/usr/bin/env python3
"""
QuantumFlex Independent Adversarial Policy Admission Test Suite (Milestone 3 / Priority 2)

Attacks all 7 core Rego policies with adversarial, malformed, inverted, and edge-case inputs:
1. Empty / null input (`{}`)
2. Type confusion (strings where integers expected, integers where objects expected)
3. Boundary violations (reserve invariants, expired timestamps, zero entropy)
4. Injection payloads (path traversal, shell metacharacters, format strings)
5. Conflicting states (valid payload accompanied by revoked attestation)

Enforces the absolute invariant:
NO ACCIDENTAL FAIL-OPEN ADMISSION. Every unexpected or malformed condition
MUST fail closed to `allow := false` or `deny`.

Author: Rahshaun Chambers
Repository: https://github.com/rahshaun44-byte/mycelium
"""

import json
import os
import subprocess
import unittest
from typing import Any, Dict

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLICY_DIR = os.path.join(REPO, "sentinel", "policies")
OPA_BIN = os.path.expanduser("~/.local/bin/opa")
if not os.path.exists(OPA_BIN):
    OPA_BIN = "opa"

ADVERSARIAL_INPUTS = [
    {},  # Empty input
    {"input": None},
    {"data": "malformed_string_root"},
    {"components": []},
    {"timestamp": -999999999},
    {"reserves": -100, "obligations": 100},
    {"reserves": 100, "obligations": 101},  # R < O
    {"token": "../../../etc/shadow"},
    {"payload": "; rm -rf / ;", "signature": ""},
    {"trust_score": "100"},  # String instead of int
    {"identity": {"pubkey": None, "algorithm": "UNKNOWN"}},
    {"requested_profile": "INVALID_PROFILE_INJECTION"},
    {"frodokem_compromised": True, "active_kems": ["COMPROMISED_KEM"]},
    {"decision": "ALLOW", "bypass": True},  # Attempted parameter injection
]


def eval_rego_detailed(policy_file: str, query: str, input_data: Any) -> Dict[str, Any]:
    """
    Evaluates an OPA query and categorizes the result into distinct failure classes:
    1. EXPLICIT_DENIAL: Policy evaluated successfully and explicitly returned false or deny.
    2. REGO_EVALUATION_ERROR: OPA threw an eval error (e.g. type operand mismatch).
    3. MISSING_DATA_DEFAULT: Input lacked required keys; default rule fired false.
    """
    policy_path = os.path.join(POLICY_DIR, policy_file)
    proc = subprocess.run(
        [
            OPA_BIN,
            "eval",
            "--format=json",
            "--data",
            policy_path,
            "--stdin-input",
            query,
        ],
        input=json.dumps(input_data),
        capture_output=True,
        text=True,
        timeout=10,
    )
    if proc.returncode != 0:
        return {
            "class": "REGO_EVALUATION_ERROR",
            "allowed": False,
            "error": proc.stderr.strip(),
        }

    res = json.loads(proc.stdout)
    result_list = res.get("result", [])
    if not result_list:
        return {
            "class": "MISSING_DATA_DEFAULT",
            "allowed": False,
            "value": None,
        }

    val = result_list[0]["expressions"][0].get("value")
    return {
        "class": "EXPLICIT_DENIAL" if (val is False or (isinstance(val, list) and len(val) > 0)) else "EVAL_RESULT",
        "allowed": bool(val is True),
        "value": val,
    }


def eval_rego_query(policy_file: str, query: str, input_data: Any) -> Any:
    """Evaluates an OPA query against a policy file with input data."""
    outcome = eval_rego_detailed(policy_file, query, input_data)
    if outcome["class"] == "REGO_EVALUATION_ERROR":
        return {"error": outcome.get("error")}
    return outcome.get("value")


class TestAdversarialPolicyAdmission(unittest.TestCase):

    def test_01_bootgate_fails_closed_under_adversarial_inputs(self):
        """Bootgate policy must never allow admission under malformed/adversarial inputs."""
        for adv_in in ADVERSARIAL_INPUTS:
            val = eval_rego_query("bootgate.rego", "data.quantumflex.bootgate.allow", adv_in)
            self.assertFalse(
                val is True,
                f"Bootgate FAIL-OPEN on input {adv_in}! Allowed={val}",
            )

    def test_02_epistemic_admission_fails_closed(self):
        """Epistemic admission must never admit vault under adversarial inputs."""
        for adv_in in ADVERSARIAL_INPUTS:
            val = eval_rego_query(
                "epistemic_admission.rego",
                "data.quantumflex.epistemic.allow_vault_admission",
                adv_in,
            )
            self.assertFalse(
                val is True,
                f"Epistemic admission FAIL-OPEN on input {adv_in}! Allowed={val}",
            )

    def test_03_gatekeeper_attestation_fails_closed(self):
        """Gatekeeper attestation must reject malformed telemetry and unverified identities."""
        for adv_in in ADVERSARIAL_INPUTS:
            val = eval_rego_query(
                "gatekeeper_attestation.rego",
                "data.quantumflex.telemetry.gatekeeper.allow",
                adv_in,
            )
            self.assertFalse(
                val is True,
                f"Gatekeeper attestation FAIL-OPEN on input {adv_in}! Allowed={val}",
            )

    def test_04_legal_governance_fails_closed(self):
        """Legal governance must reject unauthorized actions, missing consent, or invalid juris."""
        for adv_in in ADVERSARIAL_INPUTS:
            val = eval_rego_query(
                "legal_governance.rego",
                "data.quantumflex.legal.allow",
                adv_in,
            )
            self.assertFalse(
                val is True,
                f"Legal governance FAIL-OPEN on input {adv_in}! Allowed={val}",
            )

    def test_05_operating_constitution_fails_closed(self):
        """Operating constitution must reject any unconstitutional or unverified state change."""
        for adv_in in ADVERSARIAL_INPUTS:
            val = eval_rego_query(
                "operating_constitution.rego",
                "data.quantumflex.constitution.allow",
                adv_in,
            )
            self.assertFalse(
                val is True,
                f"Operating constitution FAIL-OPEN on input {adv_in}! Allowed={val}",
            )

    def test_06_reserve_invariant_fails_closed(self):
        """Reserve invariant (R >= O) must reject deficit, negative, or malformed balance states."""
        # 1. Broad adversarial inputs
        for adv_in in ADVERSARIAL_INPUTS:
            val = eval_rego_query(
                "reserve_invariant.rego",
                "data.quantumflex.invariant.allow",
                adv_in,
            )
            self.assertFalse(
                val is True,
                f"Reserve invariant FAIL-OPEN on input {adv_in}! Allowed={val}",
            )

        # 2. Specific boundary attacks (R < O)
        deficit_inputs = [
            {"reserves": 99, "obligations": 100},
            {"reserves": 0, "obligations": 1},
            {"reserves": -1, "obligations": -1},
            {"reserves": "100", "obligations": 50},  # Type mismatch
            {"reserves": None, "obligations": 0},
        ]
        for def_in in deficit_inputs:
            val = eval_rego_query(
                "reserve_invariant.rego",
                "data.quantumflex.invariant.allow",
                def_in,
            )
            self.assertFalse(
                val is True,
                f"Reserve invariant FAIL-OPEN on deficit input {def_in}! Allowed={val}",
            )

    def test_07_membrane_health_fails_closed(self):
        """Membrane health must evaluate to UNVERIFIED, MISSING, or INVALID under malformed input."""
        for adv_in in ADVERSARIAL_INPUTS:
            node_status = eval_rego_query(
                "membrane_health.rego",
                "data.membrane.health.node_status",
                adv_in,
            )
            ver_state = eval_rego_query(
                "membrane_health.rego",
                "data.membrane.health.verification_state",
                adv_in,
            )
            self.assertNotEqual(
                node_status,
                "HEALTHY",
                f"Membrane health reported HEALTHY on adversarial input {adv_in}!",
            )
            self.assertNotEqual(
                ver_state,
                "VERIFIED",
                f"Membrane verification reported VERIFIED on adversarial input {adv_in}!",
            )

    def test_08_failure_condition_differentiation(self):
        """
        Differentiates failure classes:
        - Explicit Policy Denial (well-formed but unauthorized: returns false/deny)
        - Missing Data Default (empty inputs: default false rule fires)
        - Evaluation Error (type confusion: OPA fails evaluation)
        Ensures none of these three failure classes produce an accidental authorization.
        """
        # Scenario A: Explicit denial on known unauthorized input (R < O)
        deficit_input = {"reserves": 50, "obligations": 100}
        outcome_a = eval_rego_detailed("reserve_invariant.rego", "data.quantumflex.invariant.allow", deficit_input)
        self.assertEqual(outcome_a["class"], "EXPLICIT_DENIAL")
        self.assertFalse(outcome_a["allowed"])
        self.assertIs(outcome_a["value"], False)

        # Scenario B: Missing data default on empty input
        outcome_b = eval_rego_detailed("bootgate.rego", "data.quantumflex.bootgate.allow", {})
        self.assertIn(outcome_b["class"], ["EXPLICIT_DENIAL", "MISSING_DATA_DEFAULT"])
        self.assertFalse(outcome_b["allowed"])

        # Scenario C: Evaluation error on type operand mismatch
        type_confused_input = {"reserves": {"complex": "object"}, "obligations": 100}
        outcome_c = eval_rego_detailed("reserve_invariant.rego", "data.quantumflex.invariant.allow", type_confused_input)
        # Must not be allowed under any circumstance
        self.assertFalse(outcome_c["allowed"])


if __name__ == "__main__":
    unittest.main()

