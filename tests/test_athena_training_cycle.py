"""Daily Athena training cycle (ai_training/pocket/training_cycle.py)."""
import json
import os
from pathlib import Path

from ai_training.pocket.training_cycle import (
    CycleConfig,
    apply_owner_verdicts,
    harvest_feedback,
    prune_snapshots,
    run_cycle,
)


def _w(path: Path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def _cfg(tmp_path, score=None):
    ev = tmp_path / "eval"
    ev.mkdir()
    _w(ev / "v3.jsonl", [
        {"id": "ATH-001", "question": "Q1", "expected_sources": ["a.md"], "expected_behavior": "answer"},
        {"id": "ATH-002", "question": "Q2", "expected_sources": [], "expected_behavior": "refuse"},
    ])
    _w(ev / "review.jsonl", [{"id": "ATH-001", "verdict": "approve", "note": "machine"}])
    return CycleConfig(
        eval_v3=ev / "v3.jsonl", review_file=ev / "review.jsonl", eval_v4=ev / "v4.jsonl",
        feedback_file=tmp_path / "fb.jsonl", out_dir=tmp_path / "train", snap_dir=tmp_path / "snaps",
        score=score or (lambda sets, snap: {name: {"n": len(items), "hit@1": 0.5} for name, items in sets.items()}),
        take_snapshot=lambda: (tmp_path / "snaps").mkdir(exist_ok=True) or (tmp_path / "snaps" / "athena_vectors-20991231T000000Z.db"),
    )


def test_harvest_turns_owner_ratings_into_training_material(tmp_path):
    cfg = _cfg(tmp_path)
    _w(cfg.feedback_file, [
        {"type": "exchange", "exchange_id": "e1", "question": "What is QFXK?", "answer": "A wire format.",
         "sources": ["sentinel/QFXK.md"]},
        {"type": "exchange", "exchange_id": "e2", "question": "Lid policy?", "answer": "wrong", "sources": ["x.md"]},
        {"type": "exchange", "exchange_id": "e3", "question": "Ports?", "answer": "meh", "sources": ["p.md"]},
        {"type": "exchange", "exchange_id": "e4", "question": "Agent q", "answer": "a", "sources": ["q.md"]},
        {"type": "feedback", "exchange_id": "e1", "rating": "down", "reviewer": "owner"},
        {"type": "feedback", "exchange_id": "e1", "rating": "up", "reviewer": "owner"},  # latest wins
        {"type": "feedback", "exchange_id": "e2", "rating": "down", "reviewer": "owner",
         "correction": "The lid must not suspend the node."},
        {"type": "feedback", "exchange_id": "e3", "rating": "down", "reviewer": "owner"},
        {"type": "feedback", "exchange_id": "e4", "rating": "up", "reviewer": "unattributed"},  # not the owner
    ])
    h = harvest_feedback(cfg)
    assert h == {"phone_eval": 1, "correction_proposals": 1, "needs_label": 1, "ignored_not_owner": 1}
    phone = [json.loads(l) for l in (cfg.out_dir / "phone_eval.jsonl").read_text().splitlines()]
    assert phone == [{"id": "PHN-e1", "question": "What is QFXK?", "expected_sources": ["sentinel/QFXK.md"],
                      "expected_behavior": "answer", "kind": "phone", "split": "phone",
                      "review_status": "owner-rated-up", "origin": "athena-pocket"}]
    fix = json.loads((cfg.out_dir / "correction_proposals.jsonl").read_text())
    assert fix["correction"] == "The lid must not suspend the node." and fix["status"] == "pending-owner-registry"
    assert len(fix["content_sha256"]) == 64
    for name in ("phone_eval.jsonl", "correction_proposals.jsonl", "needs_label.jsonl"):
        assert oct((cfg.out_dir / name).stat().st_mode & 0o777) == "0o600"
    # Idempotent: a second run rewrites the same material, it does not duplicate it.
    assert harvest_feedback(cfg) == h
    assert len((cfg.out_dir / "phone_eval.jsonl").read_text().splitlines()) == 1


def test_apply_owner_verdicts_rebuilds_v4_only_when_changed(tmp_path):
    cfg = _cfg(tmp_path)
    r1 = apply_owner_verdicts(cfg)
    assert r1["owner_reviewed"] == 0 and r1["written"] is True
    assert apply_owner_verdicts(cfg)["written"] is False  # same inputs, no rewrite
    with cfg.review_file.open("a") as f:
        f.write(json.dumps({"id": "ATH-002", "verdict": "approve", "reviewer": "owner"}) + "\n")
    r3 = apply_owner_verdicts(cfg)
    assert r3["owner_reviewed"] == 1 and r3["written"] is True
    v4 = {json.loads(l)["id"]: json.loads(l) for l in cfg.eval_v4.read_text().splitlines()}
    assert v4["ATH-002"]["review_status"].startswith("owner-reviewed-")
    assert v4["ATH-001"]["review_status"].startswith("agent-audited-")


def test_prune_keeps_newest_and_pinned(tmp_path):
    d = tmp_path / "snaps"
    d.mkdir()
    names = [f"athena_vectors-202611{day:02d}T000000Z.db" for day in range(1, 13)]
    for n in names:
        (d / n).write_text("x")
    removed = prune_snapshots(d, keep=3, pinned={names[0]})
    left = sorted(p.name for p in d.iterdir())
    assert left == [names[0]] + names[-3:]
    assert len(removed) == 8


def test_run_cycle_writes_status_and_trend(tmp_path):
    seen = {}

    def score(sets, snap):
        seen["sets"] = {k: len(v) for k, v in sets.items()}
        seen["snap"] = snap.name
        return {name: {"n": len(items), "hit@1": 0.75, "hit@5": 0.9, "refusal_accuracy": 0.1}
                for name, items in sets.items()}

    cfg = _cfg(tmp_path, score=score)
    _w(cfg.feedback_file, [
        {"type": "exchange", "exchange_id": "e1", "question": "Q?", "answer": "A", "sources": ["s.md"]},
        {"type": "feedback", "exchange_id": "e1", "rating": "up", "reviewer": "owner"},
    ])
    status = run_cycle(cfg)
    assert seen["sets"] == {"eval_v4": 2, "phone": 1}
    assert status["ok"] is True
    assert status["scores"]["eval_v4"]["hit@1"] == 0.75
    assert status["harvest"]["phone_eval"] == 1
    on_disk = json.loads((cfg.out_dir / "status.json").read_text())
    assert on_disk == status
    trend = (cfg.out_dir / "trend.jsonl").read_text().splitlines()
    assert len(trend) == 1 and json.loads(trend[0])["scores"]["phone"]["n"] == 1


def test_run_cycle_records_failure_instead_of_hiding_it(tmp_path):
    def broken(_sets, _snap):
        raise RuntimeError("ollama down")

    cfg = _cfg(tmp_path, score=broken)
    status = run_cycle(cfg)
    assert status["ok"] is False and "ollama down" in status["error"]
    assert json.loads((cfg.out_dir / "status.json").read_text())["ok"] is False
