#!/usr/bin/env python3
"""Apply the owner's approved Athena fixes (run by Rocky on the Yoga, never by a service).

For each fix approved in Athena Pocket it shows the exact notice text and asks. On "y" it:
  1. ingests the notice into Athena (athena-node /ingest, 127.0.0.1:8001), then
  2. adds sha256 of that same text to athena_correction_registry as role rocky
     (podman exec amara-matrix psql -U rocky; migration 011: rows come from the owner only).
Each finished step is logged in ~/.local/state/quantum-flex-mycelium/athena_fix_applied.jsonl
(0600), so a rerun resumes and never ingests or registers twice.

  ./venv/bin/python3 scripts/athena_apply_fixes.py            # review and apply
  ./venv/bin/python3 scripts/athena_apply_fixes.py --dry-run  # list only, writes nothing

Registering a fix does not yet change Athena's ranking: search reading the registry is the next
step and goes through eval_retrieval_v2 + grounding check + promotion_gate.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from ai_training.pocket import fixes  # noqa: E402

INGEST_URL = "http://127.0.0.1:8001/ingest"


def ingest_key(env: Optional[Dict[str, str]] = None, env_file: Path = REPO / ".env") -> str:
    env = os.environ if env is None else env
    key = env.get("ATHENA_API_KEY") or env.get("DASHBOARD_API_KEY")
    if not key and env_file.is_file():
        from dotenv import dotenv_values
        vals = dotenv_values(env_file)
        key = vals.get("ATHENA_API_KEY") or vals.get("DASHBOARD_API_KEY")
    if not key:
        raise RuntimeError("No ATHENA_API_KEY / DASHBOARD_API_KEY (environment or .env); athena-node /ingest needs it")
    return key


def ingest(text: str, source: str) -> None:
    req = urllib.request.Request(INGEST_URL, data=json.dumps({"text": text, "source": source}).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "x-api-key": ingest_key()},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    if body.get("status") != "ingested":
        raise RuntimeError(f"athena-node did not ingest: {body}")


def register(row: Dict[str, Any]) -> None:
    argv, sql = fixes.register_command(row)
    p = subprocess.run(argv, input=sql, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise RuntimeError(f"psql exit {p.returncode}: {p.stderr.strip()[:500]}")


def ask(notice: str) -> bool:
    print("\n" + "-" * 72 + "\n" + notice + "\n" + "-" * 72)
    return input("Add this to Athena and the correction registry? [y/N] ").strip().lower() == "y"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="list approved fixes; write nothing")
    ap.add_argument("--approvals", type=Path, default=fixes.DEFAULT_APPROVALS)
    ap.add_argument("--applied", type=Path, default=fixes.DEFAULT_APPLIED)
    args = ap.parse_args()

    if args.dry_run:
        def show(notice: str) -> bool:
            print("\n" + notice)
            return False
        out = fixes.apply_approvals(args.approvals, args.applied, ingest=ingest, register=register,
                                    confirm=show, log=print)
        print(f"\n{out['skipped']} approved fix(es) waiting; {out['refused']} refused. Nothing written.")
        return 0

    out = fixes.apply_approvals(args.approvals, args.applied, ingest=ingest, register=register,
                                confirm=ask, log=print)
    print(json.dumps(out))
    return 1 if out["failed"] or out["refused"] else 0


if __name__ == "__main__":
    sys.exit(main())
