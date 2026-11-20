#!/usr/bin/env python3
"""QF-PROV-01 verifier kit: re-retrieve every referenced IBM Quantum job and check it against the manifest.

One command for an independent verifier (READ-ONLY; uses only service.job -> status/backend/result/inputs):

    export QF_PROV_IBM_API_KEY=<YOUR OWN Reader key>  QF_PROV_IBM_INSTANCE=<instance CRN>
    venv/bin/python3 tools/qf_prov_verify_all.py --out my_verification.json

For each job in tools/qf_prov_manifest.json it checks: job status DONE, backend, the measurement digest
(recomputed from IBM's counts), the ISA circuit SHA-256 values (recomputed from IBM's job.inputs), and the
settlement decision that follows from the counts (contract formula for 5-circuit GHZ jobs; population
for single-circuit jobs). It exits 0 only if every job matches.

ISA hashes that IBM does not return (inputs unavailable) are reported as NOT CHECKED, never as a pass.
Boundary: agreement with IBM's API record as seen by this verifier, not proof of hardware origin.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qf_prov_retrieve as P  # noqa: E402

DEFAULT_MANIFEST = Path(__file__).resolve().parent / "qf_prov_manifest.json"
Fetcher = Callable[[str, str], Dict[str, Any]]


def _population_bps(counts: Dict[str, int]) -> int:
    width = len(next(iter(counts)))
    n = sum(counts.values())
    return (counts.get("0" * width, 0) + counts.get("1" * width, 0)) * 10000 // n


def verify_job(entry: Dict[str, Any], live: Dict[str, Any], min_corr: int) -> Dict[str, Any]:
    """Compares one live retrieval with its manifest entry."""
    jid, layout = entry["job_id"], entry["layout"]
    res: Dict[str, Any] = {"job_id": jid, "layout": layout, "checks": {}, "notes": []}
    c = res["checks"]
    c["status_done"] = "DONE" in str(live.get("job_status", "")).upper()
    c["job_id"] = live.get("job_id") == jid
    c["backend"] = live.get("backend") == entry["backend"]

    if layout == "ghz5":
        receipt = P.build_receipt(live)
        res["measurement_digest_sha256"] = receipt["measurement_digest_sha256"]
        corr, ucb = receipt["metrics"]["correlation_bps"], receipt["metrics"]["witness_ucb_bps"]
        res["metrics"] = {"correlation_bps": corr, "witness_ucb_bps": ucb}
        c["metrics"] = res["metrics"] == entry["expected_metrics"]
        decision = "settles" if (corr >= min_corr or ucb < 0) else "rejects"
    else:
        receipt = P.build_raw_receipt(live)
        res["measurement_digest_sha256"] = receipt["measurement_digest_sha256"]
        pop = _population_bps(live["pubs"][0])
        res["population_bps"] = pop
        c["population"] = pop == entry["expected_population_bps"]
        decision = "settles" if pop >= min_corr else "rejects"
        res["notes"].append("single Z-basis circuit: population only; on-chain value is attester-supplied (legacy path)")

    c["measurement_digest"] = res["measurement_digest_sha256"] == entry["expected_measurement_digest_sha256"]
    res["decision"] = decision
    c["decision"] = decision == entry["expected_decision"]

    live_isa = live.get("isa_circuit_sha256") or []
    if live_isa and all(live_isa):
        c["isa_circuit_sha256"] = live_isa == entry["expected_isa_circuit_sha256"]
    else:
        res["notes"].append("ISA circuit hashes NOT CHECKED: IBM did not return job inputs")
    res["all_match"] = all(c.values())
    return res


def live_fetcher(service: Any) -> Fetcher:
    def fetch(job_id: str, layout: str) -> Dict[str, Any]:
        return P.fetch_live(job_id, service) if layout == "ghz5" else P.fetch_live_raw(job_id, service)
    return fetch


def run(manifest: Dict[str, Any], fetch: Fetcher, only: Optional[List[str]] = None) -> Dict[str, Any]:
    min_corr = int(manifest.get("default_min_correlation_bps", 8500))
    results = []
    for entry in manifest["jobs"]:
        if only and entry["job_id"] not in only:
            continue
        try:
            results.append(verify_job(entry, fetch(entry["job_id"], entry["layout"]), min_corr))
        except Exception as exc:  # one failed retrieval must not hide the others
            results.append({"job_id": entry["job_id"], "layout": entry["layout"], "all_match": False,
                            "error": f"{type(exc).__name__}: {str(exc)[:300]}", "checks": {}, "notes": []})
    return {"schema": "qf-prov-01-verification-report-v1", "manifest_schema": manifest.get("schema"),
            "jobs": results, "all_match": bool(results) and all(r["all_match"] for r in results),
            "boundary": manifest.get("boundary", P.BOUNDARY)}


def offline_selftest(manifest: Dict[str, Any], root: Path) -> Dict[str, Any]:
    """No network, no credentials: recompute each manifest digest from the counts in the bundled evidence
    receipts (paths relative to the kit/repo root) and confirm it equals the manifest's expected digest."""
    rows = []
    for j in manifest["jobs"]:
        path = root / j["evidence_receipt"]
        try:
            r = json.loads(path.read_text(encoding="utf-8"))
            if j["layout"] == "ghz5":
                arrays = [r["counts"][k] for k in ("ghz_zzz", "ghz_xxx", "ghz_xyy", "ghz_yxy", "ghz_yyx")]
                got = P.measurement_digest(r["job_id"], r["backend"], arrays)
            else:
                got = P.raw_digest(r["job_id"], r["backend"], r["pubs"])
            ok = got == j["expected_measurement_digest_sha256"] and r["job_id"] == j["job_id"]
            rows.append({"job_id": j["job_id"], "ok": ok, "recomputed": got})
        except Exception as exc:
            rows.append({"job_id": j["job_id"], "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return {"selftest": rows, "all_ok": bool(rows) and all(x["ok"] for x in rows)}


def print_table(report: Dict[str, Any]) -> None:
    print(f"{'job':22} {'layout':6} {'digest':8} {'isa':11} {'decision':9} result")
    for r in report["jobs"]:
        c = r.get("checks", {})
        if "error" in r:
            print(f"{r['job_id']:22} {r['layout']:6} {'-':8} {'-':11} {'-':9} ERROR {r['error'][:60]}")
            continue
        isa = "match" if c.get("isa_circuit_sha256") is True else ("MISMATCH" if "isa_circuit_sha256" in c else "not checked")
        print(f"{r['job_id']:22} {r['layout']:6} {'match' if c.get('measurement_digest') else 'MISMATCH':8} "
              f"{isa:11} {r['decision']:9} {'PASS' if r['all_match'] else 'FAIL'}")
    print(f"\nOVERALL: {'PASS' if report['all_match'] else 'FAIL'}  ({report['boundary']})")


def main(argv: Optional[List[str]] = None, fetch: Optional[Fetcher] = None) -> int:
    ap = argparse.ArgumentParser(description="QF-PROV-01 verifier kit (read-only)")
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--job", action="append", help="verify only this job id (repeatable)")
    ap.add_argument("--channel", choices=P.CHANNELS)
    ap.add_argument("--out", type=Path, help="write the full JSON report here")
    ap.add_argument("--offline-selftest", action="store_true",
                    help="no network: check manifest digests against the bundled evidence receipts")
    a = ap.parse_args(argv)
    manifest = json.loads(a.manifest.read_text(encoding="utf-8"))
    if a.offline_selftest:
        st = offline_selftest(manifest, a.manifest.resolve().parent.parent)
        for row in st["selftest"]:
            print(f"{row['job_id']:22} {'OK' if row['ok'] else 'FAIL ' + row.get('error', 'digest mismatch')}")
        print(f"SELFTEST: {'PASS' if st['all_ok'] else 'FAIL'} (offline; no IBM contact)")
        return 0 if st["all_ok"] else 1
    report = run(manifest, fetch or live_fetcher(P.make_service(None, a.channel)), a.job)
    if a.out:
        a.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print_table(report)
    return 0 if report["all_match"] else 1


if __name__ == "__main__":
    sys.exit(main())
