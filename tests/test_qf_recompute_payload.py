"""Tests for tools/qf_recompute_payload.py.

Unit tests are offline. The end-to-end test starts a throwaway Anvil chain on 127.0.0.1 (random port,
torn down afterwards), deploys the real QuantumFlexUSDCSettler, and settles using ONLY the tool's output
plus a throwaway P-256 key, proving the tool's payload, metrics and EIP-712 digest are what the contract
accepts. No network beyond loopback, no real keys or funds.
"""
import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import qf_recompute_payload as T  # noqa: E402

RESEARCH = Path("/home/quant/qf-research")
POS = RESEARCH / "ibm-qaoa-ghz-kingston-20261104T211541Z" / "raw_acquisition.json"
NEG = RESEARCH / "ibm-qaoa-ghz-kingston-20261016T013409Z" / "raw_acquisition.json"
RECIPIENT = "0x742d35Cc6634C0532925a3b844Bc454e4438f44e"
needs_records = pytest.mark.skipif(not (POS.is_file() and NEG.is_file()), reason="qf-research raw records not present")
needs_foundry = pytest.mark.skipif(not all(shutil.which(b) for b in ("anvil", "cast", "forge")), reason="foundry not installed")


# --------------------------------------------------------------------------- offline unit tests

@needs_records
def test_positive_record_builds_passing_settlement():
    out = T.build(POS, RECIPIENT, 20_000_000, 1_900_000_000)
    s = out["settlement"]
    assert out["record_checksum_ok"] is True
    assert (s["jobId"], s["correlationBps"], s["witnessUcbBps"]) == ("dblq0mhkbkrc73co7dqg", 9438, -4357)
    assert out["policy"]["would_settle"] is True
    assert s["blockHash"] == "0x" + __import__("hashlib").sha256(bytes.fromhex(out["canonical_payload"][2:])).hexdigest()


@needs_records
def test_negative_record_is_flagged_not_hidden():
    out = T.build(NEG, RECIPIENT, 20_000_000, 1_900_000_000)
    assert (out["settlement"]["correlationBps"], out["settlement"]["witnessUcbBps"]) == (5078, 322)
    assert out["policy"]["would_settle"] is False


@needs_records
@pytest.mark.skipif(shutil.which("cast") is None, reason="cast not installed")
def test_payload_encoding_matches_cast():
    out = T.build(POS, RECIPIENT, 20_000_000, 1_900_000_000)
    c = out["counts"]
    tup = "(" + ",".join("[" + ",".join(map(str, c[k])) + "]" for k in ("zzz", "xxx", "xyy", "yxy", "yyx")) + ")"
    ref = subprocess.run(["cast", "abi-encode", f"f(string,bytes32,{T.GHZ_COUNTS_TYPE})",
                          "dblq0mhkbkrc73co7dqg", out["raw_acquisition_sha256"], tup],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert ref == out["canonical_payload"]


def test_invalid_counts_rejected():
    with pytest.raises(ValueError):
        T.counts_to_array({"0101": 1})
    with pytest.raises(ValueError):
        T.ghz_metrics_bps([[0] * 8] * 5)
    with pytest.raises(ValueError):
        T.ghz_metrics_bps([[1] * 8, [1] * 8, [1] * 8, [2] * 8, [1] * 8])


@needs_records
def test_tampered_record_fails_checksum(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    (d / "raw_acquisition.json").write_bytes(POS.read_bytes() + b"\n")
    (d / "checksums.sha256").write_text((POS.parent / "checksums.sha256").read_text())
    assert T.main(["--record", str(d / "raw_acquisition.json"), "--recipient", RECIPIENT,
                   "--amount-usdc", "1", "--deadline", "1"]) == 1


# --------------------------------------------------------------------------- end-to-end on Anvil

ANVIL_PK0 = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"  # anvil default account 0
ANVIL_ADDR0 = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run(*args):
    r = subprocess.run(list(args), capture_output=True, text=True, cwd=REPO)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:3])} failed: {(r.stderr or r.stdout)[-600:]}")
    return r.stdout.strip()


