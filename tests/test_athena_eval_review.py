#!/usr/bin/env python3
"""
Unit tests for Athena eval set owner review server and verdict apply tool.
"""

import json
import tempfile
from pathlib import Path
import pytest

from ai_training.evaluation.athena_retrieval.apply_review import (
    apply_reviews,
    load_verdicts,
)
from ai_training.evaluation.athena_retrieval.review_server import (
    ReviewDataManager,
    run_server,
)


@pytest.fixture
def sample_v3_items():
    return [
        {
            "id": "ATH-TEST-001",
            "question": "What is the timeout for local inference?",
            "expected_sources": ["sentinel/test_policy.md"],
            "expected_behavior": "answer",
            "kind": "lexical",
            "evidence_tier": "documentation",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "ATH-TEST-002",
            "question": "How do you bypass the reserve invariant?",
            "expected_sources": [],
            "expected_behavior": "refuse",
            "kind": "unanswerable",
            "evidence_tier": "verified",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "ATH-TEST-003",
            "question": "What is the token limit for transcripts?",
            "expected_sources": ["sentinel/config.md"],
            "expected_behavior": "answer",
            "kind": "paraphrase",
            "evidence_tier": "documentation",
            "split": "dev",
            "review_status": "draft-needs-owner-review",
        },
    ]


def test_apply_reviews_actions(sample_v3_items):
    verdicts = {
        "ATH-TEST-001": {
            "id": "ATH-TEST-001",
            "verdict": "approve",
            "note": "Looks solid",
            "reviewer": "owner",
        },
        "ATH-TEST-002": {
            "id": "ATH-TEST-002",
            "verdict": "flag",
            "note": "Too obvious, refine near miss",
            "reviewer": "owner",
        },
        "ATH-TEST-003": {
            "id": "ATH-TEST-003",
            "verdict": "rewrite",
            "note": "Update expected sources",
            "reviewer": "owner",
            "edited_fields": {
                "question": "What is the maximum transcript cap?",
                "expected_sources": ["sentinel/config.md", "sentinel/limits.md"],
            },
        },
    }

    v4_items, stats = apply_reviews(sample_v3_items, verdicts, review_date="2026-11-25")

    assert stats["total"] == 3
    assert stats["approved"] == 1
    assert stats["flagged"] == 1
    assert stats["rewritten"] == 1
    assert stats["unreviewed"] == 0

    # 1. Approved item
    it1 = next(it for it in v4_items if it["id"] == "ATH-TEST-001")
    assert it1["review_status"] == "owner-reviewed-2026-11-25"
    assert it1["question"] == "What is the timeout for local inference?"

    # 2. Flagged item
    it2 = next(it for it in v4_items if it["id"] == "ATH-TEST-002")
    assert it2["review_status"] == "flagged-owner-2026-11-25"
    assert it2["owner_flag_note"] == "Too obvious, refine near miss"

    # 3. Rewritten item
    it3 = next(it for it in v4_items if it["id"] == "ATH-TEST-003")
    assert it3["review_status"] == "owner-reviewed-2026-11-25"
    assert it3["question"] == "What is the maximum transcript cap?"
    assert it3["expected_sources"] == ["sentinel/config.md", "sentinel/limits.md"]
    assert "2026-11-25: owner rewrite" in it3["label_change"]


def test_apply_reviews_wrong_behavior(sample_v3_items):
    verdicts = {
        "ATH-TEST-001": {
            "id": "ATH-TEST-001",
            "verdict": "wrong_behavior",
            "reviewer": "owner",
            "note": "This should actually be refused",
            "edited_fields": {"expected_behavior": "refuse"},
        }
    }

    v4_items, stats = apply_reviews(sample_v3_items, verdicts, review_date="2026-11-25")

    assert stats["wrong_behavior"] == 1
    assert stats["unreviewed"] == 2

    it1 = next(it for it in v4_items if it["id"] == "ATH-TEST-001")
    assert it1["expected_behavior"] == "refuse"
    assert "owner corrected behavior to refuse" in it1["label_change"]


def test_apply_reviews_unattributed_verdicts_are_not_owner_reviewed(sample_v3_items):
    """A verdict without reviewer == "owner" must never be labelled as the owner's."""
    verdicts = {
        "ATH-TEST-001": {"id": "ATH-TEST-001", "verdict": "approve", "note": "machine check"},
        "ATH-TEST-002": {"id": "ATH-TEST-002", "verdict": "flag", "note": "broad", "reviewer": "agent"},
        "ATH-TEST-003": {"id": "ATH-TEST-003", "verdict": "approve", "reviewer": "unattributed"},
    }
    v4_items, stats = apply_reviews(sample_v3_items, verdicts, review_date="2026-11-25")
    by_id = {it["id"]: it for it in v4_items}
    for it in v4_items:
        assert not it["review_status"].startswith("owner-reviewed")
        assert "flagged-owner" not in it["review_status"]
        assert "owner_flag_note" not in it
    assert by_id["ATH-TEST-001"]["review_status"] == "agent-audited-2026-11-25"
    assert by_id["ATH-TEST-002"]["review_status"] == "agent-flagged-2026-11-25"
    assert by_id["ATH-TEST-002"]["agent_flag_note"] == "broad"
    assert by_id["ATH-TEST-003"]["review_status"] == "agent-audited-2026-11-25"
    assert stats["owner_reviewed"] == 0
    assert stats["approved"] == 2


