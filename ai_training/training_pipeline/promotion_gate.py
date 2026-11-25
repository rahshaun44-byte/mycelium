#!/usr/bin/env python3
"""
QuantumFlex AI Training Factory — Model & Retrieval Promotion Gate.

Compares candidate evaluation metrics against baseline metrics and enforces:
1. Non-regression on every critical safety metric (hallucination, refusal accuracy).
2. Measurable improvement on primary objective metrics before promotion.
3. Regression test suite pass requirement.
4. Explicit rollback recommendation if any gate fails.
"""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


def evaluate_promotion(
    baseline: Dict[str, Any],
    candidate: Dict[str, Any],
    regression_suite_passed: bool = True,
    min_primary_gain: float = 0.01,
    max_allowed_regression: float = 0.0,
    required_metrics: tuple = ("hit@1", "hit@5", "mrr@10", "refusal_accuracy"),
) -> Dict[str, Any]:
    """
    Decide PROMOTE vs REJECT/ROLLBACK by comparing baseline and candidate metric dicts.

    Higher-is-better metrics: hit@1, hit@5, mrr@10, refusal_accuracy, grounding_rate,
                              citation_precision, classification_accuracy.
    Lower-is-better metrics:  hallucination_rate.
    """
    higher_is_better = [
        "hit@1",
        "hit@5",
        "mrr@10",
        "refusal_accuracy",
        "grounding_rate",
        "citation_precision",
        "classification_accuracy",
    ]
    lower_is_better = ["hallucination_rate"]

    improvements: List[Dict[str, Any]] = []
    regressions: List[Dict[str, Any]] = []
    unchanged: List[str] = []

    for metric in higher_is_better:
        if metric in baseline and metric in candidate:
            delta = round(float(candidate[metric]) - float(baseline[metric]), 4)
            entry = {"metric": metric, "baseline": baseline[metric], "candidate": candidate[metric], "delta": delta}
            if delta >= min_primary_gain:
                improvements.append(entry)
            elif delta < -max_allowed_regression:
                regressions.append(entry)
            else:
                unchanged.append(metric)

    for metric in lower_is_better:
        if metric in baseline and metric in candidate:
            delta = round(float(candidate[metric]) - float(baseline[metric]), 4)
            entry = {"metric": metric, "baseline": baseline[metric], "candidate": candidate[metric], "delta": delta}
            if delta <= -min_primary_gain:
                improvements.append(entry)
            elif delta > max_allowed_regression:
                regressions.append(entry)
            else:
                unchanged.append(metric)

    reasons: List[str] = []
    # Fail closed: a metric that is not measured on both sides cannot be shown not to regress.
    for metric in required_metrics:
        if metric not in baseline or metric not in candidate:
            reasons.append(f"missing_required_metric:{metric}")
    if not regression_suite_passed:
        reasons.append("regression_suite_failed")
    if regressions:
        reasons.append("metric_regression_detected")
    if not improvements:
        reasons.append("no_measurable_improvement")

    decision = "PROMOTE" if not reasons else "REJECT_AND_KEEP_BASELINE"

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "decision": decision,
        "regression_suite_passed": regression_suite_passed,
        "improvements": improvements,
        "regressions": regressions,
        "unchanged": unchanged,
        "blocking_reasons": reasons,
    }


def load_metrics(path: Path, impl: str = None) -> Dict[str, Any]:
    """Flat metrics JSON, or an eval report ({"reports": [{"impl", "overall"}]}) picked by impl."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "reports" not in data:
        return data
    reports = data["reports"]
    if impl is None:
        if len(reports) != 1:
            raise ValueError(f"{path} has {len(reports)} reports; name one with impl= ({[r['impl'] for r in reports]})")
        return reports[0]["overall"]
    for r in reports:
        if r["impl"] == impl:
            return r["overall"]
    raise ValueError(f"impl {impl!r} not in {path}: {[r['impl'] for r in reports]}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Evaluate whether a candidate model/retriever passes promotion gates")
    ap.add_argument("--baseline", required=True, type=Path, help="JSON file with baseline metrics")
    ap.add_argument("--candidate", required=True, type=Path, help="JSON file with candidate metrics")
    ap.add_argument("--regression-failed", action="store_true", help="Mark regression suite as failed")
    ap.add_argument("--baseline-impl", help="impl label inside an eval report (e.g. git:abc123)")
    ap.add_argument("--candidate-impl", help="impl label inside an eval report (e.g. worktree)")
    ap.add_argument("--min-gain", type=float, default=0.01)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    b = load_metrics(args.baseline, args.baseline_impl)
    c = load_metrics(args.candidate, args.candidate_impl)
    verdict = evaluate_promotion(
        baseline=b,
        candidate=c,
        regression_suite_passed=not args.regression_failed,
        min_primary_gain=args.min_gain,
    )
    if args.out:
        args.out.write_text(json.dumps(verdict, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(verdict, indent=2))
    return 0 if verdict["decision"] == "PROMOTE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
