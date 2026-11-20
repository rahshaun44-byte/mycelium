"""Offline tests for tools/qf_prov_retrieve.py (QF-PROV-01 draft). No network, no IBM credentials."""
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import qf_prov_retrieve as P  # noqa: E402

RESEARCH = Path("/home/quant/qf-research")
POS = RESEARCH / "ibm-qaoa-ghz-kingston-20261104T211541Z" / "raw_acquisition.json"
NEG = RESEARCH / "ibm-qaoa-ghz-kingston-20261016T013409Z" / "raw_acquisition.json"
needs_records = pytest.mark.skipif(not (POS.is_file() and NEG.is_file()), reason="qf-research raw records not present")


@needs_records
def test_offline_positive_record_metrics_match_contract():
    r = P.build_receipt(P.load_record(POS))
    assert r["job_id"] == "dblq0mhkbkrc73co7dqg" and r["backend"] == "ibm_kingston"
    assert r["record_checksum_ok"] is True
    assert r["metrics"] == {"correlation_bps": 9438, "witness_ucb_bps": -4357, "shots_per_circuit": 1024}
    assert r["counts"]["ghz_zzz"] == [517, 6, 2, 4, 5, 12, 6, 472]


@needs_records
def test_offline_negative_record_metrics_match_contract():
    r = P.build_receipt(P.load_record(NEG))
    assert r["job_id"] == "db8nsvob3g5c73egl760"
    assert r["metrics"]["correlation_bps"] == 5078 and r["metrics"]["witness_ucb_bps"] == 322


@needs_records
def test_digest_is_deterministic_and_record_specific():
    a = P.build_receipt(P.load_record(POS))["measurement_digest_sha256"]
    b = P.build_receipt(P.load_record(POS))["measurement_digest_sha256"]
    c = P.build_receipt(P.load_record(NEG))["measurement_digest_sha256"]
    assert a == b and a != c and len(a) == 64


@pytest.mark.skipif(shutil.which("cast") is None, reason="foundry cast not installed")
def test_abi_encoding_matches_foundry_cast():
    arrays = [[1, 2, 3, 4, 5, 6, 7, 8], [0] * 8, [9] * 8, [0xFFFFFFFF] + [0] * 7, list(range(8))]
    ours = P.abi_encode_measurement("job_x", "ibm_kingston", arrays).hex()
    tup = "(" + ",".join("[" + ",".join(map(str, a)) + "]" for a in arrays) + ")"
    out = subprocess.run(
        ["cast", "abi-encode", "f(string,string,(uint32[8],uint32[8],uint32[8],uint32[8],uint32[8]))",
         "job_x", "ibm_kingston", tup], capture_output=True, text=True, check=True).stdout.strip()
    assert out.removeprefix("0x") == ours


def test_malformed_counts_rejected():
    with pytest.raises(ValueError):
        P.counts_to_array({"10": 5})
    with pytest.raises(ValueError):
        P.counts_to_array({"012": 5})
    with pytest.raises(ValueError):
        P.counts_to_array({"000": -1})
    with pytest.raises(ValueError):
        P.ghz_metrics_bps([[1] * 8, [1] * 8, [2] * 8, [1] * 8, [1] * 8])  # unequal shot totals


# --------------------------------------------------------------------------- live path with fake IBM objects

class _FakeBackend:
    def __init__(self, name):
        self.name = name


class _FakeJob:
    def __init__(self, job_id, backend, raw_counts, status="DONE"):
        from qiskit.primitives.containers import BitArray, DataBin, PrimitiveResult, SamplerPubResult
        self._id, self._backend, self._status = job_id, backend, status
        pubs = []
        for key in ["pub_0_qaoa"] + P.GHZ_PUBS:
            pubs.append(SamplerPubResult(DataBin(meas=BitArray.from_counts(raw_counts[key], num_bits=3))))
        self._result = PrimitiveResult(pubs)
        self.inputs = {}  # inputs unavailable -> tool must report None, not guess

    def job_id(self):
        return self._id

    def status(self):
        return self._status

    def backend(self):
        return _FakeBackend(self._backend)

    def result(self):
        return self._result


class _FakeService:
    def __init__(self, job):
        self._job, self.calls = job, []

    def job(self, job_id):
        self.calls.append(("job", job_id))
        return self._job


def _raw(path):
    return json.loads(path.read_text())


