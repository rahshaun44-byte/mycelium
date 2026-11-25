#!/usr/bin/env python3
"""
QuantumFlex AI Training Factory — Human Approval Gate.

No candidate training example enters an `approved.jsonl` dataset unless:
- its id is named explicitly (no bulk "approve everything"),
- it carries no sensitive pattern (rejected by default; redaction is opt-in with --scrub),
- it is not an evaluation question or a near-duplicate of one,
- a person confirms at an interactive terminal (the CLI refuses when stdin is not a TTY).

Each approval is written to `approval_ledger.jsonl` as a hash-chained event
(prev_sha256 -> event_sha256); `verify_ledger` detects any edited, removed or reordered line.

Honest limit: the TTY check and the reviewer name are a speed bump against automated
self-approval, not authentication. A person (or agent) with a real terminal can still type
any name. Signing approvals with an owner-held key would be the real control.
"""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ai_training.training_pipeline.dataset_registry import (
    EVALUATION_DIR,
    check_train_eval_isolation,
    load_jsonl,
    write_dataset_manifest,
)
from ai_training.training_pipeline.privacy_scrubber import scan_record, scrub_record


def _record_hash(rec: Dict[str, Any]) -> str:
    canonical = json.dumps(rec, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


GENESIS = "0" * 64


def _event_digest(event: Dict[str, Any]) -> str:
    body = {k: v for k, v in event.items() if k != "event_sha256"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _last_event_hash(ledger_path: Path) -> str:
    if not ledger_path.exists():
        return GENESIS
    lines = [l for l in ledger_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return json.loads(lines[-1])["event_sha256"] if lines else GENESIS


def append_approval_event(ledger_path: Path, event: Dict[str, Any]) -> None:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    event = dict(event, prev_sha256=_last_event_hash(ledger_path))
    event["event_sha256"] = _event_digest(event)
    with ledger_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, sort_keys=True) + "\n")


def verify_ledger(ledger_path: Path) -> tuple:
    """(True, n_events) if every event hashes correctly and links to its predecessor."""
    prev, n = GENESIS, 0
    if not ledger_path.exists():
        return True, 0
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        ev = json.loads(line)
        if ev.get("prev_sha256") != prev or ev.get("event_sha256") != _event_digest(ev):
            return False, n
        prev, n = ev["event_sha256"], n + 1
    return True, n


def approve_records(
    draft_path: Path,
    approved_path: Path,
    ledger_path: Path,
    reviewer: str,
    record_ids: Optional[List[str]] = None,
    auto_scrub: bool = False,
    eval_root: Path = EVALUATION_DIR,
) -> Dict[str, Any]:
    """
    Human-in-the-loop promotion of selected records from draft -> approved.

    Refuses:
    - empty reviewer name
    - records containing unredacted sensitive data (if auto_scrub=False)
    - records overlapping with any evaluation benchmark
    """
    if not reviewer or not reviewer.strip():
        raise ValueError("Explicit human reviewer identity is required for dataset approval.")
    if not record_ids:
        raise ValueError("Approval needs explicit record ids; bulk approval of a whole draft is not allowed.")

    drafts = load_jsonl(draft_path)
    existing_approved = load_jsonl(approved_path)
    existing_ids = {r["id"] for r in existing_approved}

    target_set = set(record_ids)
    promoted: List[Dict[str, Any]] = []
    rejected: List[Dict[str, str]] = []

    # Check eval isolation against draft file first (per-record below)
    _, all_overlaps = check_train_eval_isolation(draft_path, eval_root=eval_root)
    overlap_ids = {o["train_id"] for o in all_overlaps}

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    for rec in drafts:
        rid = rec.get("id", "")
        if rid not in target_set:
            continue
        if rid in existing_ids:
            rejected.append({"id": rid, "reason": "already_approved"})
            continue
        if rid in overlap_ids:
            rejected.append({"id": rid, "reason": "eval_set_contamination"})
            continue

        working = dict(rec)
        redactions: List[str] = []
        if auto_scrub:
            working, redactions = scrub_record(working)
        else:
            hits = scan_record(working)
            if hits:
                rejected.append({"id": rid, "reason": f"privacy_violation:{sorted({h['kind'] for h in hits})}"})
                continue

        working["review_status"] = "approved"
        working["approved_by"] = reviewer.strip()
        working["approved_at"] = now
        if redactions:
            working["privacy_redactions"] = redactions

        promoted.append(working)
        existing_ids.add(rid)
        append_approval_event(
            ledger_path,
            {
                "action": "APPROVE",
                "record_id": rid,
                "record_sha256": _record_hash(working),
                "reviewer": reviewer.strip(),
                "timestamp": now,
                "source_draft": str(draft_path.name),
                "privacy_redactions": redactions,
            },
        )

    if promoted:
        approved_path.parent.mkdir(parents=True, exist_ok=True)
        with approved_path.open("a", encoding="utf-8") as f:
            for item in promoted:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")

    return {
        "promoted_count": len(promoted),
        "rejected": rejected,
        "approved_path": str(approved_path),
        "ledger_path": str(ledger_path),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Human approval gate for QuantumFlex AI training datasets")
    ap.add_argument("--draft", required=True, type=Path, help="Path to draft JSONL file")
    ap.add_argument("--approved", required=True, type=Path, help="Path to approved JSONL output")
    ap.add_argument("--ledger", required=True, type=Path, help="Path to append-only approval_ledger.jsonl")
    ap.add_argument("--reviewer", required=True, help="Human reviewer name/handle")
    ap.add_argument("--ids", nargs="+", required=True, help="Record IDs to approve (required; no bulk approval)")
    ap.add_argument("--scrub", action="store_true", help="Redact sensitive patterns instead of rejecting the record")
    ap.add_argument("--domain", help="Optional domain name to refresh manifest.json")
    ap.add_argument("--version", default="v1", help="Dataset version string for manifest")
    args = ap.parse_args()

    if not sys.stdin.isatty():
        print("REFUSED: approval needs a person at an interactive terminal (stdin is not a TTY).", file=sys.stderr)
        return 3
    drafts = {r.get("id"): r for r in load_jsonl(args.draft)}
    for rid in args.ids:
        rec = drafts.get(rid)
        print(f"--- {rid}\n{json.dumps(rec, indent=2, ensure_ascii=False) if rec else '(not in draft)'}")
    phrase = f"APPROVE {len(args.ids)}"
    if input(f"Reviewed all {len(args.ids)} record(s) above? Type '{phrase}' to approve: ").strip() != phrase:
        print("Not approved.", file=sys.stderr)
        return 4

    res = approve_records(
        draft_path=args.draft,
        approved_path=args.approved,
        ledger_path=args.ledger,
        reviewer=args.reviewer,
        record_ids=args.ids,
        auto_scrub=args.scrub,
    )
    if args.domain:
        write_dataset_manifest(
            args.approved.parent,
            domain=args.domain,
            version=args.version,
            files=[args.draft, args.approved],
        )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
