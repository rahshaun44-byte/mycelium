"""Offline tests for the QF-PROV-01 verifier kit (tools/qf_prov_verify_all.py). No network, no credentials.

A fake fetcher stands in for IBM, built from the saved raw records (5-circuit Kingston jobs) and the
reference-count files in docs/evidence/qf_prov_01/ (single-circuit jobs).
"""
import copy
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import qf_prov_retrieve as P  # noqa: E402
import qf_prov_verify_all as V  # noqa: E402

RESEARCH = Path("/home/quant/qf-research")
EVID = REPO / "docs" / "evidence" / "qf_prov_01"
RECORDS = {
    "dblq0mhkbkrc73co7dqg": RESEARCH / "ibm-qaoa-ghz-kingston-20261104T211541Z" / "raw_acquisition.json",
    "dbl33e56p51s73cnltvg": RESEARCH / "ibm-qaoa-ghz-kingston-20261103T214608Z" / "raw_acquisition.json",
    "db8nsvob3g5c73egl760": RESEARCH / "ibm-qaoa-ghz-kingston-20261016T013409Z" / "raw_acquisition.json",
}
REFS = {
    "db97j9s24mrc7383jm50": EVID / "REFERENCE_COUNTS_db97j9s24mrc7383jm50_ledger38.json",
    "db8r00tckpjs73b1i2b0": EVID / "REFERENCE_COUNTS_db8r00tckpjs73b1i2b0_soliditytest.json",
    "dbfaqmvpc3tc739n3ccg": EVID / "REFERENCE_COUNTS_dbfaqmvpc3tc739n3ccg_ledger41.json",
}
needs_data = pytest.mark.skipif(not all(p.is_file() for p in [*RECORDS.values(), *REFS.values()]),
                                reason="saved records / reference counts not present")


@pytest.fixture
def manifest():
    return json.loads(V.DEFAULT_MANIFEST.read_text())


def make_fetcher(manifest, mutate=None, isa_override=None, fail_job=None):
    expected_isa = {j["job_id"]: j["expected_isa_circuit_sha256"] for j in manifest["jobs"]}

    def fetch(job_id, layout):
        if job_id == fail_job:
            raise RuntimeError("simulated IBM outage")
        if layout == "ghz5":
            m = P.load_record(RECORDS[job_id])
            live = {"source": "ibm_live_read_only", "job_id": m["job_id"], "backend": m["backend"],
                    "job_status": "DONE", "arrays": copy.deepcopy(m["arrays"])}
        else:
            ref = json.loads(REFS[job_id].read_text())
            live = {"source": "ibm_live_read_only", "layout": "raw", "job_id": ref["job_id"],
                    "backend": ref["backend"], "job_status": "DONE", "pubs": [dict(sorted(ref["counts"].items()))]}
        live["isa_circuit_sha256"] = (isa_override or {}).get(job_id, expected_isa[job_id])
        return mutate(job_id, live) if mutate else live
    return fetch


@needs_data
def test_all_six_jobs_pass(manifest):
    rep = V.run(manifest, make_fetcher(manifest))
    assert rep["all_match"] is True and len(rep["jobs"]) == 6
    assert all(r["checks"].get("isa_circuit_sha256") for r in rep["jobs"])


@needs_data
def test_negative_control_is_expected_to_reject(manifest):
    rep = V.run(manifest, make_fetcher(manifest))
    neg = next(r for r in rep["jobs"] if r["job_id"] == "db8nsvob3g5c73egl760")
    assert neg["decision"] == "rejects" and neg["all_match"] is True
    assert neg["metrics"] == {"correlation_bps": 5078, "witness_ucb_bps": 322}


@needs_data
def test_manifest_digests_match_independently_computed_digests(manifest):
    """Ties the manifest to the saved data, not just to the receipts it was generated from."""
    for j in manifest["jobs"]:
        if j["layout"] == "ghz5":
            m = P.load_record(RECORDS[j["job_id"]])
            got = P.measurement_digest(m["job_id"], m["backend"], m["arrays"])
        else:
            ref = json.loads(REFS[j["job_id"]].read_text())
            got = P.raw_digest(ref["job_id"], ref["backend"], [ref["counts"]])
        assert got == j["expected_measurement_digest_sha256"], j["job_id"]