@needs_records
def test_live_path_with_fake_ibm_matches_saved_record(tmp_path):
    raw = _raw(POS)
    svc = _FakeService(_FakeJob("dblq0mhkbkrc73co7dqg", "ibm_kingston", raw["raw_counts"]))
    out = tmp_path / "receipt.json"
    rc = P.main(["--live", "--job-id", "dblq0mhkbkrc73co7dqg", "--compare-record", str(POS), "--out", str(out)], service=svc)
    rec = json.loads(out.read_text())
    assert rc == 0 and rec["comparison"]["all_match"] is True
    assert rec["isa_circuit_sha256"] == [None] * 5
    assert svc.calls == [("job", "dblq0mhkbkrc73co7dqg")]  # read-only: one retrieval, nothing else


@needs_records
def test_live_path_detects_altered_counts(tmp_path):
    raw = _raw(POS)
    raw["raw_counts"]["pub_3_ghz_xyy"]["000"] += 1
    raw["raw_counts"]["pub_3_ghz_xyy"]["001"] -= 1
    svc = _FakeService(_FakeJob("dblq0mhkbkrc73co7dqg", "ibm_kingston", raw["raw_counts"]))
    rc = P.main(["--live", "--job-id", "dblq0mhkbkrc73co7dqg", "--compare-record", str(POS), "--out", str(tmp_path / "r.json")], service=svc)
    rec = json.loads((tmp_path / "r.json").read_text())
    assert rc == 1
    assert rec["comparison"]["checks"]["counts"] is False and rec["comparison"]["checks"]["measurement_digest"] is False


@needs_records
def test_live_path_detects_backend_mismatch(tmp_path):
    svc = _FakeService(_FakeJob("dblq0mhkbkrc73co7dqg", "ibm_fez", _raw(POS)["raw_counts"]))
    rc = P.main(["--live", "--job-id", "dblq0mhkbkrc73co7dqg", "--compare-record", str(POS), "--out", str(tmp_path / "r.json")], service=svc)
    assert rc == 1


@needs_records
def test_live_path_refuses_unfinished_job():
    svc = _FakeService(_FakeJob("dblq0mhkbkrc73co7dqg", "ibm_kingston", _raw(POS)["raw_counts"], status="RUNNING"))
    with pytest.raises(RuntimeError):
        P.main(["--live", "--job-id", "dblq0mhkbkrc73co7dqg"], service=svc)


