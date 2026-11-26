#!/usr/bin/env python3
"""
scripts/qf_audit_goal_engine.py
===============================
QuantumFlex Compliance-Gated Security Research & Goal Progression Engine.

1. Enforces QF-SEC-POLICY-001 (local-only simulation, pinned source commits,
   memory-bounded execution, zero live mainnet/testnet RPC interaction,
   no automated submissions).
2. Executes the active audit goal (e.g., QF-AUDIT-005 Uniswap V4 Hook & Flash
   Accounting Foundry + Halmos verification suites).
3. Upon goal completion, deterministically evaluates and selects the next
   highest-value, legally authorized open-source security research goal from
   a curated, compliance-verified registry.
4. Writes a reproducible, SHA-256-indexed progression ledger to
   docs/evidence/audits/QF_GOAL_ENGINE_STATE.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
POLICY_FILE = ROOT_DIR / "docs" / "legal" / "QUANTUMFLEX_RESEARCH_POLICY.md"
AUDITS_DIR = ROOT_DIR / "docs" / "evidence" / "audits"
STATE_FILE = AUDITS_DIR / "QF_GOAL_ENGINE_STATE.json"
# Human review ledger: a run passing its own tests is NOT a review of its claims.
REVIEWS_FILE = AUDITS_DIR / "QF_AUDIT_REVIEWS.json"
REVIEW_VERDICTS = ("CONFIRMED", "CORRECTED", "REJECTED")
# Program terms (scope, eligibility, payouts) change; a check older than this is stale.
TERMS_MAX_AGE_DAYS = 30

# Disallowed flags or patterns that would violate local-only policy QF-SEC-POLICY-001
FORBIDDEN_CMD_PATTERNS = (
    "--broadcast",
    "--rpc-url",
    "--fork-url",
    "--private-key",
    "mainnet.infura.io",
    "alchemy.com",
    "eth-mainnet",
)

SYSTEMD_MEM_WRAPPER = [
    "systemd-run",
    "--user",
    "--scope",
    "-p",
    "MemoryHigh=1500M",
    "-p",
    "MemoryMax=2G",
]


@dataclass(frozen=True)
class AuditGoal:
    audit_id: str
    name: str
    category: str
    program_platform: str
    program_url: str
    max_bounty_usd: int
    repo_url: str
    pinned_ref: str
    dossier_filename: str
    local_only_authorized: bool
    complexity_score: int  # 1-10
    formal_verifiability_score: int  # 1-10
    primary_invariants: list[str] = field(default_factory=list)
    local_workdir: str | None = None
    foundry_cmd: list[str] | None = None
    halmos_cmd: list[str] | None = None
    target_type: str = "core_mature"  # "integration_boundary" | "fresh_upgrade" | "core_mature"
    freshness_score: int = 3  # 1-10 (higher = newly shipped / recent PR diff / low researcher saturation)
    integration_edge_score: int = 3  # 1-10 (higher = multi-protocol boundary / multi-block state sequences)
    # Recorded facts that gate selection (fail closed when missing). Dates are YYYY-MM-DD.
    us_eligible: bool | None = None          # program terms checked: US residents may participate and be paid
    terms_checked_on: str | None = None      # when scope/eligibility/payout terms were last read
    last_audit_date: str | None = None       # newest published audit covering the in-scope code
    scope_last_changed: str | None = None    # newest commit touching in-scope code
    # Unaudited delta isolation (scripts/qf_audit_delta.py). scope_paths empty = no delta is computed.
    scope_paths: list[str] = field(default_factory=list)
    audited_commit: str | None = None        # human fact: commit the newest audit reviewed (null = full scope)
    audit_report_ref: str | None = None      # human fact: which report that commit was read from
    dropped: bool = False                    # human fact: owner dropped target (do not select or re-propose)

    def priority_score(self) -> float:
        """Signal-to-noise research score prioritizing fresh upgrades and integration boundaries over saturated cores."""
        freshness_component = effective_freshness(self) * 3.5     # max 35.0 (measured when dates are recorded)
        integration_component = self.integration_edge_score * 3.0  # max 30.0
        complexity_component = self.complexity_score * 1.5         # max 15.0
        formal_component = self.formal_verifiability_score * 1.0   # max 10.0
        bounty_component = min(self.max_bounty_usd / 1_000_000.0, 5.0) * 2.0  # max 10.0
        saturation_penalty = -25.0 if self.target_type == "core_mature" else 0.0
        total = (
            freshness_component
            + integration_component
            + complexity_component
            + formal_component
            + bounty_component
            + saturation_penalty
        )
        return round(max(0.0, total), 2)


def _d(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def effective_freshness(goal: "AuditGoal") -> int:
    """Measured freshness from recorded dates: days of code change not yet covered by an audit.
    Falls back to the hand-entered score only when the dates are unknown (such goals cannot be selected anyway)."""
    audited, changed = _d(goal.last_audit_date), _d(goal.scope_last_changed)
    if not audited or not changed:
        return goal.freshness_score
    unaudited_days = (changed - audited).days
    if unaudited_days <= 0:
        return 1
    return max(1, min(10, 2 + unaudited_days // 30))   # ~1 point per unaudited month, capped


def selection_gate(goal: "AuditGoal", today: date | None = None) -> tuple[bool, str]:
    """Fail-closed gate: a goal is selectable only when the facts that make it worth a researcher's time are
    recorded. Bounty size never overrides a failed gate."""
    today = today or datetime.now(timezone.utc).date()
    if goal.dropped:
        return False, "dropped by owner"
    if goal.us_eligible is None:
        return False, "needs triage: US eligibility not recorded"
    if goal.us_eligible is False:
        return False, "not eligible: program excludes US residents"
    checked = _d(goal.terms_checked_on)
    if not checked:
        return False, "needs triage: program terms never checked"
    if (today - checked).days > TERMS_MAX_AGE_DAYS:
        return False, f"stale: program terms last checked {goal.terms_checked_on} (> {TERMS_MAX_AGE_DAYS} days)"
    if not goal.last_audit_date or not goal.scope_last_changed:
        return False, "needs triage: audit coverage not recorded (last_audit_date / scope_last_changed)"
    if _d(goal.scope_last_changed) <= _d(goal.last_audit_date):
        return False, f"fully audited: no in-scope change since the {goal.last_audit_date} audit"
    return True, "selectable"


def _load_reviews() -> dict[str, Any]:
    return json.loads(REVIEWS_FILE.read_text(encoding="utf-8")) if REVIEWS_FILE.exists() else {}


def record_review(audit_id: str, reviewer: str, verdict: str, note: str) -> None:
    """Records that a person (or a separate reviewing session) actually checked a goal's claims against the code."""
    if verdict not in REVIEW_VERDICTS:
        raise ValueError(f"verdict must be one of {REVIEW_VERDICTS}")
    if not note.strip():
        raise ValueError("a review needs a note saying what was checked")
    reviews = _load_reviews()
    reviews[audit_id] = {"reviewer": reviewer, "verdict": verdict, "note": note,
                         "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    REVIEWS_FILE.parent.mkdir(parents=True, exist_ok=True)
    REVIEWS_FILE.write_text(json.dumps(reviews, indent=2) + "\n", encoding="utf-8")


def review_status(audit_id: str) -> str:
    r = _load_reviews().get(audit_id)
    return f"REVIEWED:{r['verdict']}" if r else "UNREVIEWED"


# Curated registry of public, open-source, authorized bug bounty research targets.
# Every entry strictly adheres to local-only analysis under QF-SEC-POLICY-001.
COMPLIANT_GOAL_REGISTRY: list[AuditGoal] = [
    AuditGoal(
        audit_id="QF-AUDIT-001",
        name="Base Nitro Enclave Validator",
        category="TEE Attestation & Certificate Chain Parsing",
        program_platform="Immunefi",
        program_url="https://immunefi.com/bug-bounty/base/",
        max_bounty_usd=5_000_000,
        repo_url="https://github.com/base/nitro-validator",
        pinned_ref="main",
        dossier_filename="BASE_NITRO_VALIDATOR_AUDIT_DOSSIER.json",
        local_only_authorized=True,
        complexity_score=8,
        formal_verifiability_score=7,
        primary_invariants=["AWS root anchoring", "CA path-length propagation", "DER/CBOR strict parsing"],
        local_workdir="audit_targets/base-nitro-validator",
        foundry_cmd=["forge", "test", "--match-contract", "BasicConstraintsRegressionTest"],
    ),
    AuditGoal(
        audit_id="QF-AUDIT-002",
        name="Hyperlane Cross-Chain Messaging",
        category="Cross-Chain Interoperability",
        program_platform="Immunefi",
        program_url="https://immunefi.com/bug-bounty/hyperlane/",
        max_bounty_usd=2_500_000,
        repo_url="https://github.com/hyperlane-xyz/hyperlane-monorepo",
        pinned_ref="main",
        dossier_filename="HYPERLANE_AUDIT_DOSSIER.json",
        local_only_authorized=True,
        complexity_score=8,
        formal_verifiability_score=7,
        primary_invariants=["ISM replay protection", "Validator threshold verification"],
        local_workdir="audit_targets/hyperlane/hyperlane-monorepo",
    ),
    AuditGoal(
        audit_id="QF-AUDIT-003",
        name="USDT0 Omnichain Stablecoin Bridge",
        category="Stablecoin Bridge & OFT Accounting",
        program_platform="Immunefi",
        program_url="https://immunefi.com/bug-bounty/usdt0/",
        max_bounty_usd=6_000_000,
        repo_url="https://github.com/LayerZero-Labs/devtools",
        pinned_ref="main",
        dossier_filename="USDT0_AUDIT_DOSSIER.json",
        local_only_authorized=True,
        complexity_score=8,
        formal_verifiability_score=8,
        primary_invariants=["Lock/unlock conservation", "Mint/burn supply parity"],
    ),
    AuditGoal(
        audit_id="QF-AUDIT-004",
        name="Aave V3 Core Lending Protocol",
        category="DeFi Money Market",
        program_platform="Immunefi",
        program_url="https://immunefi.com/bug-bounty/aave/",
        max_bounty_usd=2_000_000,
        repo_url="https://github.com/aave/aave-v3-core",
        pinned_ref="master",
        dossier_filename="AAVE_V3_AUDIT_DOSSIER.json",
        local_only_authorized=True,
        complexity_score=9,
        formal_verifiability_score=8,
        primary_invariants=["Isolation mode debt ceiling rounding", "Interest self-healing reset"],
        local_workdir="audit_targets/aave-v3/foundry_test",
        foundry_cmd=["forge", "test", "--match-contract", "IsolationDebtTest"],
        halmos_cmd=["halmos", "--contract", "HalmosIsolationProof"],
    ),
    AuditGoal(
        audit_id="QF-AUDIT-005",
        name="Uniswap V4 Core (Hooks & Flash Accounting)",
        category="Singleton DEX & EIP-1153 Transient Storage",
        program_platform="Immunefi / Cantina",
        program_url="https://cantina.xyz/bounties/uniswap",
        max_bounty_usd=15_500_000,
        repo_url="https://github.com/Uniswap/v4-core",
        pinned_ref="v4.0.0",
        dossier_filename="UNISWAP_V4_AUDIT_DOSSIER.json",
        local_only_authorized=True,
        complexity_score=10,
        formal_verifiability_score=9,
        primary_invariants=[
            "Hook return delta zero-sum conservation",
            "NonzeroDeltaCount == 0 settlement gate",
            "Native ETH reentrant take/settle solvency",
            "ERC6909 ID canonicalization",
        ],
        local_workdir="audit_targets/uniswap-v4/v4-core",
        foundry_cmd=["forge", "test", "--match-contract", "QF005_HookFlashAccountingAudit"],
        halmos_cmd=["halmos", "--contract", "QF005_HalmosFlashAccountingProof"],
    ),
    AuditGoal(
        audit_id="QF-AUDIT-006",
        name="Sky / MakerDAO Core (DSS VAT & Liquidations 2.0)",
        category="Decentralized Stablecoin Accounting Core",
        program_platform="Immunefi",
        program_url="https://immunefi.com/bug-bounty/sky/",
        max_bounty_usd=10_000_000,
        repo_url="https://github.com/makerdao/dss",
        pinned_ref="fa4f6630afb0624d04a003e920b0d71a00331d98",
        dossier_filename="SKY_DSS_AUDIT_DOSSIER.json",
        local_only_authorized=True,
        complexity_score=10,
        formal_verifiability_score=10,
        primary_invariants=[
            "Fundamental Equation of Dai (sum(dai) + sin == debt)",
            "Liquidation 2.0 (Dog/Clipper) auction solvency & dust bounds",
            "Flash mint (DssFlash) fee & supply conservation",
        ],
        local_workdir="audit_targets/sky-dss/foundry_audit",
        foundry_cmd=["forge", "test", "--match-contract", "QF006_SkyDssAudit"],
        halmos_cmd=["halmos", "--contract", "QF006_HalmosSkyProof"],
    ),
    AuditGoal(
        audit_id="QF-AUDIT-007",
        name="Morpho Blue Singleton Lending Core",
        category="Minimalist Singleton Lending & Share Math",
        program_platform="Immunefi / Cantina",
        program_url="https://immunefi.com/bug-bounty/morpho/",
        max_bounty_usd=2_500_000,
        repo_url="https://github.com/morpho-org/morpho-blue",
        pinned_ref="339a885801972740eb27f51da110a4675b839d42",
        dossier_filename="MORPHO_BLUE_AUDIT_DOSSIER.json",
        local_only_authorized=True,
        complexity_score=9,
        formal_verifiability_score=10,
        primary_invariants=[
            "Virtual shares/assets inflation-attack resistance",
            "Bad debt socialization accounting conservation",
            "Flash loan + supply/borrow callback reentrancy bounds",
        ],
        local_workdir="audit_targets/morpho-blue/morpho-blue",
        foundry_cmd=["forge", "test", "--match-contract", "QF007_MorphoBlueAudit", "--fuzz-runs", "500"],
        halmos_cmd=["halmos", "--contract", "QF007_HalmosMorphoProof"],
    ),
    AuditGoal(
        audit_id="QF-AUDIT-008",
        name="EigenLayer Core Restaking Contracts",
        category="Restaking, Delegation & Slashing Accounting",
        program_platform="Immunefi",
        program_url="https://immunefi.com/bug-bounty/eigenlayer/",
        max_bounty_usd=2_000_000,
        repo_url="https://github.com/Layr-Labs/eigenlayer-contracts",
        pinned_ref="29b57bf1010366d840b55213634efe72f66b6358",
        dossier_filename="EIGENLAYER_AUDIT_DOSSIER.json",
        local_only_authorized=True,
        complexity_score=9,
        formal_verifiability_score=8,
        primary_invariants=[
            "Delegation share-to-underlying conversion invariants",
            "Slashing magnitude & withdrawal queue solvency",
            "StrategyManager deposit/withdrawal accounting parity",
        ],
        local_workdir="audit_targets/eigenlayer/foundry_audit",
        foundry_cmd=["forge", "test", "--match-contract", "QF008_EigenLayerCoreAudit", "--fuzz-runs", "256"],
        halmos_cmd=["halmos", "--contract", "QF008_HalmosEigenLayerProof"],
    ),
    AuditGoal(
        audit_id="QF-AUDIT-009",
        name="Lido Core Liquid Staking & Withdrawal Queue",
        category="Liquid Staking Share Accounting & Withdrawal Queue",
        program_platform="Immunefi",
        program_url="https://immunefi.com/bug-bounty/lido/",
        max_bounty_usd=2_000_000,
        repo_url="https://github.com/lidofinance/core",
        pinned_ref="master",
        dossier_filename="LIDO_CORE_AUDIT_DOSSIER.json",
        local_only_authorized=True,
        complexity_score=9,
        formal_verifiability_score=9,
        primary_invariants=[
            "stETH share-to-pooled-ETH rounding & conservation",
            "WithdrawalQueueERC721 finalization & discount-rate solvency",
            "StakingRouter & AccountingOracle rebase bounds",
        ],
    ),
    AuditGoal(
        audit_id="QF-AUDIT-010",
        name="Morpho Vault V2 Midnight Adapter (Cantina competition, ends 2026-12-03)",
        category="Fixed-Rate Credit Valuation, In-Kind Redemption & Enter Gates",
        program_platform="Cantina",
        program_url="https://cantina.xyz/competitions/78a6e652-de09-435f-918d-471243508009",
        max_bounty_usd=400_000,
        repo_url="https://github.com/morpho-org/vault-v2",
        pinned_ref="bbeda7b27ae80abcf070e0158cb8a31e87bb2286",
        dossier_filename="MORPHO_MIDNIGHT_ADAPTER_AUDIT_DOSSIER.json",
        local_only_authorized=True,
        complexity_score=8,
        formal_verifiability_score=7,
        primary_invariants=[
            "In-kind redemption (forceDeallocate) cannot be blocked by allocators, sentinels or gates",
            "IKR admission and ratifier bypass never outlive the adapter's own take",
            "Shortfall sales remove only proceeds from realAssets; rates absorb the rest",
        ],
        local_workdir="audit_targets/morpho-midnight/vault-v2",
        scope_paths=["src/adapters/midnight"],
        foundry_cmd=["forge", "test", "--match-contract", "QF010_MidnightAdapterAudit",
                     "--match-test", "test_QF010", "--fuzz-runs", "256"],
        target_type="fresh_upgrade",
        freshness_score=8,
        integration_edge_score=8,
    ),
]


class ComplianceViolationError(RuntimeError):
    """Raised whenever an action would violate QF-SEC-POLICY-001."""


def verify_policy_compliance(goal: AuditGoal, cmd: list[str] | None = None) -> None:
    """Fail-closed compliance check enforcing QF-SEC-POLICY-001."""
    if not POLICY_FILE.exists():
        raise ComplianceViolationError(
            f"Missing governing policy file: {POLICY_FILE}. Halting fail-closed."
        )
    if not goal.local_only_authorized:
        raise ComplianceViolationError(
            f"Goal {goal.audit_id} is not marked local_only_authorized=True."
        )
    if not goal.program_url.startswith("https://"):
        raise ComplianceViolationError(
            f"Goal {goal.audit_id} lacks a valid public bounty program URL."
        )
    if not goal.repo_url.startswith("https://github.com/"):
        raise ComplianceViolationError(
            f"Goal {goal.audit_id} lacks a valid public GitHub repository URL."
        )
    if cmd:
        joined = " ".join(cmd).lower()
        for forbidden in FORBIDDEN_CMD_PATTERNS:
            if forbidden in joined:
                raise ComplianceViolationError(
                    f"Forbidden live-network/broadcast pattern '{forbidden}' detected in command."
                )


def run_bounded_command(cmd: list[str], cwd: Path, use_systemd: bool = True) -> dict[str, Any]:
    """Executes a local verification command under systemd memory limits and FOUNDRY_OFFLINE=true."""
    full_cmd = (SYSTEMD_MEM_WRAPPER + cmd) if use_systemd else cmd
    env = dict(os.environ)
    env["FOUNDRY_OFFLINE"] = "true"
    extra_bins = [str(Path.home() / ".local" / "bin"), str(Path.home() / ".foundry" / "bin")]
    cur_path = env.get("PATH", "/usr/bin:/bin").split(os.pathsep)
    for b in reversed(extra_bins):
        if b not in cur_path:
            cur_path.insert(0, b)
    env["PATH"] = os.pathsep.join(cur_path)
    t0 = time.monotonic()
    proc = subprocess.run(
        full_cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    elapsed = round(time.monotonic() - t0, 3)
    return {
        "command": " ".join(cmd),
        "returncode": proc.returncode,
        "elapsed_sec": elapsed,
        "stdout_tail": "\n".join(proc.stdout.splitlines()[-20:]),
        "stderr_tail": "\n".join(proc.stderr.splitlines()[-10:]),
    }


def parse_foundry_summary(stdout: str) -> dict[str, int]:
    m = re.search(r"(\d+)\s+passed[;,]\s+(\d+)\s+failed[;,]\s+(\d+)\s+skipped", stdout)
    if not m:
        return {"passed": 0, "failed": 0, "skipped": 0}
    return {"passed": int(m.group(1)), "failed": int(m.group(2)), "skipped": int(m.group(3))}


def parse_halmos_summary(stdout: str) -> dict[str, int]:
    m = re.search(r"Symbolic test result:\s+(\d+)\s+passed;\s+(\d+)\s+failed", stdout)
    if not m:
        return {"passed": 0, "failed": 0}
    return {"passed": int(m.group(1)), "failed": int(m.group(2))}


def is_goal_completed(goal: AuditGoal) -> bool:
    return (AUDITS_DIR / goal.dossier_filename).exists()


def execute_goal(goal: AuditGoal, dry_run: bool = False) -> dict[str, Any]:
    """Runs the local Foundry + Halmos verification harness for an audit goal."""
    verify_policy_compliance(goal)
    result: dict[str, Any] = {
        "audit_id": goal.audit_id,
        "name": goal.name,
        "pinned_ref": goal.pinned_ref,
        "policy": "QF-SEC-POLICY-001",
        "dry_run": dry_run,
        "status": "SKIPPED_NO_LOCAL_HARNESS",
    }

    if not goal.local_workdir:
        return result

    workdir = ROOT_DIR / goal.local_workdir
    if not workdir.exists():
        result["status"] = "WORKDIR_MISSING"
        return result

    if dry_run:
        result["status"] = "DRY_RUN_COMPLIANT"
        result["planned_foundry_cmd"] = goal.foundry_cmd
        result["planned_halmos_cmd"] = goal.halmos_cmd
        return result

    all_ok = True
    if goal.foundry_cmd:
        verify_policy_compliance(goal, goal.foundry_cmd)
        f_res = run_bounded_command(goal.foundry_cmd, workdir)
        f_res["summary"] = parse_foundry_summary(f_res["stdout_tail"])
        result["foundry"] = f_res
        if f_res["returncode"] != 0:
            all_ok = False

    if goal.halmos_cmd:
        verify_policy_compliance(goal, goal.halmos_cmd)
        h_res = run_bounded_command(goal.halmos_cmd, workdir)
        h_res["summary"] = parse_halmos_summary(h_res["stdout_tail"])
        result["halmos"] = h_res
        if h_res["returncode"] != 0:
            all_ok = False

    # Passing its own tests is not a review of the report's claims; see record_review().
    result["status"] = "TESTS_PASSED_UNREVIEWED" if all_ok else "FAILED_VERIFICATION"
    result["review_status"] = review_status(goal.audit_id)
    return result


def select_next_better_goal(today: date | None = None) -> tuple[AuditGoal | None, list[dict[str, str]]]:
    """Selects the highest-priority uncompleted goal that passes selection_gate().
    Returns (goal or None, blocked) where blocked lists every skipped candidate and why."""
    selectable, blocked = [], []
    for g in COMPLIANT_GOAL_REGISTRY:
        if is_goal_completed(g):
            continue
        verify_policy_compliance(g)
        ok, why = selection_gate(g, today=today)
        (selectable.append(g) if ok else blocked.append({"audit_id": g.audit_id, "name": g.name, "reason": why}))
    selectable.sort(key=lambda g: g.priority_score(), reverse=True)
    return (selectable[0] if selectable else None), blocked


def main() -> int:
    parser = argparse.ArgumentParser(
        description="QuantumFlex Compliance-Gated Audit Goal Progression Engine (QF-SEC-POLICY-001)"
    )
    parser.add_argument(
        "--run-goal",
        default="QF-AUDIT-005",
        help="Audit ID to execute/verify before selecting the next better goal (default: QF-AUDIT-005)",
    )
    parser.add_argument(
        "--skip-exec",
        action="store_true",
        help="Skip re-running Foundry/Halmos and evaluate current completion + next best goal only",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate compliance gates without running subprocesses",
    )
    parser.add_argument(
        "--ingest-athena",
        action="store_true",
        help="Scrub PII and ingest the active goal's verified dossier/report into Athena vector memory",
    )
    parser.add_argument("--record-review", metavar="AUDIT_ID",
                        help="Record a human review of a goal's claims (needs --reviewer, --verdict, --note)")
    parser.add_argument("--reviewer")
    parser.add_argument("--verdict", choices=REVIEW_VERDICTS)
    parser.add_argument("--note")
    args = parser.parse_args()

    if args.record_review:
        if not (args.reviewer and args.verdict and args.note):
            print("[ERROR] --record-review needs --reviewer, --verdict and --note", file=sys.stderr)
            return 1
        record_review(args.record_review, args.reviewer, args.verdict, args.note)
        print(f"Review recorded: {args.record_review} -> {review_status(args.record_review)}")
        return 0

    goal_map = {g.audit_id: g for g in COMPLIANT_GOAL_REGISTRY}
    if args.run_goal not in goal_map:
        print(f"[ERROR] Unknown goal ID: {args.run_goal}", file=sys.stderr)
        return 1

    active_goal = goal_map[args.run_goal]
    verify_policy_compliance(active_goal)

    print("=" * 72)
    print("  QUANTUMFLEX COMPLIANCE-GATED AUDIT GOAL ENGINE (QF-SEC-POLICY-001)")
    print("=" * 72)
    print(f"Active Goal : {active_goal.audit_id} — {active_goal.name}")
    print(f"Program     : {active_goal.program_platform} ({active_goal.program_url})")
    print(f"Local-Only  : ENFORCED (No live mainnet/testnet RPC or broadcast allowed)")
    print("-" * 72)

    exec_report: dict[str, Any]
    if args.skip_exec:
        exec_report = {
            "audit_id": active_goal.audit_id,
            "status": "COMPLETED_DOSSIER_PRESENT" if is_goal_completed(active_goal) else "INCOMPLETE",
        }
    else:
        exec_report = execute_goal(active_goal, dry_run=args.dry_run)

    print(f"Goal Status : {exec_report['status']}")
    if "foundry" in exec_report:
        print(f"  Foundry   : {exec_report['foundry']['summary']} ({exec_report['foundry']['elapsed_sec']}s)")
    if "halmos" in exec_report:
        print(f"  Halmos    : {exec_report['halmos']['summary']} ({exec_report['halmos']['elapsed_sec']}s)")

    if args.ingest_athena and is_goal_completed(active_goal):
        if str(ROOT_DIR) not in sys.path:
            sys.path.insert(0, str(ROOT_DIR))
        from scripts.ingest_audit_dossiers_to_athena import ingest_audit_artifacts
        from sentinel.intelligence.athena_vector_db import AthenaVectorStore

        ingest_res = ingest_audit_artifacts(
            AthenaVectorStore(),
            audit_id_filter=active_goal.audit_id,
            dry_run=args.dry_run,
        )
        exec_report["athena_ingest"] = {
            "chunks_indexed": ingest_res["total_chunks"],
            "sources_count": ingest_res["sources_count"],
            "dry_run": args.dry_run,
        }

    completed_ids = [g.audit_id for g in COMPLIANT_GOAL_REGISTRY if is_goal_completed(g)]
    next_goal, blocked = select_next_better_goal()

    print("-" * 72)
    print(f"Runs with a dossier ({len(completed_ids)}):")
    for cid in completed_ids:
        print(f"  {cid:14} {review_status(cid)}")

    next_payload: dict[str, Any] | None = None
    if next_goal:
        next_payload = {
            **asdict(next_goal),
            "priority_score": next_goal.priority_score(),
            "compliance_status": "LOCAL_ONLY_FLAG_SET",  # the engine checks URLs and the flag, not program terms
            "selection_gate": "passed (eligibility, terms <= 30d, unaudited scope change recorded)",
        }
        print(f"\n>>> NEXT RECOMMENDED HIGHER-VALUE COMPLIANT GOAL <<<")
        print(f"  ID        : {next_goal.audit_id}")
        print(f"  Target    : {next_goal.name} ({next_goal.category})")
        print(f"  Program   : {next_goal.program_platform} — Max Bounty: ${next_goal.max_bounty_usd:,}")
        print(f"  URL       : {next_goal.program_url}")
        print(f"  Repo      : {next_goal.repo_url} @ {next_goal.pinned_ref}")
        print(f"  Score     : {next_goal.priority_score()} / 100.0")
        print(f"  Invariants:")
        for inv in next_goal.primary_invariants:
            print(f"    - {inv}")
    else:
        print("\nNo goal passes the selection gate. Nothing is recommended until facts are recorded:")
        for b in blocked:
            print(f"  {b['audit_id']:14} {b['name'][:40]:40} {b['reason']}")

    state = {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "governing_policy": "QF-SEC-POLICY-001",
        "local_only_enforced": True,
        "completed_audits": completed_ids,
        "review_status": {cid: review_status(cid) for cid in completed_ids},
        "blocked_candidates": blocked,
        "last_executed_goal": exec_report,
        "next_recommended_goal": next_payload,
    }
    serialized = json.dumps(state, indent=2, sort_keys=True)
    state["sha256"] = hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    AUDITS_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print("-" * 72)
    print(f"Ledger Written : {STATE_FILE.relative_to(ROOT_DIR)}")
    print(f"SHA-256        : {state['sha256']}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    sys.exit(main())