@needs_data
def test_tampered_counts_fail(manifest):
    def mutate(job_id, live):
        if job_id == "dblq0mhkbkrc73co7dqg":
            live["arrays"][0][0] -= 1
            live["arrays"][0][1] += 1
        if job_id == "dbfaqmvpc3tc739n3ccg":
            live["pubs"][0]["00"] -= 1
            live["pubs"][0]["01"] += 1
        return live
    rep = V.run(manifest, make_fetcher(manifest, mutate=mutate))
    bad = {r["job_id"]: r for r in rep["jobs"] if not r["all_match"]}
    assert rep["all_match"] is False and set(bad) == {"dblq0mhkbkrc73co7dqg", "dbfaqmvpc3tc739n3ccg"}
    assert all(r["checks"]["measurement_digest"] is False for r in bad.values())


@needs_data
def test_wrong_backend_fails(manifest):
    rep = V.run(manifest, make_fetcher(manifest, mutate=lambda j, l: {**l, "backend": "ibm_fez"} if j == "dbl33e56p51s73cnltvg" else l))
    r = next(x for x in rep["jobs"] if x["job_id"] == "dbl33e56p51s73cnltvg")
    assert rep["all_match"] is False and r["checks"]["backend"] is False


@needs_data
def test_isa_mismatch_fails_and_missing_isa_is_not_a_pass(manifest):
    rep = V.run(manifest, make_fetcher(manifest, isa_override={"db97j9s24mrc7383jm50": ["00" * 32]}))
    r = next(x for x in rep["jobs"] if x["job_id"] == "db97j9s24mrc7383jm50")
    assert rep["all_match"] is False and r["checks"]["isa_circuit_sha256"] is False
    rep2 = V.run(manifest, make_fetcher(manifest, isa_override={"db97j9s24mrc7383jm50": [None]}))
    r2 = next(x for x in rep2["jobs"] if x["job_id"] == "db97j9s24mrc7383jm50")
    assert "isa_circuit_sha256" not in r2["checks"]
    assert any("NOT CHECKED" in n for n in r2["notes"])


@needs_data
def test_one_retrieval_error_does_not_hide_others(manifest):
    rep = V.run(manifest, make_fetcher(manifest, fail_job="db8r00tckpjs73b1i2b0"))
    errs = [r for r in rep["jobs"] if "error" in r]
    assert rep["all_match"] is False and len(rep["jobs"]) == 6 and len(errs) == 1
    assert sum(1 for r in rep["jobs"] if r["all_match"]) == 5


@needs_data
def test_cli_job_filter_and_report_file(manifest, tmp_path):
    out = tmp_path / "report.json"
    rc = V.main(["--job", "db8nsvob3g5c73egl760", "--out", str(out)], fetch=make_fetcher(manifest))
    rep = json.loads(out.read_text())
    assert rc == 0 and [r["job_id"] for r in rep["jobs"]] == ["db8nsvob3g5c73egl760"]


def test_manifest_never_contains_credentials_or_instance():
    text = V.DEFAULT_MANIFEST.read_text()
    for needle in ("crn:v1", "apikey", "QF_PROV_IBM_API_KEY=", "token"):
        assert needle not in text


def test_offline_selftest_passes_against_bundled_evidence(manifest):
    st = V.offline_selftest(manifest, REPO)
    assert st["all_ok"] is True and len(st["selftest"]) == 6


def test_offline_selftest_detects_tampered_evidence(manifest, tmp_path):
    import shutil
    root = tmp_path / "kit"
    (root / "tools").mkdir(parents=True)
    shutil.copytree(EVID, root / "docs" / "evidence" / "qf_prov_01")
    f = root / "docs" / "evidence" / "qf_prov_01" / "LIVE_RECEIPT_dbfaqmvpc3tc739n3ccg.json"
    r = json.loads(f.read_text()); r["pubs"][0]["00"] += 1; f.write_text(json.dumps(r))
    st = V.offline_selftest(manifest, root)
    bad = [x["job_id"] for x in st["selftest"] if not x["ok"]]
    assert st["all_ok"] is False and bad == ["dbfaqmvpc3tc739n3ccg"]


def test_offline_selftest_cli(manifest, capsys):
    assert V.main(["--offline-selftest"]) == 0
    assert "SELFTEST: PASS" in capsys.readouterr().out
