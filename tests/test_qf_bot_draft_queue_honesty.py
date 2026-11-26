"""The cockpit's authorization queue shows only real drafts and never claims an action ran."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_layer"))  # as qf-bot's PYTHONPATH does
orchestrator = pytest.importorskip("qf_bot.orchestrator")


def test_queue_starts_empty_no_seeded_sample_authorization():
    # AUTH-1042 "Mesh Calibration" used to be re-seeded on every qf-bot start and sat in the
    # Pixel cockpit as a permanent fake "Awaiting Pixel 11 Pro Sign-Off".
    assert orchestrator.DraftQueue().list_drafts() == []


def test_approval_says_nothing_was_executed(monkeypatch):
    monkeypatch.setattr(orchestrator, "log_memory", lambda *a, **k: None)
    q = orchestrator.DraftQueue()
    d = q.create_draft("ARIA", "t", "d", "mesh_action", {})
    res = asyncio.run(q.approve_draft(d["draft_id"]))
    assert res["draft"]["status"] == "APPROVED"
    for text in (res["message"], res["draft"]["result"]):
        assert "executed" not in text.lower().replace("not executed", "")
        assert "nothing was run" in text.lower()
