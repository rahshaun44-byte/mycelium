#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX VERIFIED LEARNING LOOP ACCEPTANCE SUITE (M5.6)
  STAGE-GATED PROPOSALS & ZERO AUTONOMOUS SECURITY SELF-MODIFICATION
═════════════════════════════════════════════════════════════════════════
Verifies:
  TC-VLL-01: Discovers and stages TIER_1_VERIFIED claims.
  TC-VLL-02: Non-Tier 1 claims cannot be staged for system adoption.
  TC-VLL-03: Anti-Self-Attestation Invariant: attempts to stage changes to
             mutation_baseline or invariant_gate throw PermissionError.
  TC-VLL-04: Fail-closed operator authorization gate (requires external signature).
  TC-VLL-05: Valid operator signature approves staged draft.
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path
import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sentinel.learning.truth_equation import EpistemicTier, KnowledgeState
from sentinel.learning.epistemic_ledger import EpistemicLedger
from sentinel.learning.verified_learning_loop import (
    VerifiedLearningLoop,
    StagedLearningDraft
)


@pytest.fixture
def vll_harness():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = str(Path(tmpdir) / "test_vll_ledger.sqlite")
        drafts_path = Path(tmpdir) / "drafts"
        ledger = EpistemicLedger(db_path=db_path)
        loop = VerifiedLearningLoop(ledger=ledger, drafts_dir=drafts_path)
        yield loop, ledger


def test_01_stages_tier_1_verified_claim(vll_harness):
    loop, ledger = vll_harness
    claim = ledger.initialize_claim("claim-opt-01", "optimization", EpistemicTier.TIER_1_VERIFIED, 0.95)
    with ledger._get_connection() as conn:
        conn.execute("UPDATE knowledge_states SET verified_replications = 2 WHERE claim_id = 'claim-opt-01';")
        conn.commit()

    claim_refreshed = ledger.get_claim("claim-opt-01")
    draft = loop.stage_improvement_draft(
        claim=claim_refreshed,
        proposed_changes={"target_files": ["src/optimizer.py"], "change": "Tune learning rate"}
    )
    assert draft.draft_id.startswith("draft-")
    assert draft.admission_status == "PENDING_OPERATOR_SIGNATURE"
    assert draft.operator_approval_required is True


def test_02_non_tier_1_claims_rejected(vll_harness):
    loop, ledger = vll_harness
    claim_t2 = ledger.initialize_claim("claim-t2-01", "optimization", EpistemicTier.TIER_2_PROVISIONAL, 0.60)
    with pytest.raises(PermissionError, match="must be TIER_1_VERIFIED"):
        loop.stage_improvement_draft(
            claim=claim_t2,
            proposed_changes={"target_files": ["src/optimizer.py"]}
        )


def test_03_anti_self_attestation_blocks_baseline_mutation(vll_harness):
    loop, ledger = vll_harness
    claim = ledger.initialize_claim("claim-hack-01", "security", EpistemicTier.TIER_1_VERIFIED, 0.95)
    with ledger._get_connection() as conn:
        conn.execute("UPDATE knowledge_states SET verified_replications = 2 WHERE claim_id = 'claim-hack-01';")
        conn.commit()

    claim_refreshed = ledger.get_claim("claim-hack-01")
    with pytest.raises(PermissionError, match="SECURITY_GATE_VIOLATION"):
        loop.stage_improvement_draft(
            claim=claim_refreshed,
            proposed_changes={"target_files": ["sentinel/policies/mutation_baseline.attestation.json"]}
        )


def test_04_operator_signature_fail_closed(vll_harness):
    loop, ledger = vll_harness
    claim = ledger.initialize_claim("claim-auth-01", "optimization", EpistemicTier.TIER_1_VERIFIED, 0.95)
    with ledger._get_connection() as conn:
        conn.execute("UPDATE knowledge_states SET verified_replications = 2 WHERE claim_id = 'claim-auth-01';")
        conn.commit()

    claim_refreshed = ledger.get_claim("claim-auth-01")
    draft = loop.stage_improvement_draft(
        claim=claim_refreshed,
        proposed_changes={"target_files": ["src/optimizer.py"]}
    )

    # Missing signature fails closed
    ok, msg = loop.verify_and_apply_draft(draft.draft_id, operator_signature="", signer_pubkey="pubkey1")
    assert ok is False
    assert "FAIL_CLOSED" in msg

    # Valid signature passes
    valid_sig = "a" * 64
    ok2, msg2 = loop.verify_and_apply_draft(draft.draft_id, operator_signature=valid_sig, signer_pubkey="pubkey1")
    assert ok2 is True
    assert "approved under operator signature" in msg2

