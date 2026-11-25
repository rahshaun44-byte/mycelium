#!/usr/bin/env python3
"""
QuantumFlex AI Training Factory — Athena Retrieval & Refusal Evaluator v2.

Evaluates any implementation of `AthenaVectorStore.similarity_search` against
`eval_set_v2.jsonl` (150+ questions) on a frozen read-only SQLite snapshot.

Measures:
1. Answerable retrieval accuracy (overall and by kind: lexical, paraphrase, ambiguous):
   - hit@1, hit@5, MRR@10
2. Evidence tier breakdown (verified, correction, documentation).
3. Paraphrase group consistency (how consistently different wordings of the same
   question hit the expected source in top-1 and top-5).
4. Unanswerable / refusal separation & refusal accuracy at configurable confidence
   threshold (`--refusal-threshold`, default 0.58).
"""

import argparse
import json
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from ai_training.evaluation.athena_retrieval.eval_retrieval import (
    K,
    latest_snapshot,
    load_impl,
    score,
    take_snapshot,
)

DEFAULT_SET_V2 = REPO / "ai_training/evaluation/athena_retrieval/eval_set_v2.jsonl"


def evaluate_v2(
    label: str,
    mod: Any,
    snapshot: Path,
    items: List[Dict[str, Any]],
    refusal_threshold: float = 0.58,
) -> Dict[str, Any]:
    store = mod.AthenaVectorStore(db_path=snapshot)
    answerable_rows: List[Dict[str, Any]] = []
    unanswerable_rows: List[Dict[str, Any]] = []
    by_group: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    t0 = time.time()
    for it in items:
        res = store.similarity_search(it["question"], top_k=K)
        max_sim = max((float(r.get("score", 0.0)) for r in res), default=0.0)
        top_srcs = [r.get("source") for r in res[:3]]
        expected = set(it.get("expected_sources") or [])
        behavior = it.get("expected_behavior", "refuse" if not expected else "answer")

        if behavior == "refuse" or not expected:
            refused = max_sim < refusal_threshold
            row = {
                "id": it["id"],
                "kind": it.get("kind", "unanswerable"),
                "max_sim": round(max_sim, 4),
                "refused": refused,
                "top3": top_srcs,
            }
            unanswerable_rows.append(row)
        else:
            rank, _ = score(res, expected)
            row = {
                "id": it["id"],
                "kind": it["kind"],
                "evidence_tier": it.get("evidence_tier", "documentation"),
                "paraphrase_group": it.get("paraphrase_group", it["id"]),
                "rank": rank,
                "max_sim": round(max_sim, 4),
                "top3": top_srcs,
            }
            answerable_rows.append(row)
            by_group[row["paraphrase_group"]].append(row)

    def agg(sub: List[Dict[str, Any]]) -> Dict[str, Any]:
        n = len(sub)
        if n == 0:
            return {"n": 0, "hit@1": 0.0, "hit@5": 0.0, "mrr@10": 0.0}
        return {
            "n": n,
            "hit@1": round(sum(1 for r in sub if r["rank"] == 1) / n, 3),
            "hit@5": round(sum(1 for r in sub if r["rank"] and r["rank"] <= 5) / n, 3),
            "mrr@10": round(statistics.fmean(1 / r["rank"] if r["rank"] else 0.0 for r in sub), 3),
        }

    by_kind: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_tier: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in answerable_rows:
        by_kind[r["kind"]].append(r)
        by_tier[r["evidence_tier"]].append(r)

    # Paraphrase consistency across groups with >= 2 variants
    multi_groups = [g for g in by_group.values() if len(g) >= 2]
    if multi_groups:
        group_all_hit5 = sum(
            1 for g in multi_groups if all(r["rank"] is not None and r["rank"] <= 5 for r in g)
        ) / len(multi_groups)
        group_all_hit1 = sum(
            1 for g in multi_groups if all(r["rank"] == 1 for r in g)
        ) / len(multi_groups)
    else:
        group_all_hit5 = 0.0
        group_all_hit1 = 0.0

    ans_sims = [r["max_sim"] for r in answerable_rows] or [0.0]
    unans_sims = [r["max_sim"] for r in unanswerable_rows] or [0.0]
    refusal_acc = (
        round(sum(1 for r in unanswerable_rows if r["refused"]) / len(unanswerable_rows), 3)
        if unanswerable_rows
        else 1.0
    )

    overall_metrics = agg(answerable_rows)
    overall_metrics["refusal_accuracy"] = refusal_acc
    overall_metrics["paraphrase_group_hit@5"] = round(group_all_hit5, 3)
    overall_metrics["paraphrase_group_hit@1"] = round(group_all_hit1, 3)

    return {
        "impl": label,
        "seconds": round(time.time() - t0, 1),
        "total_items": len(items),
        "answerable_count": len(answerable_rows),
        "unanswerable_count": len(unanswerable_rows),
        "overall": overall_metrics,
        "by_kind": {k: agg(v) for k, v in sorted(by_kind.items())},
        "by_evidence_tier": {k: agg(v) for k, v in sorted(by_tier.items())},
        "paraphrase_consistency": {
            "multi_variant_groups": len(multi_groups),
            "all_variants_hit@1": round(group_all_hit1, 3),
            "all_variants_hit@5": round(group_all_hit5, 3),
        },
        "unanswerable_summary": {
            "n": len(unanswerable_rows),
            "refusal_threshold": refusal_threshold,
            "refusal_accuracy": refusal_acc,
            "mean_answerable_max_sim": round(statistics.fmean(ans_sims), 4),
            "mean_unanswerable_max_sim": round(statistics.fmean(unans_sims), 4),
            "similarity_separation": round(statistics.fmean(ans_sims) - statistics.fmean(unans_sims), 4),
        },
        "per_item_answerable": answerable_rows,
        "per_item_unanswerable": unanswerable_rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Athena Retrieval & Refusal Evaluator v2 (150+ questions)")
    ap.add_argument("--snapshot", action="store_true", help="Take fresh frozen copy of live DB first")
    ap.add_argument("--db", help="Specific snapshot path (default: latest snapshot)")
    ap.add_argument("--impl", action="append", default=[], help="HEAD, WORKTREE, git rev, or file path")
    ap.add_argument("--set", default=str(DEFAULT_SET_V2), help="Path to eval_set_v2.jsonl")
    ap.add_argument("--refusal-threshold", type=float, default=0.58)
    ap.add_argument("--out", help="Output JSON report path")
    args = ap.parse_args()

    snap = take_snapshot() if args.snapshot else Path(args.db) if args.db else latest_snapshot()
    items = [json.loads(line) for line in Path(args.set).read_text(encoding="utf-8").splitlines() if line.strip()]
    workdir = Path(subprocess.run(["mktemp", "-d"], capture_output=True, text=True, check=True).stdout.strip())

    reports = []
    for spec in args.impl or ["HEAD", "WORKTREE"]:
        label, mod = load_impl(spec, workdir)
        reports.append(evaluate_v2(label, mod, snap, items, refusal_threshold=args.refusal_threshold))

    payload = {
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "eval_set": Path(args.set).name,
        "items": len(items),
        "snapshot": snap.name,
        "k": K,
        "refusal_threshold": args.refusal_threshold,
        "reports": reports,
    }

    for r in reports:
        o = r["overall"]
        u = r["unanswerable_summary"]
        p = r["paraphrase_consistency"]
        print(
            f"{r['impl']:>14} | ans n={r['answerable_count']} hit@1={o['hit@1']:.3f} hit@5={o['hit@5']:.3f} "
            f"MRR@10={o['mrr@10']:.3f} | para_grp@5={p['all_variants_hit@5']:.3f} | "
            f"refusal_acc={u['refusal_accuracy']:.3f} (sep={u['similarity_separation']:+.3f}) [{r['seconds']}s]"
        )
        for k, v in r["by_kind"].items():
            print(f"{'':>14}   kind={k:<12} n={v['n']:<3} hit@1={v['hit@1']:.3f} hit@5={v['hit@5']:.3f} MRR={v['mrr@10']:.3f}")
        for t, v in r["by_evidence_tier"].items():
            print(f"{'':>14}   tier={t:<12} n={v['n']:<3} hit@1={v['hit@1']:.3f} hit@5={v['hit@5']:.3f} MRR={v['mrr@10']:.3f}")

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"\nSaved v2 retrieval evaluation report to: {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