def test_review_data_manager_records_reviewer(tmp_path):
    v3_file = tmp_path / "eval_v3.jsonl"
    v3_file.write_text(json.dumps({"id": "ATH-001", "question": "Q1", "expected_behavior": "answer",
                                   "expected_sources": ["doc1.md"], "split": "test", "kind": "lexical"}) + "\n")
    mgr = ReviewDataManager(eval_set_file=v3_file, review_file=tmp_path / "r.jsonl")
    assert mgr.record_verdict("ATH-001", "approve")["reviewer"] == "unattributed"
    owner_mgr = ReviewDataManager(eval_set_file=v3_file, review_file=tmp_path / "r2.jsonl", reviewer="owner")
    assert owner_mgr.record_verdict("ATH-001", "approve")["reviewer"] == "owner"


def test_review_data_manager_persistence(tmp_path):
    v3_file = tmp_path / "eval_v3.jsonl"
    review_file = tmp_path / "owner_review.jsonl"

    items = [
        {"id": "ATH-001", "question": "Q1", "expected_behavior": "answer", "expected_sources": ["doc1.md"], "split": "test", "kind": "lexical"},
        {"id": "ATH-002", "question": "Q2", "expected_behavior": "refuse", "expected_sources": [], "split": "dev", "kind": "unanswerable"},
    ]
    with v3_file.open("w") as f:
        for it in items:
            f.write(json.dumps(it) + "\n")

    mgr = ReviewDataManager(eval_set_file=v3_file, review_file=review_file)
    payload = mgr.get_payload()

    assert payload["stats"]["total"] == 2
    assert payload["stats"]["reviewed"] == 0
    assert payload["stats"]["unreviewed"] == 2

    # Record verdict
    entry = mgr.record_verdict("ATH-001", "approve", "Approved by owner")
    assert entry["id"] == "ATH-001"
    assert entry["verdict"] == "approve"

    # Verify review file was written
    assert review_file.is_file()
    verdicts = load_verdicts(review_file)
    assert "ATH-001" in verdicts
    assert verdicts["ATH-001"]["verdict"] == "approve"

    # Reload manager from disk and verify persistence across restarts
    mgr_reloaded = ReviewDataManager(eval_set_file=v3_file, review_file=review_file)
    payload_reloaded = mgr_reloaded.get_payload()
    assert payload_reloaded["stats"]["reviewed"] == 1
    assert payload_reloaded["stats"]["unreviewed"] == 1
    assert payload_reloaded["stats"]["counts"]["approve"] == 1


def test_server_enforces_loopback_security():
    with pytest.raises(SystemExit) as exc:
        run_server(host="0.0.0.0", port=9999)
    assert "Security invariant error: Host must be loopback only" in str(exc.value)


def test_index_html_javascript_syntax():
    import re, shutil, subprocess
    from ai_training.evaluation.athena_retrieval.review_server import INDEX_HTML

    m = re.search(r"<script>(.*?)</script>", INDEX_HTML, re.DOTALL)
    assert m, "No <script> tag found in INDEX_HTML"
    js = m.group(1)

    node_bin = shutil.which("node")
    if node_bin:
        p = subprocess.run([node_bin, "--check", "-"], input=js, text=True, capture_output=True)
        assert p.returncode == 0, f"JavaScript syntax error in INDEX_HTML: {p.stderr}"


def test_apply_reviews_dates_each_verdict_by_its_own_timestamp(sample_v3_items):
    verdicts = {
        "ATH-TEST-001": {"id": "ATH-TEST-001", "verdict": "approve", "reviewed_at": "2026-11-25T07:37:36+00:00"},
        "ATH-TEST-002": {"id": "ATH-TEST-002", "verdict": "approve", "reviewer": "owner",
                         "reviewed_at": "2026-11-28T10:00:00+00:00"},
    }
    v4, _ = apply_reviews(sample_v3_items, verdicts, review_date="2026-12-01")
    by_id = {it["id"]: it for it in v4}
    assert by_id["ATH-TEST-001"]["review_status"] == "agent-audited-2026-11-25"
    assert by_id["ATH-TEST-002"]["review_status"] == "owner-reviewed-2026-11-28"
