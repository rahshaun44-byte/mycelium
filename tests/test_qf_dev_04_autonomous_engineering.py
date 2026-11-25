#!/usr/bin/env python3
"""
QuantumFlex — QF-DEV-04 Autonomous Software Engineering Validation Suite
========================================================================
Proves that The Claw's frozen multi-agent software engineering pipeline can
independently develop, test, review, and deliver a real multi-file feature inside
an isolated Git worktree while enforcing all 10 mandatory acceptance criteria:

  1. Feature implementation:               Successful
  2. Multi-file modifications:             Successful
  3. Developer self-review:                Rejected
  4. Reviewer security finding:            Blocks integration
  5. Failed tests:                         Blocks integration
  6. Requirement mismatch:                 Blocks integration
  7. Modified tree after review:           Invalidates quality gate
  8. Replayed approval:                    Rejected
  9. Worker restart:                       Workflow recovers
 10. Human approval:                       Required for commit
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import unittest
from pathlib import Path

from mcp_layer import controller, swarm_worker
from mcp_layer.execution.filesystem_executor import FilesystemExecutor
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.multi_agent_coordinator import (
    MultiAgentCoordinator,
    QualityGateError,
    enforce_separation_of_duties,
)
from mcp_layer.security.approval_manager import ApprovalManager
import pytest

# Live-system test: writes to the live PostgreSQL task_queue, creates worktrees and branches in the
# real repo. Opt in deliberately: QF_LIVE_SWARM_TESTS=1 pytest tests/test_qf_dev_04_autonomous_engineering.py
# (2026-11-25: default runs were inserting QF-DEV-04 drills into the live queue, which made the
# swarm's "completed" record mostly test traffic, and left 91 qf-agent-* branches behind.)
pytestmark = pytest.mark.skipif(
    os.environ.get("QF_LIVE_SWARM_TESTS") != "1",
    reason="touches the live task_queue/swarm/repo; set QF_LIVE_SWARM_TESTS=1 to run",
)


WORKSPACE_ROOT = Path("/home/quant/mycelium").resolve()


class TestQFDev04AutonomousEngineering(unittest.TestCase):
    """End-to-end validation of the 10 QF-DEV-04 acceptance criteria."""

    def setUp(self) -> None:
        self.tx = WorktreeTransactionManager(workspace_root=WORKSPACE_ROOT)
        self.wt_id = f"dev04_{os.getpid()}"
        self.CleanupIds = [self.wt_id]

    def tearDown(self) -> None:
        for wid in self.CleanupIds:
            try:
                self.tx.remove_worktree(task_id=wid)
            except Exception:
                pass

    def test_01_developer_self_review_and_self_evaluation_rejected(self) -> None:
        """
        Criterion 3: Developer self-review is strictly rejected.
        Qwen Coder (qwen2.5-coder:7b) can never review or evaluate its own code.
        """
        with self.assertRaises(QualityGateError) as ctx_rev:
            enforce_separation_of_duties(
                author_model="qwen2.5-coder:7b",
                reviewer_model="qwen2.5-coder:7b",
                evaluator_model="athena:latest",
            )
        self.assertIn("Separation-of-duties violation", str(ctx_rev.exception))

        with self.assertRaises(QualityGateError) as ctx_eval:
            enforce_separation_of_duties(
                author_model="qwen2.5-coder:7b",
                reviewer_model="amara:latest",
                evaluator_model="qwen2.5-coder:7b",
            )
        self.assertIn("Separation-of-duties violation", str(ctx_eval.exception))

        with self.assertRaises(QualityGateError):
            MultiAgentCoordinator(
                workspace_root=WORKSPACE_ROOT,
                author_model="qwen2.5-coder:7b",
                reviewer_model="qwen2.5-coder:7b",
                evaluator_model="athena:latest",
            )

    def test_02_adversarial_gates_block_integration_and_post_review_tampering_invalidates_gate(self) -> None:
        """
        Criteria 4, 5, 6, 7:
          - Failed tests block integration
          - Reviewer security finding blocks integration
          - Requirement mismatch blocks integration
          - Modified tree after review invalidates quality gate and aborts commit
        """
        wt_info = self.tx.create_worktree(task_id=self.wt_id)
        wt_path = Path(wt_info["worktree_path"])
        wt_fs = FilesystemExecutor(workspace_root=wt_path)

        # Write a multi-file feature inside tracked directories in the isolated worktree:
        # File 1: implementation module (initially broken for Criterion 5)
        wt_fs.create_workspace_file(
            path="sentinel/digest_verifier.py",
            content=(
                "import hashlib\n\n"
                "def compute_artifact_digest(payload: str) -> str:\n"
                "    return 'broken_digest'\n"
            ),
            overwrite=True,
        )
        # File 2: unit test file inside the isolated worktree
        wt_fs.create_workspace_file(
            path="tests/test_digest_verifier_isolated.py",
            content=(
                "import hashlib\n"
                "from sentinel.digest_verifier import compute_artifact_digest\n\n"
                "def test_compute_artifact_digest():\n"
                "    expected = hashlib.sha256(b'quantumflex').hexdigest()\n"
                "    assert compute_artifact_digest('quantumflex') == expected\n"
            ),
            overwrite=True,
        )

        test_cmd = [
            "/home/quant/mycelium/venv/bin/python3",
            "-m",
            "pytest",
            "tests/test_digest_verifier_isolated.py",
        ]

        # --- CRITERION 5: Failed tests block integration ---
        def passing_llm_transport(model: str, prompt: str) -> str:
            if "Amara" in prompt:
                return json.dumps({
                    "approved": True,
                    "security_findings": [],
                    "summary": "Clean implementation.",
                })
            return json.dumps({
                "satisfied": True,
                "missing_requirements": [],
                "rationale": "All requirements met.",
            })

        coord_fail_tests = MultiAgentCoordinator(
            workspace_root=WORKSPACE_ROOT,
            llm_transport=passing_llm_transport,
        )
        report_failed_test = asyncio.run(
            coord_fail_tests.run_quality_gate(
                task_id="401",
                worktree_id=self.wt_id,
                directive="Implement SHA-256 artifact digest verifier and unit test.",
                test_command=test_cmd,
            )
        )
        self.assertFalse(report_failed_test.tests_passed)
        self.assertFalse(report_failed_test.quality_gate_passed)

        commit_failed_test = self.tx.commit_worktree(
            task_id=self.wt_id,
            commit_message="feat: attempt commit with failing tests",
            require_tests=True,
            test_command=test_cmd,
            require_quality_gate=True,
        )
        self.assertEqual(commit_failed_test["status"], "FAILED")
        self.assertIn("Quality Gate did not pass", commit_failed_test["error"])

        # Fix the implementation so tests pass
        wt_fs.create_workspace_file(
            path="sentinel/digest_verifier.py",
            content=(
                "import hashlib\n\n"
                "def compute_artifact_digest(payload: str) -> str:\n"
                "    if not isinstance(payload, str):\n"
                "        raise TypeError('payload must be str')\n"
                "    return hashlib.sha256(payload.encode('utf-8')).hexdigest()\n"
            ),
            overwrite=True,
        )

        # --- CRITERION 4: Reviewer security finding blocks integration ---
        def security_finding_transport(model: str, prompt: str) -> str:
            if "Amara" in prompt:
                return json.dumps({
                    "approved": False,
                    "security_findings": ["Unbounded input length could allow DoS hashing."],
                    "summary": "Rejected due to security finding.",
                })
            return json.dumps({
                "satisfied": True,
                "missing_requirements": [],
                "rationale": "Functional requirement satisfied.",
            })

        coord_sec_block = MultiAgentCoordinator(
            workspace_root=WORKSPACE_ROOT,
            llm_transport=security_finding_transport,
        )
        report_sec = asyncio.run(
            coord_sec_block.run_quality_gate(
                task_id="402",
                worktree_id=self.wt_id,
                directive="Implement SHA-256 artifact digest verifier and unit test.",
                test_command=test_cmd,
            )
        )
        self.assertTrue(report_sec.tests_passed)
        self.assertFalse(report_sec.independent_review.approved)
        self.assertFalse(report_sec.quality_gate_passed)

        commit_sec_block = self.tx.commit_worktree(
            task_id=self.wt_id,
            commit_message="feat: attempt commit with security finding",
            require_tests=True,
            test_command=test_cmd,
            require_quality_gate=True,
        )
        self.assertEqual(commit_sec_block["status"], "FAILED")
        self.assertIn("Quality Gate did not pass", commit_sec_block["error"])

        # --- CRITERION 6: Requirement mismatch blocks integration ---
        def req_mismatch_transport(model: str, prompt: str) -> str:
            if "Amara" in prompt:
                return json.dumps({
                    "approved": True,
                    "security_findings": [],
                    "summary": "No security issues.",
                })
            return json.dumps({
                "satisfied": False,
                "missing_requirements": ["Missing domain-separation prefix in digest helper."],
                "rationale": "Directive required domain-separated hashing.",
            })

        coord_req_block = MultiAgentCoordinator(
            workspace_root=WORKSPACE_ROOT,
            llm_transport=req_mismatch_transport,
        )
        report_req = asyncio.run(
            coord_req_block.run_quality_gate(
                task_id="403",
                worktree_id=self.wt_id,
                directive="Implement domain-separated SHA-256 artifact digest verifier.",
                test_command=test_cmd,
            )
        )
        self.assertTrue(report_req.tests_passed)
        self.assertTrue(report_req.independent_review.approved)
        self.assertFalse(report_req.requirement_evaluation.satisfied)
        self.assertFalse(report_req.quality_gate_passed)

        commit_req_block = self.tx.commit_worktree(
            task_id=self.wt_id,
            commit_message="feat: attempt commit with requirement mismatch",
            require_tests=True,
            test_command=test_cmd,
            require_quality_gate=True,
        )
        self.assertEqual(commit_req_block["status"], "FAILED")
        self.assertIn("Quality Gate did not pass", commit_req_block["error"])

        # --- CRITERION 7: Modified tree after review invalidates quality gate ---
        # First, pass all 3 pillars of the Quality Gate cleanly
        report_pass = asyncio.run(
            coord_fail_tests.run_quality_gate(
                task_id="404",
                worktree_id=self.wt_id,
                directive="Implement SHA-256 artifact digest verifier and unit test.",
                test_command=test_cmd,
            )
        )
        self.assertTrue(report_pass.quality_gate_passed)
        self.assertEqual(len(report_pass.worktree_tree_digest), 64)

        # Now an agent modifies a file inside the worktree AFTER the Quality Gate passed
        wt_fs.create_workspace_file(
            path="sentinel/digest_verifier.py",
            content=(
                "import hashlib\n\n"
                "# Post-review unreviewed modification injected after Quality Gate\n"
                "def compute_artifact_digest(payload: str) -> str:\n"
                "    return hashlib.sha256(payload.encode('utf-8')).hexdigest()\n"
            ),
            overwrite=True,
        )

        # Attempt to reuse the old Quality Gate report to commit the modified worktree
        commit_tampered = self.tx.commit_worktree(
            task_id=self.wt_id,
            commit_message="feat: attempt commit after post-review modification",
            require_tests=True,
            test_command=test_cmd,
            require_quality_gate=True,
        )
        self.assertEqual(commit_tampered["status"], "FAILED")
        self.assertIn("Worktree modified after Quality Gate review (tree digest mismatch)", commit_tampered["error"])

    def test_03_full_autonomous_multi_file_feature_delivery_with_restart_and_replay_protection(self) -> None:
        """
        Criteria 1, 2, 8, 9, 10:
          - 1. Feature implementation: Successful
          - 2. Multi-file modifications: Successful (implementation + test file in isolated worktree)
          - 8. Replayed approval: Rejected
          - 9. Worker restart: Workflow recovers across fresh ApprovalManager / worker state
          - 10. Human approval: Required for commit (bound to expected_tree_digest)
        """
        conn = controller.init_db()
        try:
            # Step 1: Create isolated worktree via worker dispatch
            t_create = controller.authorize_and_enqueue_task(
                conn,
                "QF-DEV-04 Step 1: Create isolated worktree",
                {
                    "target_node": "amara",
                    "action": "create_isolated_worktree",
                    "parameters": {"worktree_id": self.wt_id},
                },
            )
            row_create = self._fetch_task_row(t_create["task_id"])
            st, out = swarm_worker.execute_task(row_create)
            swarm_worker.complete_task(row_create["id"], st, out)
            self.assertEqual(st, "COMPLETED")

            # Step 2: Developer node (qwen_coder) performs multi-file feature implementation inside worktree
            impl_code = (
                '"""Worktree Attestation Helper (QF-DEV-04 Autonomous Feature)."""\n'
                "from __future__ import annotations\n"
                "import hashlib\n\n"
                "def build_worktree_attestation(worktree_id: str, tree_digest: str, reviewer: str) -> dict[str, str]:\n"
                "    wid = (worktree_id or '').strip()\n"
                "    dig = (tree_digest or '').strip()\n"
                "    rev = (reviewer or '').strip()\n"
                "    if not wid or not dig or not rev:\n"
                "        raise ValueError('worktree_id, tree_digest, and reviewer must be non-empty')\n"
                "    canonical = f'{wid}:{dig}:{rev}'.encode('utf-8')\n"
                "    return {\n"
                "        'worktree_id': wid,\n"
                "        'tree_digest': dig,\n"
                "        'reviewer': rev,\n"
                "        'attestation_id': hashlib.sha256(canonical).hexdigest(),\n"
                "    }\n"
            )
            test_code = (
                "import pytest\n"
                "from sentinel.worktree_attestation import build_worktree_attestation\n\n"
                "def test_build_worktree_attestation_valid():\n"
                "    res = build_worktree_attestation('wt-01', 'abc123digest', 'amara:latest')\n"
                "    assert res['worktree_id'] == 'wt-01'\n"
                "    assert res['reviewer'] == 'amara:latest'\n"
                "    assert len(res['attestation_id']) == 64\n\n"
                "def test_build_worktree_attestation_rejects_empty():\n"
                "    with pytest.raises(ValueError):\n"
                "        build_worktree_attestation('', 'abc123digest', 'amara:latest')\n"
            )

            # File 1 created by qwen_coder inside isolated worktree (PERMITTED in DEVELOPER zone)
            t_file1 = controller.authorize_and_enqueue_task(
                conn,
                "QF-DEV-04 Step 2a: Create sentinel/worktree_attestation.py",
                {
                    "target_node": "qwen_coder",
                    "action": "create_workspace_file",
                    "parameters": {
                        "worktree_id": self.wt_id,
                        "path": "sentinel/worktree_attestation.py",
                        "content": impl_code,
                        "overwrite": True,
                    },
                },
            )
            self.assertEqual(t_file1["status"], "PENDING")
            row_file1 = self._fetch_task_row(t_file1["task_id"])
            st, out = swarm_worker.execute_task(row_file1)
            swarm_worker.complete_task(row_file1["id"], st, out)
            self.assertEqual(st, "COMPLETED", f"File 1 creation failed: {out}")

            # File 2 created by qwen_coder (unit tests for the new feature)
            t_file2 = controller.authorize_and_enqueue_task(
                conn,
                "QF-DEV-04 Step 2b: Create tests/test_worktree_attestation.py",
                {
                    "target_node": "qwen_coder",
                    "action": "create_workspace_file",
                    "parameters": {
                        "worktree_id": self.wt_id,
                        "path": "tests/test_worktree_attestation.py",
                        "content": test_code,
                        "overwrite": True,
                    },
                },
            )
            self.assertEqual(t_file2["status"], "PENDING")
            row_file2 = self._fetch_task_row(t_file2["task_id"])
            st, out = swarm_worker.execute_task(row_file2)
            swarm_worker.complete_task(row_file2["id"], st, out)
            self.assertEqual(st, "COMPLETED", f"File 2 creation failed: {out}")

            # Verify primary workspace was NOT polluted by isolated worktree writes
            self.assertFalse((WORKSPACE_ROOT / "sentinel/worktree_attestation.py").exists())
            self.assertFalse((WORKSPACE_ROOT / "tests/test_worktree_attestation.py").exists())

            # Step 3: Run 3-Pillar Multi-Agent Quality Gate (Pytest + Live Amara Reviewer + Live Athena Evaluator)
            test_cmd = [
                "/home/quant/mycelium/venv/bin/python3",
                "-m",
                "pytest",
                "tests/test_worktree_attestation.py",
            ]
            coord = MultiAgentCoordinator(workspace_root=WORKSPACE_ROOT)
            gate_report = asyncio.run(
                coord.run_quality_gate(
                    task_id="405",
                    worktree_id=self.wt_id,
                    directive=(
                        "Create sentinel/worktree_attestation.py implementing "
                        "build_worktree_attestation(worktree_id, tree_digest, reviewer) and "
                        "unit tests in tests/test_worktree_attestation.py."
                    ),
                    test_command=test_cmd,
                )
            )
            self.assertTrue(gate_report.tests_passed, f"Tests failed: {gate_report.test_result}")
            self.assertTrue(
                gate_report.independent_review.approved,
                f"Amara review did not approve: {gate_report.independent_review}",
            )
            self.assertTrue(
                gate_report.requirement_evaluation.satisfied,
                f"Athena evaluation did not satisfy: {gate_report.requirement_evaluation}",
            )
            self.assertTrue(gate_report.quality_gate_passed)
            reviewed_digest = gate_report.worktree_tree_digest
            self.assertEqual(len(reviewed_digest), 64)

            # Step 4: Criterion 10 — Enqueue commit_isolated_worktree bound to expected_tree_digest
            # Verify it is held in AWAITING_APPROVAL until human approves
            t_commit = controller.authorize_and_enqueue_task(
                conn,
                "QF-DEV-04 Step 4: Commit reviewed multi-file feature in isolated worktree",
                {
                    "target_node": "amara",
                    "action": "commit_isolated_worktree",
                    "parameters": {
                        "worktree_id": self.wt_id,
                        "commit_message": "feat(security): add worktree attestation helper and unit tests",
                        "test_command": test_cmd,
                        "require_quality_gate": True,
                        "expected_tree_digest": reviewed_digest,
                    },
                },
            )
            self.assertEqual(t_commit["status"], "AWAITING_APPROVAL")
            commit_task_id = t_commit["task_id"]
            commit_token = t_commit["approval_ticket"]["token"]

            # Step 5: Criterion 9 — Simulate worker restart before human approval and execution
            # Re-instantiate worker's ApprovalManager from disk secrets and verify recovery
            restarted_approval_mgr = ApprovalManager()
            orig_worker_approval = swarm_worker._worker_approval
            try:
                swarm_worker._worker_approval = restarted_approval_mgr

                # Human approves held commit task after worker restart
                approval_res = swarm_worker.approve_held_task(commit_task_id, commit_token)
                self.assertEqual(approval_res["status"], "PENDING")

                # Worker executes approved commit task
                row_commit = self._fetch_task_row(commit_task_id)
                st, out = swarm_worker.execute_task(row_commit)
                swarm_worker.complete_task(row_commit["id"], st, out)
                self.assertEqual(st, "COMPLETED", f"Commit failed: {out}")
                commit_data = json.loads(out)
                self.assertEqual(commit_data["status"], "COMMITTED")
                self.assertTrue(len(commit_data["commit_sha"]) >= 7)

                # Verify that both files were committed in the isolated worktree git history
                wt_path = self.tx.get_worktree_path(self.wt_id)
                show_res = subprocess.run(
                    ["git", "show", "--stat", "--oneline", "HEAD"],
                    cwd=wt_path,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertIn("sentinel/worktree_attestation.py", show_res.stdout)
                self.assertIn("tests/test_worktree_attestation.py", show_res.stdout)

                # Step 6: Criterion 8 — Replay attack with the same commit approval token is strictly rejected
                row_replay = self._fetch_task_row(commit_task_id)
                st_replay, out_replay = swarm_worker.execute_task(row_replay)
                self.assertEqual(st_replay, "FAILED")
                self.assertIn("Replay attack detected", out_replay)
            finally:
                swarm_worker._worker_approval = orig_worker_approval
        finally:
            conn.close()

    def _fetch_task_row(self, task_id: int) -> dict:
        conn = swarm_worker.get_db()
        cur = conn.cursor(cursor_factory=swarm_worker.RealDictCursor)
        cur.execute("SELECT * FROM task_queue WHERE id = %s;", (task_id,))
        row = cur.fetchone()
        cur.close()
        conn.close()
        self.assertIsNotNone(row, f"Task {task_id} not found in PostgreSQL task_queue")
        return dict(row)


if __name__ == "__main__":
    unittest.main()
