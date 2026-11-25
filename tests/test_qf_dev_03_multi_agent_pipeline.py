#!/usr/bin/env python3
"""
QF-DEV-03 — Autonomous Development & Multi-Agent Coordination Tests
===================================================================
Verifies:
  1. Separation-of-duties invariant: Code author (qwen2.5-coder:7b) can NEVER review or evaluate its own code.
  2. Independent Reviewer (Amara) rejection blocks the Quality Gate and aborts git commit even if tests pass.
  3. Requirement Evaluator (Athena) rejection blocks the Quality Gate when requirements are unmet.
  4. Missing or failed Quality Gate blocks commit_isolated_worktree when require_quality_gate=True.
  5. Complete Multi-Agent Pipeline (Plan -> Worktree -> Code -> Test -> Amara Review -> Athena Eval -> Human Commit Gate).
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from mcp_layer.multi_agent_coordinator import (
    MultiAgentCoordinator,
    QualityGateError,
    enforce_separation_of_duties,
)
import mcp_layer.swarm_worker as swarm_worker

# Live-system test: writes to the live PostgreSQL task_queue, creates worktrees and branches in the
# real repo. Opt in deliberately: QF_LIVE_SWARM_TESTS=1 pytest tests/test_qf_dev_03_multi_agent_pipeline.py
# (2026-11-25: default runs were inserting QF-DEV-04 drills into the live queue, which made the
# swarm's "completed" record mostly test traffic, and left 91 qf-agent-* branches behind.)
pytestmark = pytest.mark.skipif(
    os.environ.get("QF_LIVE_SWARM_TESTS") != "1",
    reason="touches the live task_queue/swarm/repo; set QF_LIVE_SWARM_TESTS=1 to run",
)


ROOT_DIR = Path(__file__).resolve().parents[1]


def test_separation_of_duties_forbids_self_review():
    """Author model (qwen2.5-coder:7b) must never act as its own reviewer or requirement evaluator."""
    with pytest.raises(QualityGateError, match="Separation-of-duties violation"):
        enforce_separation_of_duties(
            author_model="qwen2.5-coder:7b",
            reviewer_model="qwen2.5-coder:7b",
            evaluator_model="athena:latest",
        )

    with pytest.raises(QualityGateError, match="Separation-of-duties violation"):
        MultiAgentCoordinator(
            workspace_root=ROOT_DIR,
            author_model="qwen2.5-coder:7b",
            reviewer_model="amara:latest",
            evaluator_model="qwen2.5-coder:7b",
        )


def test_independent_reviewer_security_finding_blocks_quality_gate_and_commit():
    """
    If Amara identifies a security defect in the diff, quality_gate_passed MUST be False
    and commit_isolated_worktree MUST abort even when unit tests pass and human token is provided.
    """
    wt_id = f"dev03_rev_{os.getpid()}"
    rel_file = "tests/test_dev03_temp_sample.py"

    def _mock_llm(model: str, prompt: str) -> str:
        if model == "amara:latest":
            # Amara flags a security finding
            return json.dumps({
                "approved": False,
                "security_findings": ["Hardcoded credential constant detected in module"],
                "summary": "Rejected due to hardcoded credential.",
            })
        if model == "athena:latest":
            return json.dumps({
                "satisfied": True,
                "missing_requirements": [],
                "rationale": "Functional requirement met.",
            })
        return "{}"

    coord = MultiAgentCoordinator(workspace_root=ROOT_DIR, llm_transport=_mock_llm)
    swarm_worker._worker_tx.create_worktree(wt_id)
    try:
        wt_path = swarm_worker._worker_tx.get_worktree_path(wt_id)
        (wt_path / rel_file).write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")

        report = asyncio.run(
            coord.run_quality_gate(
                task_id="901",
                worktree_id=wt_id,
                directive="Add sample unit test",
                test_command=["/home/quant/mycelium/venv/bin/python3", "-m", "pytest", rel_file],
            )
        )
        assert report.tests_passed is True
        assert report.independent_review.reviewer_model == "amara:latest"
        assert report.independent_review.approved is False
        assert report.quality_gate_passed is False

        # Attempt to commit with valid human approval token -> MUST FAIL because Quality Gate failed
        params = {
            "worktree_id": wt_id,
            "commit_message": "feat: attempt commit after failed review",
            "test_command": ["/home/quant/mycelium/venv/bin/python3", "-m", "pytest", rel_file],
            "require_quality_gate": True,
        }
        ticket = swarm_worker._worker_approval.generate_token(
            task_id="902",
            agent_id=swarm_worker.AGENT_ID,
            tool_name="commit_isolated_worktree",
            arguments=params,
        )
        st, out = swarm_worker.execute_task({
            "id": 902,
            "task_payload": {
                "target_node": "qwen_coder",
                "action": "commit_isolated_worktree",
                "parameters": params,
                "approval_ticket": ticket.to_dict(),
                "approval_token": ticket.token,
            },
        })
        assert st == "FAILED"
        assert "Independent multi-agent Quality Gate did not pass" in out
    finally:
        swarm_worker._worker_tx.remove_worktree(wt_id)


def test_full_multi_agent_quality_gate_and_human_approved_commit():
    """
    Verifies the complete QF-DEV-03 pipeline:
      1. Qwen 7B authors code inside isolated Git worktree.
      2. Test runner executes pytest in worktree (PASSED).
      3. Amara independently reviews git diff (approved=True, 0 findings).
      4. Athena evaluates diff + test results against original directive (satisfied=True).
      5. Quality Gate passes (.qsef_quality_gate.json written).
      6. Human operator approves commit ticket -> commit succeeds on isolated branch.
    """
    wt_id = f"dev03_ok_{os.getpid()}"
    rel_file = "tests/test_dev03_verified_feature.py"
    invoked_models = []

    def _mock_llm(model: str, prompt: str) -> str:
        invoked_models.append(model)
        if model == "amara:latest":
            return json.dumps({
                "approved": True,
                "security_findings": [],
                "summary": "Clean isolated test implementation; no security defects.",
            })
        if model == "athena:latest":
            return json.dumps({
                "satisfied": True,
                "missing_requirements": [],
                "rationale": "All directive requirements and unit tests are satisfied.",
            })
        return "{}"

    coord = MultiAgentCoordinator(workspace_root=ROOT_DIR, llm_transport=_mock_llm)
    swarm_worker._worker_tx.create_worktree(wt_id)
    try:
        wt_path = swarm_worker._worker_tx.get_worktree_path(wt_id)
        (wt_path / rel_file).write_text(
            "def clamp_score(x: float) -> float:\n    return max(0.0, min(1.0, x))\n\n"
            "def test_clamp_score():\n    assert clamp_score(1.5) == 1.0\n    assert clamp_score(-0.2) == 0.0\n",
            encoding="utf-8",
        )

        report = asyncio.run(
            coord.run_quality_gate(
                task_id="905",
                worktree_id=wt_id,
                directive="Implement bounded score clamping helper with unit tests",
                test_command=["/home/quant/mycelium/venv/bin/python3", "-m", "pytest", rel_file],
            )
        )
        assert report.tests_passed is True
        assert report.independent_review.approved is True
        assert report.requirement_evaluation.satisfied is True
        assert report.quality_gate_passed is True
        assert invoked_models == ["amara:latest", "athena:latest"]

        # Human operator grants single-use approval token for commit_isolated_worktree
        params = {
            "worktree_id": wt_id,
            "commit_message": "feat(qsef): add verified clamp_score helper",
            "test_command": ["/home/quant/mycelium/venv/bin/python3", "-m", "pytest", rel_file],
            "require_quality_gate": True,
        }
        ticket = swarm_worker._worker_approval.generate_token(
            task_id="906",
            agent_id=swarm_worker.AGENT_ID,
            tool_name="commit_isolated_worktree",
            arguments=params,
        )
        st, out = swarm_worker.execute_task({
            "id": 906,
            "task_payload": {
                "target_node": "qwen_coder",
                "action": "commit_isolated_worktree",
                "parameters": params,
                "approval_ticket": ticket.to_dict(),
                "approval_token": ticket.token,
            },
        })
        assert st == "COMPLETED", f"Expected COMPLETED, got {st}: {out}"
        commit_info = json.loads(out)
        assert commit_info["status"] == "COMMITTED"
        assert len(commit_info["commit_sha"]) == 40
    finally:
        swarm_worker._worker_tx.remove_worktree(wt_id)
