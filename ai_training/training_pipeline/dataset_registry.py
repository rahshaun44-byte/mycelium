#!/usr/bin/env python3
"""
QuantumFlex AI Training Factory — Dataset Versioning, Provenance & Split Isolation.

Guarantees:
1. Every dataset version has a SHA-256 content hash and provenance manifest.
2. Strict separation between training datasets (ai_training/datasets/) and
   evaluation benchmarks (ai_training/evaluation/): zero overlapping prompts.
3. Fail-closed verification against sensitive household/PII patterns.
"""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ai_training.training_pipeline.privacy_scrubber import scan_record

REPO_ROOT = Path(__file__).resolve().parents[2]
AI_TRAINING_DIR = REPO_ROOT / "ai_training"
DATASETS_DIR = AI_TRAINING_DIR / "datasets"
EVALUATION_DIR = AI_TRAINING_DIR / "evaluation"

REQUIRED_TRAINING_FIELDS = {
    "id",
    "domain",
    "prompt",
    "expected_response",
    "expected_behavior",
    "review_status",
    "provenance",
}


def normalize_text(text: str) -> str:
    """Canonical lowercase alphanumeric normalization for overlap detection."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())).strip()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    if not path.exists():
        return records
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Malformed JSON in {path}:{line_no}: {exc}") from exc
    return records


def validate_training_dataset(path: Path, require_approved: bool = False) -> Dict[str, Any]:
    """Validate schema, unique IDs, privacy compliance, and approval status."""
    records = load_jsonl(path)
    errors: List[str] = []
    seen_ids: Set[str] = set()

    for idx, rec in enumerate(records, start=1):
        missing = REQUIRED_TRAINING_FIELDS - set(rec.keys())
        if missing:
            errors.append(f"row {idx}: missing required fields {sorted(missing)}")
        rec_id = rec.get("id", "")
        if rec_id in seen_ids:
            errors.append(f"row {idx}: duplicate id '{rec_id}'")
        seen_ids.add(rec_id)

        if rec.get("expected_behavior") not in {"answer", "refuse", "classify", "route", "escalate"}:
            errors.append(f"row {idx} ({rec_id}): invalid expected_behavior '{rec.get('expected_behavior')}'")

        if require_approved and rec.get("review_status") != "approved":
            errors.append(f"row {idx} ({rec_id}): review_status is '{rec.get('review_status')}', expected 'approved'")

        privacy_hits = scan_record(rec)
        if privacy_hits:
            kinds = sorted({h["kind"] for h in privacy_hits})
            errors.append(f"row {idx} ({rec_id}): sensitive data detected {kinds}")

    return {
        "path": str(path),
        "count": len(records),
        "valid": len(errors) == 0,
        "errors": errors,
        "sha256": sha256_file(path) if path.exists() else None,
    }


def collect_eval_fingerprints(eval_root: Path = EVALUATION_DIR) -> Dict[str, str]:
    """Return {normalized_question: 'file:id'} for all evaluation benchmarks."""
    fingerprints: Dict[str, str] = {}
    if not eval_root.exists():
        return fingerprints
    for jsonl in sorted(eval_root.rglob("*.jsonl")):
        for rec in load_jsonl(jsonl):
            q = rec.get("question") or rec.get("prompt") or ""
            norm = normalize_text(q)
            if norm:
                try:
                    where = jsonl.relative_to(REPO_ROOT)
                except ValueError:
                    where = jsonl
                fingerprints[norm] = f"{where}:{rec.get('id', '?')}"
    return fingerprints


NEAR_DUPLICATE_JACCARD = 0.75


def _jaccard(a: str, b: str) -> float:
    sa, sb = set(a.split()), set(b.split())
    return len(sa & sb) / len(sa | sb) if sa and sb else 0.0


def check_train_eval_isolation(
    train_path: Path,
    eval_root: Path = EVALUATION_DIR,
    near_duplicate_threshold: float = NEAR_DUPLICATE_JACCARD,
) -> Tuple[bool, List[Dict[str, Any]]]:
    """
    Fail-closed contamination check. A training prompt is contamination if it equals an
    evaluation question after normalization, or is a near-duplicate of one (word-set Jaccard
    >= threshold): a one-word paraphrase of an eval question teaches the eval answer.
    """
    eval_fps = collect_eval_fingerprints(eval_root)
    overlaps: List[Dict[str, Any]] = []
    for rec in load_jsonl(train_path):
        prompt = rec.get("prompt") or rec.get("question") or ""
        norm = normalize_text(prompt)
        if not norm:
            continue
        if norm in eval_fps:
            match, sim = eval_fps[norm], 1.0
        else:
            best = max(((q, _jaccard(norm, q)) for q in eval_fps), key=lambda x: x[1], default=(None, 0.0))
            if best[1] < near_duplicate_threshold:
                continue
            match, sim = eval_fps[best[0]], round(best[1], 3)
        overlaps.append({"train_id": str(rec.get("id", "?")), "eval_match": match,
                         "similarity": sim, "prompt": prompt[:120]})
    return len(overlaps) == 0, overlaps


def write_dataset_manifest(
    dataset_dir: Path,
    domain: str,
    version: str,
    files: List[Path],
    notes: str = "",
) -> Path:
    """Create or update a provenance manifest.json with SHA-256 digests and counts."""
    entries = []
    for fpath in files:
        if not fpath.exists():
            continue
        recs = load_jsonl(fpath)
        statuses: Dict[str, int] = {}
        for r in recs:
            st = r.get("review_status", "unknown")
            statuses[st] = statuses.get(st, 0) + 1
        entries.append({
            "file": fpath.name,
            "sha256": sha256_file(fpath),
            "record_count": len(recs),
            "review_statuses": statuses,
        })

    manifest = {
        "schema_version": "1.0",
        "domain": domain,
        "dataset_version": version,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "split_policy": "strictly_isolated_from_evaluation_and_production",
        "notes": notes,
        "artifacts": entries,
    }
    manifest_path = dataset_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path
