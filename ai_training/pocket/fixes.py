"""Owner fixes: from a ✏️ on the phone to a registered correction in Athena.

Two halves, split on purpose (migration 011: registry rows are added by the owner as role rocky,
never by a service):

1. Pocket (a service) lists the owner's fixes and appends Approve/Reject decisions to a 0600 queue.
   It never writes Athena's store or the registry.
2. The owner runs `scripts/athena_apply_fixes.py` on the Yoga. For each approved fix it shows the
   exact notice text, and on confirmation ingests that text into Athena and registers sha256 of the
   same text in athena_correction_registry. Each finished step is logged, so a rerun resumes and
   never repeats a step.

An approval binds to sha256 of the exact fix text. If the owner edits the fix afterwards, the old
approval no longer matches and the fix is pending again.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

STATE = Path.home() / ".local/state/quantum-flex-mycelium"
DEFAULT_APPROVALS = STATE / "athena_fix_approvals.jsonl"
DEFAULT_APPLIED = STATE / "athena_fix_applied.jsonl"
NOTICE_SOURCE = "qf-owner-correction"
DECISIONS = {"approve", "reject"}


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a torn line never blocks the rest of the log
    return rows


def append_private(path: Path, row: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def compose_notice(question: str, correction: str) -> str:
    """The exact text Athena stores and the registry hashes. Deterministic from the approval."""
    return f"Owner correction (approved in Athena Pocket).\nQuestion: {question}\nCorrection: {correction}"


def _latest(rows: List[Dict[str, Any]], key: str = "exchange_id") -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        if r.get(key):
            out[r[key]] = r
    return out


def _applied_steps(applied_rows: List[Dict[str, Any]]) -> Dict[Tuple[str, str], set]:
    steps: Dict[Tuple[str, str], set] = {}
    for r in applied_rows:
        steps.setdefault((r.get("exchange_id"), r.get("content_sha256")), set()).add(r.get("step"))
    return steps


def list_fixes(feedback_rows, approval_rows, applied_rows) -> List[Dict[str, Any]]:
    """Owner fixes, newest first, each with state pending|approved|rejected|applied."""
    exchanges = {r["exchange_id"]: r for r in feedback_rows
                 if r.get("type") == "exchange" and r.get("exchange_id")}
    owner_fb = _latest([r for r in feedback_rows if r.get("type") == "feedback" and r.get("reviewer") == "owner"])
    decisions = _latest([r for r in approval_rows if r.get("reviewer") == "owner"])
    steps = _applied_steps(applied_rows)
    out = []
    for ex_id, fb in owner_fb.items():
        correction = (fb.get("correction") or "").strip()
        if fb.get("rating") != "down" or not correction or ex_id not in exchanges:
            continue
        ex, digest = exchanges[ex_id], sha256(correction)
        d = decisions.get(ex_id)
        state = "pending"
        if "registered" in steps.get((ex_id, digest), set()):
            state = "applied"
        elif d and d.get("content_sha256") == digest:
            state = "approved" if d.get("decision") == "approve" else "rejected"
        out.append({"exchange_id": ex_id, "question": ex.get("question"), "answer_was": ex.get("answer"),
                    "sources_were": ex.get("sources", []), "correction": correction, "content_sha256": digest,
                    "proposed_at": fb.get("at"), "state": state})
    out.sort(key=lambda f: f.get("proposed_at") or "", reverse=True)
    return out


def decision_row(fix: Dict[str, Any], decision: str, via: str) -> Dict[str, Any]:
    return {"exchange_id": fix["exchange_id"], "decision": decision, "reviewer": "owner", "via": via,
            "at": _now(), "question": fix["question"], "correction": fix["correction"],
            "content_sha256": fix["content_sha256"]}


# ---- apply (owner, role rocky) ------------------------------------------------------------

def registry_row(approval: Dict[str, Any], notice: str) -> Dict[str, Any]:
    return {"content_sha256": sha256(notice), "athena_source": NOTICE_SOURCE,
            "approved_by": f"rocky (Athena Pocket, {approval.get('via', '?')})",
            "evidence": f"athena-pocket exchange {approval['exchange_id']}; owner approval {approval.get('at')}",
            "note": f"fix text sha256 {approval['content_sha256']}"}


REGISTER_SQL = ("INSERT INTO athena_correction_registry "
                "(content_sha256, athena_source, approved_by, evidence, note) "
                "VALUES (:'sha', :'source', :'approved_by', :'evidence', :'note') "
                "ON CONFLICT (content_sha256) DO NOTHING;\n")


def register_command(row: Dict[str, Any]) -> Tuple[List[str], str]:
    """psql argv + SQL. Values travel as psql variables (:'name' quotes them), never in the SQL text."""
    argv = ["podman", "exec", "-i", "amara-matrix", "psql", "-U", "rocky", "-d", "telemetry",
            "-v", "ON_ERROR_STOP=1",
            "-v", f"sha={row['content_sha256']}", "-v", f"source={row['athena_source']}",
            "-v", f"approved_by={row['approved_by']}", "-v", f"evidence={row['evidence']}",
            "-v", f"note={row['note']}"]
    return argv, REGISTER_SQL


def apply_approvals(approvals_file: Path, applied_file: Path, *, ingest: Callable[[str, str], Any],
                    register: Callable[[Dict[str, Any]], Any], confirm: Callable[[str], bool],
                    log: Callable[[str], Any] = lambda m: None) -> Dict[str, int]:
    counts = {"applied": 0, "skipped": 0, "refused": 0, "failed": 0}
    steps = _applied_steps(read_jsonl(applied_file))
    for ex_id, a in _latest(read_jsonl(approvals_file)).items():
        if a.get("decision") != "approve":
            continue
        correction, digest = a.get("correction") or "", a.get("content_sha256")
        if a.get("reviewer") != "owner" or sha256(correction) != digest:
            log(f"REFUSED {ex_id}: not an owner approval of this exact text")
            counts["refused"] += 1
            continue
        done = steps.get((ex_id, digest), set())
        if "registered" in done:
            continue
        notice = compose_notice(a.get("question") or "", correction)
        if not confirm(notice):
            counts["skipped"] += 1
            continue
        try:
            if "ingested" not in done:
                ingest(notice, NOTICE_SOURCE)
                append_private(applied_file, {"exchange_id": ex_id, "content_sha256": digest, "step": "ingested",
                                              "notice_sha256": sha256(notice), "at": _now()})
            register(registry_row(a, notice))
            append_private(applied_file, {"exchange_id": ex_id, "content_sha256": digest, "step": "registered",
                                          "notice_sha256": sha256(notice), "at": _now()})
            counts["applied"] += 1
        except Exception as e:  # noqa: BLE001 - reported; the log lets the next run resume
            log(f"FAILED {ex_id}: {type(e).__name__}: {e}")
            counts["failed"] += 1
    return counts