@needs_records
def test_offline_record_with_bad_checksum_fails(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    (d / "raw_acquisition.json").write_bytes(POS.read_bytes() + b" ")
    (d / "checksums.sha256").write_text((POS.parent / "checksums.sha256").read_text())
    assert P.main(["--record", str(d / "raw_acquisition.json")]) == 1


def test_offline_mode_never_imports_ibm_runtime():
    code = ("import sys; sys.path.insert(0, 'tools'); import qf_prov_retrieve; "
            "assert 'qiskit_ibm_runtime' not in sys.modules, 'imported IBM SDK'; print('ok')")
    r = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr


# --------------------------------------------------------------------------- channel selection (no network)

class _CapturingService:
    calls = []

    def __init__(self, **kw):
        _CapturingService.calls.append(kw)


@pytest.fixture
def capture(monkeypatch):
    import qiskit_ibm_runtime
    _CapturingService.calls = []
    monkeypatch.setattr(qiskit_ibm_runtime, "QiskitRuntimeService", _CapturingService)
    monkeypatch.setenv("QF_PROV_IBM_API_KEY", "dummy-not-a-real-key")
    monkeypatch.setenv("QF_PROV_IBM_INSTANCE", "crn:v1:dummy")
    monkeypatch.delenv("QF_PROV_IBM_CHANNEL", raising=False)
    return _CapturingService.calls


def test_channel_defaults_to_ibm_cloud(capture):
    P.make_service(None)
    assert capture[-1]["channel"] == "ibm_cloud"
    assert capture[-1]["instance"] == "crn:v1:dummy"


def test_channel_flag_and_env_override(capture, monkeypatch):
    P.make_service(None, "ibm_quantum_platform")
    assert capture[-1]["channel"] == "ibm_quantum_platform"
    monkeypatch.setenv("QF_PROV_IBM_CHANNEL", "ibm_quantum_platform")
    P.make_service(None)
    assert capture[-1]["channel"] == "ibm_quantum_platform"


def test_unknown_channel_rejected(capture, monkeypatch):
    monkeypatch.setenv("QF_PROV_IBM_CHANNEL", "ibm_quantum")
    with pytest.raises(SystemExit):
        P.make_service(None)


def test_missing_credentials_exit_cleanly(monkeypatch):
    monkeypatch.delenv("QF_PROV_IBM_API_KEY", raising=False)
    monkeypatch.delenv("QF_PROV_IBM_INSTANCE", raising=False)
    with pytest.raises(SystemExit):
        P.make_service(None)


@needs_records
def test_live_record_without_circuit_hashes_reports_not_compared(tmp_path, monkeypatch):
    """The Oct 16 negative-control record predates circuit hashing: live hashes must be reported
    as not compared (a note), never counted as a mismatch or a match."""
    svc = _FakeService(_FakeJob("db8nsvob3g5c73egl760", "ibm_kingston", _raw(NEG)["raw_counts"]))
    monkeypatch.setattr(P, "fetch_live", lambda job_id, service: {
        **{k: v for k, v in P.load_record(NEG).items() if k in ("job_id", "backend", "arrays")},
        "source": "ibm_live_read_only", "job_status": "DONE", "isa_circuit_sha256": ["ab" * 32] * 5})
    rc = P.main(["--live", "--job-id", "db8nsvob3g5c73egl760", "--compare-record", str(NEG), "--out", str(tmp_path / "r.json")], service=svc)
    rec = json.loads((tmp_path / "r.json").read_text())
    assert rc == 0 and rec["comparison"]["all_match"] is True
    assert "isa_circuit_sha256" not in rec["comparison"]["checks"]
    assert any("NOT compared" in n for n in rec["comparison"]["notes"])


# --------------------------------------------------------------------------- raw layout (any circuit set)

class _FakeRawJob(_FakeJob):
    def __init__(self, job_id, backend, pubs_counts, status="DONE"):
        from qiskit.primitives.containers import BitArray, DataBin, PrimitiveResult, SamplerPubResult
        self._id, self._backend, self._status = job_id, backend, status
        self._result = PrimitiveResult([SamplerPubResult(DataBin(c=BitArray.from_counts(c, num_bits=3))) for c in pubs_counts])
        self.inputs = {}


MARRAKESH = {"000": 486, "001": 16, "010": 13, "011": 3, "100": 10, "101": 7, "110": 22, "111": 467}


def test_raw_layout_single_pub_matches_reference(tmp_path):
    ref = tmp_path / "ref.json"
    ref.write_text(json.dumps({"job_id": "db97j9s24mrc7383jm50", "backend": "ibm_marrakesh", "counts": MARRAKESH}))
    svc = _FakeService(_FakeRawJob("db97j9s24mrc7383jm50", "ibm_marrakesh", [MARRAKESH]))
    rc = P.main(["--live", "--layout", "raw", "--job-id", "db97j9s24mrc7383jm50", "--compare-counts", str(ref), "--out", str(tmp_path / "r.json")], service=svc)
    r = json.loads((tmp_path / "r.json").read_text())
    assert rc == 0 and r["comparison"]["all_match"] is True and r["shots_per_pub"] == [1024]
    assert r["measurement_digest_sha256"] == P.raw_digest("db97j9s24mrc7383jm50", "ibm_marrakesh", [MARRAKESH])


def test_raw_layout_detects_altered_counts_and_extra_pub(tmp_path):
    ref = tmp_path / "ref.json"
    ref.write_text(json.dumps({"job_id": "db97j9s24mrc7383jm50", "backend": "ibm_marrakesh", "counts": MARRAKESH}))
    bad = dict(MARRAKESH, **{"000": 485, "001": 17})
    svc = _FakeService(_FakeRawJob("db97j9s24mrc7383jm50", "ibm_marrakesh", [bad]))
    assert P.main(["--live", "--layout", "raw", "--job-id", "db97j9s24mrc7383jm50", "--compare-counts", str(ref), "--out", str(tmp_path / "a.json")], service=svc) == 1
    svc2 = _FakeService(_FakeRawJob("db97j9s24mrc7383jm50", "ibm_marrakesh", [MARRAKESH, MARRAKESH]))
    rc = P.main(["--live", "--layout", "raw", "--job-id", "db97j9s24mrc7383jm50", "--compare-counts", str(ref), "--out", str(tmp_path / "b.json")], service=svc2)
    assert rc == 1 and json.loads((tmp_path / "b.json").read_text())["comparison"]["checks"]["pub_count"] is False


def test_raw_digest_is_order_insensitive_within_counts():
    a = P.raw_digest("j", "b", [{"000": 1, "111": 2}])
    b = P.raw_digest("j", "b", [{"111": 2, "000": 1}])
    assert a == b and a != P.raw_digest("j", "b", [{"000": 2, "111": 1}])


def test_raw_layout_requires_live(tmp_path):
    with pytest.raises(SystemExit):
        P.main(["--layout", "raw", "--record", str(tmp_path / "x.json")])


@needs_records
def test_receipts_contain_no_absolute_local_paths(tmp_path):
    out = tmp_path / "r.json"
    assert P.main(["--record", str(POS), "--out", str(out)]) == 0
    text = out.read_text()
    assert "/home/" not in text and str(RESEARCH) not in text
    assert json.loads(text)["record_path"] == "ibm-qaoa-ghz-kingston-20261104T211541Z/raw_acquisition.json"
