"""QF-PROV-01 (offline): the committed acquisition script regenerates the recorded GHZ circuits.

Rebuilds the five GHZ witness circuits with tools/run_qaoa_and_ghz_kingston.py and compares
sha256(qasm3.dumps(circuit)) with the `logical_circuit_sha256` stored in each hardware record.
This ties the evidence records to code in git. It does NOT show that IBM executed these circuits
(that needs job.inputs from a live, read-only retrieval). No network, no credentials.
"""
import contextlib
import io
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
RESEARCH = Path("/home/quant/qf-research")
RECORDS = {
    "dblq0mhkbkrc73co7dqg": RESEARCH / "ibm-qaoa-ghz-kingston-20261104T211541Z" / "raw_acquisition.json",
    "dbl33e56p51s73cnltvg": RESEARCH / "ibm-qaoa-ghz-kingston-20261103T214608Z" / "raw_acquisition.json",
}
NAMES = ["ghz_3q_zzz", "ghz_3q_xxx", "ghz_3q_xyy", "ghz_3q_yxy", "ghz_3q_yyx"]


@pytest.fixture(scope="module")
def built_hashes():
    sys.path.insert(0, str(REPO / "tools"))
    with contextlib.redirect_stdout(io.StringIO()):
        import run_qaoa_and_ghz_kingston as K
    builders = [K.build_ghz_zzz_circuit, K.build_ghz_xxx_circuit, K.build_ghz_xyy_circuit,
                K.build_ghz_yxy_circuit, K.build_ghz_yyx_circuit]
    return {n: K.circuit_sha256(b()[0]) for n, b in zip(NAMES, builders)}


@pytest.mark.parametrize("job_id", sorted(RECORDS))
def test_committed_script_regenerates_recorded_ghz_circuits(built_hashes, job_id):
    path = RECORDS[job_id]
    if not path.is_file():
        pytest.skip("qf-research raw record not present")
    rec = json.loads(path.read_text())
    assert rec["job_id"] == job_id and rec["dry_run"] is False
    recorded = {m["name"]: m["logical_circuit_sha256"] for m in rec["transpiled_circuit_metadata"] if m["name"] in NAMES}
    assert recorded == built_hashes
