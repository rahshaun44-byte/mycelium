#!/usr/bin/env python3
"""
QuantumFlex AI Training Factory — Eval Set Review Application Script.

Takes `eval_set_v3.jsonl` and owner verdicts from `eval_set_v3.owner_review.jsonl`,
and generates `eval_set_v4.jsonl` with updated review statuses and edits.
Preserves `eval_set_v3.jsonl` untouched for historical reproducibility.

A verdict is labelled as the owner's only when its entry says reviewer == "owner" (the review
server writes that only when started with --reviewer owner). Every other verdict, including
entries with no reviewer field, is labelled agent-audited / agent-flagged.

Usage:
  python3 apply_review.py [--v3 PATH] [--review PATH] [--out PATH] [--date YYYY-MM-DD]
"""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
DEFAULT_V3 = HERE / "eval_set_v3.jsonl"
DEFAULT_REVIEW = HERE / "eval_set_v3.owner_review.jsonl"
DEFAULT_OUT = HERE / "eval_set_v4.jsonl"


def load_verdicts(review_path: Path) -> Dict[str, Dict[str, Any]]:
    """Loads latest verdict per question ID from review jsonl."""
    verdicts: Dict[str, Dict[str, Any]] = {}
    if not review_path.is_file():
        return verdicts
    for line in review_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
            qid = entry.get("id")
            if qid:
                # Later entries overwrite earlier entries
                verdicts[qid] = entry
        except json.JSONDecodeError:
            continue
    return verdicts


def apply_reviews(
    v3_items: List[Dict[str, Any]],
    verdicts: Dict[str, Dict[str, Any]],
    review_date: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Applies owner verdicts to questions, producing v4 items and summary stats."""
    default_date = review_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    v4_items: List[Dict[str, Any]] = []
    stats = {
        "total": len(v3_items),
        "approved": 0,
        "flagged": 0,
        "rewritten": 0,
        "wrong_behavior": 0,
        "unreviewed": 0,
        "owner_reviewed": 0,
    }

    for item in v3_items:
        qid = item["id"]
        v4_item = dict(item)

        if qid not in verdicts:
            stats["unreviewed"] += 1
            v4_items.append(v4_item)
            continue

        verdict_entry = verdicts[qid]
        action = verdict_entry.get("verdict")
        note = verdict_entry.get("note", "").strip()
        edited = verdict_entry.get("edited_fields", {})
        # Each verdict keeps the date it was made; review_date only fills in undated entries.
        review_date = str(verdict_entry.get("reviewed_at") or "")[:10] or default_date
        by_owner = verdict_entry.get("reviewer") == "owner"
        who = "owner" if by_owner else "agent"
        reviewed_status = f"owner-reviewed-{review_date}" if by_owner else f"agent-audited-{review_date}"
        if by_owner and action in ("approve", "flag", "rewrite", "wrong_behavior"):
            stats["owner_reviewed"] += 1

        if action == "approve":
            v4_item["review_status"] = reviewed_status
            stats["approved"] += 1

        elif action == "flag":
            v4_item["review_status"] = f"flagged-owner-{review_date}" if by_owner else f"agent-flagged-{review_date}"
            if note:
                v4_item[f"{who}_flag_note"] = note
            stats["flagged"] += 1

        elif action == "rewrite":
            v4_item["review_status"] = reviewed_status
            changes = []
            if "question" in edited and edited["question"].strip():
                v4_item["question"] = edited["question"].strip()
                changes.append("question reworded")
            if "expected_sources" in edited:
                v4_item["expected_sources"] = edited["expected_sources"]
                changes.append("sources updated")
            if "kind" in edited:
                v4_item["kind"] = edited["kind"]
                changes.append("kind updated")

            change_desc = f"{review_date}: {who} rewrite ({', '.join(changes)})"
            if note:
                change_desc += f" - {note}"
            v4_item["label_change"] = change_desc
            stats["rewritten"] += 1

        elif action == "wrong_behavior":
            v4_item["review_status"] = reviewed_status
            new_behavior = edited.get("expected_behavior")
            if not new_behavior:
                curr = v4_item.get("expected_behavior", "answer")
                new_behavior = "refuse" if curr == "answer" else "answer"
            v4_item["expected_behavior"] = new_behavior
            change_desc = f"{review_date}: {who} corrected behavior to {new_behavior}"
            if note:
                change_desc += f" - {note}"
            v4_item["label_change"] = change_desc
            stats["wrong_behavior"] += 1

        else:
            stats["unreviewed"] += 1

        v4_items.append(v4_item)

    return v4_items, stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply owner reviews to eval_set_v3.jsonl -> eval_set_v4.jsonl")
    parser.add_argument("--v3", type=Path, default=DEFAULT_V3, help="Path to eval_set_v3.jsonl")
    parser.add_argument("--review", type=Path, default=DEFAULT_REVIEW, help="Path to owner_review.jsonl")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Path to output eval_set_v4.jsonl")
    parser.add_argument("--date", help="Review date (YYYY-MM-DD), defaults to today")
    args = parser.parse_args()

    if not args.v3.is_file():
        raise SystemExit(f"Error: {args.v3} not found")

    v3_items = [json.loads(line) for line in args.v3.read_text(encoding="utf-8").splitlines() if line.strip()]
    verdicts = load_verdicts(args.review)

    v4_items, stats = apply_reviews(v3_items, verdicts, review_date=args.date)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as f:
        for it in v4_items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")

    print(f"Applied review verdicts to {args.out}:")
    print(f"  Total items:      {stats['total']}")
    print(f"  Approved:         {stats['approved']}")
    print(f"  Rewritten:        {stats['rewritten']}")
    print(f"  Wrong behavior:   {stats['wrong_behavior']}")
    print(f"  Flagged:          {stats['flagged']}")
    print(f"  Unreviewed:       {stats['unreviewed']}")
    print(f"  By owner:         {stats['owner_reviewed']} (the rest are agent verdicts)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
