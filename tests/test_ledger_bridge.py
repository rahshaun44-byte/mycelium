"""Phase 2 part 3: the bridge from verified telemetry to the evidence engine's ledger."""

import json
import os
import stat

import pytest

from src.ledger_bridge import LedgerBridge

ROOT = "a" * 64


class FakeEngine:
    """Speaks the engine's line protocol: TELEMETRY| appends once; STATUS returns the root."""

    def __init__(self):
        self.up = True
        self.seen = set()
        self.calls = []
        self.reject_sig = False
        self.no_key = False

    def __call__(self, line):
        self.calls.append(line)
        if not self.up:
            raise ConnectionRefusedError("engine down")
        if line == "STATUS":
            return f"ACK|ACTIVE|{ROOT}"
        if self.no_key:
            return "ERR|SECURITY BREACH: Node missing harvester public key. Cannot verify telemetry."
        if self.reject_sig:
            return "ERR|Invalid telemetry proof or signature verification failed"
        eid = line.split("|", 2)[1]
        if eid in self.seen:
            return "ERR|SECURITY VIOLATION: Attempted to overwrite locked evidence."
        self.seen.add(eid)
        return "ACK|EVIDENCE_ACCEPTED"


def _env(eid):
    return {"v": 1, "key_id": "k", "event_id": eid, "signed": f"{eid}|{{\"event_id\":\"{eid}\"}}", "sig": "00" * 64}


@pytest.fixture
def setup(tmp_path):
    eng = FakeEngine()
    anchors = []
    bridge = LedgerBridge(eng, tmp_path / "ledger_outbox.jsonl", record_anchor=lambda e, r: anchors.append((e, r)))
    return eng, anchors, bridge, tmp_path / "ledger_outbox.jsonl"


def test_accepted_pulse_is_anchored_with_root(setup):
    eng, anchors, bridge, _ = setup
    assert bridge.submit(_env("e1")) == "anchored"
    assert anchors == [("e1", ROOT)]
    assert eng.calls[0].startswith("TELEMETRY|e1|")


def test_duplicate_counts_as_already_anchored(setup):
    eng, anchors, bridge, _ = setup
    bridge.submit(_env("e1"))
    assert bridge.submit(_env("e1")) == "duplicate"
    assert len(anchors) == 1


def test_engine_down_queues_durably_then_flushes_in_order(setup):
    eng, anchors, bridge, outbox = setup
    eng.up = False
    assert bridge.submit(_env("e1")) == "queued"
    assert bridge.submit(_env("e2")) == "queued"
    assert stat.S_IMODE(os.stat(outbox).st_mode) == 0o600
    assert [json.loads(l)["event_id"] for l in outbox.read_text().splitlines()] == ["e1", "e2"]
    eng.up = True
    assert bridge.submit(_env("e3")) == "anchored"
    assert [a[0] for a in anchors] == ["e1", "e2", "e3"]
    assert not outbox.exists() or outbox.read_text() == ""


def test_outbox_survives_a_new_bridge_instance(setup, tmp_path):
    eng, anchors, bridge, outbox = setup
    eng.up = False
    bridge.submit(_env("e1"))
    eng.up = True
    again = LedgerBridge(eng, outbox, record_anchor=lambda e, r: anchors.append((e, r)))
    assert again.flush_outbox() == 1
    assert anchors == [("e1", ROOT)]


def test_engine_without_key_is_transient(setup):
    eng, anchors, bridge, outbox = setup
    eng.no_key = True
    assert bridge.submit(_env("e1")) == "queued"
    eng.no_key = False
    assert bridge.flush_outbox() == 1


def test_signature_rejection_is_permanent_and_not_queued(setup):
    eng, anchors, bridge, outbox = setup
    eng.reject_sig = True
    assert bridge.submit(_env("e1")) == "rejected"
    assert not outbox.exists() or outbox.read_text() == ""
    assert anchors == []


def test_anchor_recording_failure_does_not_lose_the_anchor(setup):
    eng, _, _, outbox = setup
    def broken(e, r):
        raise RuntimeError("db down")
    bridge = LedgerBridge(eng, outbox, record_anchor=broken)
    # The engine has the evidence; failing to record the root in AMARA must not re-queue it
    # (the engine would refuse it as a duplicate forever). It is reported, not retried.
    assert bridge.submit(_env("e1")) == "anchored_unrecorded"
    assert not outbox.exists() or outbox.read_text() == ""


def test_outbox_is_bounded(setup, tmp_path):
    eng, anchors, _, outbox = setup
    eng.up = False
    bridge = LedgerBridge(eng, outbox, record_anchor=lambda e, r: None, max_outbox=3)
    for i in range(5):
        bridge.submit(_env(f"e{i}"))
    assert len(outbox.read_text().splitlines()) == 3   # oldest dropped, loudly logged
