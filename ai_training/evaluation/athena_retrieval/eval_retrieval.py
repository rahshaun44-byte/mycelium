#!/usr/bin/env python3
"""Athena retrieval evaluation: does search return the document that answers the question?

Scores one or more implementations of AthenaVectorStore.similarity_search against a fixed
question -> expected-source set, on a frozen SQLite snapshot (never the live DB).

  eval_retrieval.py --snapshot                      # copy the live store to a frozen snapshot first
  eval_retrieval.py --impl HEAD --impl WORKTREE     # compare the committed and working-tree search
  eval_retrieval.py --impl /path/to/athena_vector_db.py --out report.json

Metrics per implementation: hit@1, hit@5, MRR@10 (overall and by question kind).
A hit = any expected source appears among the top-k results' sources.
"""
import argparse
import importlib.util
import json
import sqlite3
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
MODULE_REL = "sentinel/intelligence/athena_vector_db.py"
LIVE_DB = REPO / "sentinel/intelligence/athena_vectors.db"
SNAP_DIR = Path.home() / "qf-private" / "athena-eval-snapshots"
K = 10


def take_snapshot() -> Path:
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    SNAP_DIR.chmod(0o700)
    dest = SNAP_DIR / f"athena_vectors-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.db"
    src = sqlite3.connect(f"file:{LIVE_DB}?mode=ro", uri=True)
    dst = sqlite3.connect(dest)
    src.backup(dst)  # consistent copy, source opened read-only
    src.close(); dst.close()
    dest.chmod(0o600)
    return dest


def latest_snapshot() -> Path:
    snaps = sorted(SNAP_DIR.glob("athena_vectors-*.db"))
    if not snaps:
        raise SystemExit("no snapshot: run with --snapshot first")
    return snaps[-1]


def load_impl(spec: str, workdir: Path):
    """HEAD / WORKTREE / <git-rev> / <file path> -> (label, module)."""
    if spec == "WORKTREE":
        path, label = REPO / MODULE_REL, "worktree"
    elif Path(spec).is_file():
        path, label = Path(spec), Path(spec).name
    else:
        src = subprocess.run(["git", "-C", str(REPO), "show", f"{spec}:{MODULE_REL}"],
                             capture_output=True, text=True, check=True).stdout
        rev = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", spec],
                             capture_output=True, text=True, check=True).stdout.strip()
        path, label = workdir / f"athena_vector_db_{rev}.py", f"git:{rev}"
        path.write_text(src)
    name = f"athena_impl_{abs(hash((str(path), label)))}"
    mod_spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(mod)
    return label, mod


def score(results, expected):
    srcs = [r.get("source") for r in results]
    rank = next((i for i, s in enumerate(srcs, 1) if s in expected), None)
    return rank, srcs


def evaluate(label, mod, snapshot, items):
    store = mod.AthenaVectorStore(db_path=snapshot)
    rows, t0 = [], time.time()
    for it in items:
        res = store.similarity_search(it["question"], top_k=K)
        rank, srcs = score(res, set(it["expected_sources"]))
        rows.append({"id": it["id"], "kind": it["kind"], "rank": rank, "top3": srcs[:3]})
    def agg(sub):
        n = len(sub)
        return {"n": n,
                "hit@1": round(sum(1 for r in sub if r["rank"] == 1) / n, 3),
                "hit@5": round(sum(1 for r in sub if r["rank"] and r["rank"] <= 5) / n, 3),
                "mrr@10": round(statistics.fmean(1 / r["rank"] if r["rank"] else 0 for r in sub), 3)}
    by_kind = defaultdict(list)
    for r in rows:
        by_kind[r["kind"]].append(r)
    return {"impl": label, "seconds": round(time.time() - t0, 1), "overall": agg(rows),
            "by_kind": {k: agg(v) for k, v in sorted(by_kind.items())}, "per_item": rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", action="store_true", help="take a fresh frozen copy of the live store first")
    ap.add_argument("--db", help="snapshot to score (default: latest)")
    ap.add_argument("--impl", action="append", default=[], help="HEAD, WORKTREE, a git rev, or a file path")
    ap.add_argument("--set", default=str(HERE / "eval_set_v1.jsonl"))
    ap.add_argument("--out")
    a = ap.parse_args()

    snap = take_snapshot() if a.snapshot else Path(a.db) if a.db else latest_snapshot()
    items = [json.loads(l) for l in open(a.set) if l.strip()]
    workdir = Path(subprocess.run(["mktemp", "-d"], capture_output=True, text=True).stdout.strip())
    reports = []
    for spec in a.impl or ["HEAD"]:
        label, mod = load_impl(spec, workdir)
        reports.append(evaluate(label, mod, snap, items))
    out = {"created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "eval_set": Path(a.set).name, "items": len(items), "snapshot": snap.name, "k": K, "reports": reports}
    for r in reports:
        o = r["overall"]
        print(f"{r['impl']:>16}  hit@1 {o['hit@1']:.3f}  hit@5 {o['hit@5']:.3f}  MRR@10 {o['mrr@10']:.3f}  ({r['seconds']}s)")
        for k, v in r["by_kind"].items():
            print(f"{'':>16}    {k:<10} n={v['n']:<3} hit@1 {v['hit@1']:.3f}  hit@5 {v['hit@5']:.3f}  MRR {v['mrr@10']:.3f}")
    if len(reports) == 2:
        a_, b_ = ({x["id"]: x["rank"] for x in r["per_item"]} for r in reports)
        flips = [(i, a_[i], b_[i]) for i in a_ if a_[i] != b_[i]]
        print(f"\nper-item rank changes ({reports[0]['impl']} -> {reports[1]['impl']}): {len(flips)}")
        for i, x, y in flips:
            print(f"  {i}: {x} -> {y}")
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=2))
        print(f"\nreport: {a.out}")


if __name__ == "__main__":
    sys.exit(main())
