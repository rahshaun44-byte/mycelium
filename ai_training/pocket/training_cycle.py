#!/usr/bin/env python3
"""Daily Athena training cycle: turn the owner's phone judgements into measured training data.

Run by athena-training-cycle.timer (daily). Steps, each idempotent:

  1. apply    owner verdicts from the Train tab -> eval_set_v4.jsonl (rewritten only if changed)
  2. harvest  owner ratings from the Ask tab ->
                phone_eval.jsonl            👍 answers become test questions (sources Athena used)
                correction_proposals.jsonl  ✏️ fixes, pending owner approval into the registry
                needs_label.jsonl           👎 without a fix: wrong, but the right source is unknown
  3. score    fresh read-only snapshot of Athena's store; HEAD search scored on v4 + phone set
  4. record   status.json (read by the phone) and one line per run in trend.jsonl

Outputs live in ~/qf-private/athena-training/ (0600; phone questions stay out of git).
Model weights are not retrained here: on this hardware that is not practical. What improves is
the yardstick, and promotion_gate.py holds every search or model change to it.
A failed run writes ok=false to status.json and exits 1, so the unit fails and qf-alert-watch
reports it.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List

REPO = Path(__file__).resolve().parents[2]
EVAL_DIR = REPO / "ai_training" / "evaluation" / "athena_retrieval"
PRIVATE = Path.home() / "qf-private"
DEFAULT_FEEDBACK = Path.home() / ".local/state/quantum-flex-mycelium/athena_pocket_feedback.jsonl"
# Snapshot cited as the baseline in ai_training/evaluation/athena_retrieval/README.md: never pruned.
PINNED_SNAPSHOTS = {"athena_vectors-20261125T002610Z.db"}
KEEP_SNAPSHOTS = 7


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a torn last line from a crash must not stop the cycle
    return out


def _write_private(path: Path, text: str) -> None:
    """Atomic write, 0600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _jsonl(rows: List[Dict[str, Any]]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def _real_snapshot() -> Path:
    from ai_training.evaluation.athena_retrieval.eval_retrieval import take_snapshot
    return take_snapshot()


def _real_score(sets: Dict[str, List[Dict[str, Any]]], snapshot: Path) -> Dict[str, Dict[str, Any]]:
    from ai_training.evaluation.athena_retrieval.eval_retrieval import load_impl
    from ai_training.evaluation.athena_retrieval.eval_retrieval_v2 import evaluate_v2
    workdir = Path(subprocess.run(["mktemp", "-d"], capture_output=True, text=True, check=True).stdout.strip())
    label, mod = load_impl("HEAD", workdir)
    out = {}
    for name, items in sets.items():
        r = evaluate_v2(label, mod, snapshot, items)
        o, u = r["overall"], r["unanswerable_summary"]
        out[name] = {"impl": label, "n": len(items), "hit@1": o["hit@1"], "hit@5": o["hit@5"],
                     "mrr@10": o["mrr@10"],
                     "refusal_accuracy": u.get("refusal_accuracy") if r.get("unanswerable_count") else None,
                     "seconds": r.get("seconds")}
    return out


@dataclass
class CycleConfig:
    eval_v3: Path = EVAL_DIR / "eval_set_v3.jsonl"
    review_file: Path = EVAL_DIR / "eval_set_v3.owner_review.jsonl"
    eval_v4: Path = EVAL_DIR / "eval_set_v4.jsonl"
    feedback_file: Path = DEFAULT_FEEDBACK
    out_dir: Path = PRIVATE / "athena-training"
    snap_dir: Path = PRIVATE / "athena-eval-snapshots"
    score: Callable[[Dict[str, List[Dict[str, Any]]], Path], Dict[str, Dict[str, Any]]] = _real_score
    take_snapshot: Callable[[], Path] = _real_snapshot


def apply_owner_verdicts(cfg: CycleConfig) -> Dict[str, Any]:
    from ai_training.evaluation.athena_retrieval.apply_review import apply_reviews, load_verdicts
    v3 = _read_jsonl(cfg.eval_v3)
    verdicts = load_verdicts(cfg.review_file)
    # Labels carry each verdict's own date, so an unchanged review file yields identical bytes.
    v4, stats = apply_reviews(v3, verdicts, review_date="undated")
    text = _jsonl(v4)
    old = cfg.eval_v4.read_text(encoding="utf-8") if cfg.eval_v4.is_file() else None
    written = text != old
    if written:
        tmp = cfg.eval_v4.with_name(cfg.eval_v4.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, cfg.eval_v4)
    return {"owner_reviewed": stats["owner_reviewed"], "total": stats["total"], "written": written}


def harvest_feedback(cfg: CycleConfig) -> Dict[str, int]:
    rows = _read_jsonl(cfg.feedback_file)
    exchanges = {r["exchange_id"]: r for r in rows if r.get("type") == "exchange" and r.get("exchange_id")}
    latest: Dict[str, Dict[str, Any]] = {}
    not_owner = set()
    for r in rows:
        if r.get("type") != "feedback" or r.get("exchange_id") not in exchanges:
            continue
        if r.get("reviewer") == "owner":
            latest[r["exchange_id"]] = r
        else:
            not_owner.add(r["exchange_id"])

    phone, fixes, unlabeled = [], [], []
    for ex_id, fb in latest.items():
        ex = exchanges[ex_id]
        if fb.get("rating") == "up" and ex.get("sources"):
            phone.append({"id": f"PHN-{ex_id}", "question": ex["question"], "expected_sources": ex["sources"],
                          "expected_behavior": "answer", "kind": "phone", "split": "phone",
                          "review_status": "owner-rated-up", "origin": "athena-pocket"})
        elif fb.get("rating") == "down" and fb.get("correction"):
            c = fb["correction"]
            fixes.append({"exchange_id": ex_id, "question": ex["question"], "answer_was": ex.get("answer"),
                          "sources_were": ex.get("sources", []), "correction": c,
                          "content_sha256": hashlib.sha256(c.encode("utf-8")).hexdigest(),
                          "status": "pending-owner-registry", "proposed_at": fb.get("at")})
        elif fb.get("rating") == "down":
            unlabeled.append({"exchange_id": ex_id, "question": ex["question"], "answer_was": ex.get("answer"),
                              "sources_were": ex.get("sources", [])})

    _write_private(cfg.out_dir / "phone_eval.jsonl", _jsonl(phone))
    _write_private(cfg.out_dir / "correction_proposals.jsonl", _jsonl(fixes))
    _write_private(cfg.out_dir / "needs_label.jsonl", _jsonl(unlabeled))
    return {"phone_eval": len(phone), "correction_proposals": len(fixes), "needs_label": len(unlabeled),
            "ignored_not_owner": len(not_owner - set(latest))}


def prune_snapshots(snap_dir: Path, keep: int = KEEP_SNAPSHOTS, pinned=frozenset(PINNED_SNAPSHOTS)) -> List[str]:
    snaps = sorted(snap_dir.glob("athena_vectors-*.db"))
    victims = [p for p in snaps[:-keep] if p.name not in pinned] if keep > 0 else []
    for p in victims:
        p.unlink()
    return [p.name for p in victims]


def run_cycle(cfg: CycleConfig) -> Dict[str, Any]:
    status: Dict[str, Any] = {"ran_at": _now(), "ok": False}
    try:
        status["apply"] = apply_owner_verdicts(cfg)
        status["harvest"] = harvest_feedback(cfg)
        snap = cfg.take_snapshot()
        status["snapshot"] = snap.name
        sets = {"eval_v4": _read_jsonl(cfg.eval_v4)}
        phone = _read_jsonl(cfg.out_dir / "phone_eval.jsonl")
        if phone:
            sets["phone"] = phone
        status["scores"] = cfg.score(sets, snap)
        status["pruned_snapshots"] = prune_snapshots(cfg.snap_dir)
        status["ok"] = True
    except Exception as e:  # noqa: BLE001 - recorded in status.json and the exit code, never hidden
        status["error"] = f"{type(e).__name__}: {e}"
        status["traceback"] = traceback.format_exc()[-2000:]
    _write_private(cfg.out_dir / "status.json", json.dumps(status, indent=2) + "\n")
    trend_line = {k: status.get(k) for k in ("ran_at", "ok", "snapshot", "scores", "harvest", "error")}
    trend = cfg.out_dir / "trend.jsonl"
    old = trend.read_text(encoding="utf-8") if trend.is_file() else ""
    _write_private(trend, old + json.dumps(trend_line) + "\n")
    return status


def main() -> int:
    status = run_cycle(CycleConfig())
    print(json.dumps({k: v for k, v in status.items() if k != "traceback"}, indent=2))
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