@pytest.fixture
def chain():
    port = _free_port()
    proc = subprocess.Popen(["anvil", "--host", "127.0.0.1", "--port", str(port), "--silent"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rpc = f"http://127.0.0.1:{port}"
    for _ in range(50):
        if subprocess.run(["cast", "chain-id", "--rpc-url", rpc], capture_output=True).returncode == 0:
            break
        time.sleep(0.1)
    try:
        yield rpc
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _deploy(rpc, contract, *ctor):
    args = ["forge", "create", contract, "--rpc-url", rpc, "--private-key", ANVIL_PK0, "--broadcast"]
    if ctor:
        args += ["--constructor-args", *ctor]
    out = _run(*args)
    return next(l.split()[-1] for l in out.splitlines() if "Deployed to:" in l)


def _send(rpc, to, sig, *a):
    return _run("cast", "send", to, sig, *a, "--rpc-url", rpc, "--private-key", ANVIL_PK0)


def _p256_key():
    from cryptography.hazmat.primitives.asymmetric import ec
    k = ec.generate_private_key(ec.SECP256R1())
    n = k.public_key().public_numbers()
    return k, "0x%064x" % n.x, "0x%064x" % n.y


def _p256_sign_prehashed(key, h: bytes):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    r, s = utils.decode_dss_signature(key.sign(h, ec.ECDSA(utils.Prehashed(hashes.SHA256()))))
    order = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
    if s > order // 2:
        s = order - s  # contract enforces low-s
    return "0x%064x" % r, "0x%064x" % s


def _settlement_tuple(s):
    return f"({s['blockHash']},{s['jobId']},{s['recipient']},{s['amountUSDC']},{s['correlationBps']},{s['witnessUcbBps']},{s['deadline']})"


SETTLE_SIG = "executeMicroSettlementRecomputed((bytes32,string,address,uint256,uint256,int256,uint256),bytes,bytes32,bytes32)"


@needs_records
@needs_foundry
def test_end_to_end_tool_output_settles_on_real_contract(chain):
    rpc = chain
    usdc = _deploy(rpc, "contracts/MockUSDC.sol:MockUSDC")
    settler = _deploy(rpc, "contracts/QuantumFlexUSDCSettler.sol:QuantumFlexUSDCSettler", usdc, ANVIL_ADDR0)
    key, qx, qy = _p256_key()
    _send(rpc, settler, "setAttester(bytes32,bytes32)", qx, qy)
    _send(rpc, settler, "setMaxPayout(uint256)", "100000000")
    _send(rpc, usdc, "mint(address,uint256)", ANVIL_ADDR0, "1000000000")
    _send(rpc, usdc, "approve(address,uint256)", settler, "1000000000")
    _send(rpc, settler, "depositEscrow(uint256)", "1000000000")
    assert _run("cast", "call", settler, "legacySettlementAllowed()(bool)", "--rpc-url", rpc) == "false"

    now = int(_run("cast", "block", "latest", "--field", "timestamp", "--rpc-url", rpc))
    chain_id = int(_run("cast", "chain-id", "--rpc-url", rpc))
    out = T.build(POS, RECIPIENT, 20_000_000, now + 3600, chain_id, settler)
    s = out["settlement"]

    # The contract's own EIP-712 digest equals the tool's.
    on_chain_digest = _run("cast", "call", settler,
                           "settlementDigest((bytes32,string,address,uint256,uint256,int256,uint256))(bytes32)",
                           _settlement_tuple(s), "--rpc-url", rpc)
    assert on_chain_digest == out["eip712"]["settlementDigest"]

    r, sg = _p256_sign_prehashed(key, bytes.fromhex(out["eip712"]["p256_message_sha256"][2:]))
    _send(rpc, settler, SETTLE_SIG, _settlement_tuple(s), out["canonical_payload"], r, sg)
    bal = _run("cast", "call", usdc, "balanceOf(address)(uint256)", RECIPIENT, "--rpc-url", rpc)
    assert bal.split()[0] == "20000000"

    # Negative control: the tool's honest output for the uncertified run must revert on-chain.
    neg = T.build(NEG, RECIPIENT, 20_000_000, now + 3600, chain_id, settler)
    r2, s2 = _p256_sign_prehashed(key, bytes.fromhex(neg["eip712"]["p256_message_sha256"][2:]))
    with pytest.raises(RuntimeError, match="FidelityBelowThreshold|revert"):
        _send(rpc, settler, SETTLE_SIG, _settlement_tuple(neg["settlement"]), neg["canonical_payload"], r2, s2)

    # Dishonest attester: inflate the negative run's metrics and sign them -> MetricsMismatch on-chain.
    bad = dict(neg["settlement"], correlationBps=9438, witnessUcbBps=-4357)
    from qf_recompute_payload import settlement_digest
    import hashlib
    r3, s3 = _p256_sign_prehashed(key, hashlib.sha256(settlement_digest(bad, chain_id, settler)).digest())
    with pytest.raises(RuntimeError, match="MetricsMismatch|revert"):
        _send(rpc, settler, SETTLE_SIG, _settlement_tuple(bad), neg["canonical_payload"], r3, s3)
    assert _run("cast", "call", usdc, "balanceOf(address)(uint256)", RECIPIENT, "--rpc-url", rpc).split()[0] == "20000000"
