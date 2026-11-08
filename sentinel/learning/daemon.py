#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX CONTINUOUS LEARNING DAEMON (M5.6)
  AUTONOMOUS CONTINUOUS INTELLIGENCE & STAGED UPDATE WORKFLOW
═════════════════════════════════════════════════════════════════════════
Executes the continuous epistemic learning cycle in background:
  1. Policy mutation testing across enrolled security policies.
  2. Truth Equation evaluation y = f(x - h) + k.
  3. Discovery promotion to TIER_1_VERIFIED upon N >= 2 replications.
  4. Staging improvement drafts into ~/.config/quantumflex/drafts/.
  5. Enforces Zero Autonomous Security Self-Authorization:
     - No drafts applied without human/external witness signature.
     - Anti-self-attestation invariant strictly maintained.
  6. Zero cloud spend ($0.00 local execution on Yoga 7).
"""

import argparse
import json
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sentinel.learning.truth_equation import EpistemicTier, KnowledgeState
from sentinel.learning.epistemic_ledger import EpistemicLedger
from sentinel.learning.mutation_learner import MutationPolicyLearner
from sentinel.learning.verified_learning_loop import VerifiedLearningLoop, StagedLearningDraft
from sentinel.learning.persistent_memory import PersistentLearningMemory, EpisodeStatus

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [QFCLE-DAEMON] %(message)s"
)
logger = logging.getLogger("qfcle_daemon")


class ContinuousLearningDaemon:
    """
    Background worker driving continuous epistemic discovery and staged updates.
    """

    POLICIES_TO_MONITOR = [
        "gatekeeper_attestation.rego",
        "legal_governance.rego",
        "mobile_cockpit.rego"
    ]

    def __init__(
        self,
        ledger: Optional[EpistemicLedger] = None,
        memory: Optional[PersistentLearningMemory] = None,
        loop: Optional[VerifiedLearningLoop] = None,
        dry_run: bool = False
    ):
        self.ledger = ledger or EpistemicLedger()
        self.memory = memory or PersistentLearningMemory()
        self.loop = loop or VerifiedLearningLoop(ledger=self.ledger)
        self.learner = MutationPolicyLearner(ledger=self.ledger)
        self.dry_run = dry_run
        self.running = True

    def run_cycle(self) -> Dict[str, Any]:
        """
        Executes a single continuous learning cycle.
        """
        logger.info("Executing continuous learning cycle...")
        cycle_start = time.time()
        results = {
            "timestamp": cycle_start,
            "evaluated_policies": [],
            "promoted_claims": [],
            "staged_drafts": [],
            "cycle_duration_seconds": 0.0
        }

        # 1. Run policy mutation testing
        for policy in self.POLICIES_TO_MONITOR:
            policy_path = ROOT_DIR / "sentinel" / "policies" / policy
            if not policy_path.exists():
                continue

            try:
                claim_id = f"claim-policy-{policy}"
                eval_res = self.learner.run_policy_mutation_test(policy, claim_id=claim_id)
                policy_summary = {
                    "policy": policy,
                    "claim_id": claim_id,
                    "tier": eval_res.updated_knowledge_state.tier.value,
                    "confidence": round(eval_res.updated_knowledge_state.confidence, 4),
                    "replications": eval_res.updated_knowledge_state.verified_replications,
                    "decision": eval_res.decision
                }
                results["evaluated_policies"].append(policy_summary)
                logger.info(f"Policy {policy}: Tier={policy_summary['tier']}, Replications={policy_summary['replications']}")

                # Log into PersistentLearningMemory
                self.memory.record_learning_attempt(
                    domain="Security Policy Mutation",
                    task_id=f"TASK-MUTATION-{policy}",
                    hypothesis=f"Policy {policy} assertions kill mutants with zero false passes",
                    objective="Continuous policy assurance via AST mutation and Truth Equation",
                    baseline_state={"replications": policy_summary["replications"]},
                    status=EpisodeStatus.SUCCESS if policy_summary["tier"] in ["TIER_1_VERIFIED", "TIER_2_PROVISIONAL"] else EpisodeStatus.ATTEMPTED
                )

            except Exception as e:
                logger.warning(f"Error evaluating policy {policy}: {e}")

        # 2. Check for TIER_1_VERIFIED claims to stage
        verified_claims = self.loop.scan_verified_discoveries()
        for claim in verified_claims:
            results["promoted_claims"].append(claim.claim_id)
            # Stage improvement draft if not already staged
            draft_pattern = f"draft-*{claim.claim_id[-8:]}*"
            existing_drafts = list(self.loop.drafts_dir.glob("*.json"))
            already_staged = False
            for ed in existing_drafts:
                try:
                    with open(ed, "r") as f:
                        data = json.load(f)
                        if data.get("claim_id") == claim.claim_id and data.get("admission_status") == "PENDING_OPERATOR_SIGNATURE":
                            already_staged = True
                            break
                except Exception:
                    pass

            if not already_staged and not self.dry_run:
                try:
                    draft = self.loop.stage_improvement_draft(
                        claim=claim,
                        proposed_changes={
                            "action": "POLICY_HARDENING_CERTIFICATION",
                            "claim_id": claim.claim_id,
                            "replications": claim.verified_replications,
                            "confidence": claim.confidence,
                            "target_files": [f"sentinel/policies/{claim.claim_id.replace('claim-policy-', '')}"]
                        }
                    )
                    results["staged_drafts"].append(draft.draft_id)
                    logger.info(f"Staged update draft: {draft.draft_id} for claim {claim.claim_id}")
                except Exception as e:
                    logger.warning(f"Could not stage draft for {claim.claim_id}: {e}")

        cycle_end = time.time()
        results["cycle_duration_seconds"] = round(cycle_end - cycle_start, 3)
        logger.info(f"Cycle completed in {results['cycle_duration_seconds']}s")
        return results

    def start_loop(self, interval_seconds: int = 60):
        """
        Runs the continuous daemon loop indefinitely until interrupted.
        """
        logger.info(f"Starting Continuous Learning Loop Daemon (interval={interval_seconds}s, dry_run={self.dry_run})...")

        def handle_sigterm(signum, frame):
            logger.info("Termination signal received. Gracefully stopping daemon...")
            self.running = False

        signal.signal(signal.SIGINT, handle_sigterm)
        signal.signal(signal.SIGTERM, handle_sigterm)

        while self.running:
            try:
                self.run_cycle()
            except Exception as e:
                logger.error(f"Error in continuous learning cycle: {e}")

            # Sleep in 1-second chunks to respond quickly to shutdown
            for _ in range(interval_seconds):
                if not self.running:
                    break
                time.sleep(1)

        logger.info("Daemon stopped.")


def main():
    parser = argparse.ArgumentParser(description="QuantumFlex Continuous Learning Daemon (M5.6)")
    parser.add_argument("--once", action="store_true", help="Run a single learning cycle and exit")
    parser.add_argument("--interval", type=int, default=60, help="Loop interval in seconds (default: 60)")
    parser.add_argument("--dry-run", action="store_true", help="Execute without persisting staged drafts")
    parser.add_argument("--status", action="store_true", help="Print epistemic ledger and staged draft status")
    args = parser.parse_args()

    daemon = ContinuousLearningDaemon(dry_run=args.dry_run)

    if args.status:
        verified = daemon.loop.scan_verified_discoveries()
        drafts = list(daemon.loop.drafts_dir.glob("*.json"))
        print("=== QuantumFlex Continuous Learning Status ===")
        print(f"Verified Claims (TIER_1_VERIFIED): {len(verified)}")
        for c in verified:
            print(f"  * {c.claim_id} (confidence: {c.confidence:.3f}, replications: {c.verified_replications})")
        print(f"Staged Drafts in {daemon.loop.drafts_dir}: {len(drafts)}")
        for d in drafts:
            print(f"  * {d.name}")
        return

    if args.once:
        res = daemon.run_cycle()
        print(json.dumps(res, indent=2))
        return

    daemon.start_loop(interval_seconds=args.interval)


if __name__ == "__main__":
    main()
