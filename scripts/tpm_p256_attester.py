#!/usr/bin/env python3
"""TPM-resident P-256 attester for QuantumFlexUSDCSettler (M-of-N, SEC-02).

The private key is generated inside the TPM (sensitivedataorigin), never leaves it
(fixedtpm|fixedparent) and is persisted at an owner handle. This tool only ever
sees the public key and signatures.

    init    --handle H              create + persist the key (refuses if H is taken)
    pubkey  --handle H              print qx, qy and the attributes that prove TPM origin
    sign    --handle H --digest D   sign settlementDigest D (bytes32 hex) for the settler

The settler verifies P256.verify(sha256(settlementDigest), r, s, qx, qy) with low-s
enforced, so `sign` hands the TPM the 32-byte digest as the message (the TPM applies
SHA-256), converts the DER signature to (r, s), folds s to the low half, and checks the
result locally before printing it.

TPM selection follows tpm2-tools: set TPM2TOOLS_TCTI (e.g. swtpm:port=2321) to use a
simulator; unset means the real device.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature

P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
HALF_N = P256_N // 2
DEFAULT_HANDLE = "0x81000010"
REQUIRED_ATTRS = ("fixedtpm", "fixedparent", "sensitivedataorigin", "sign")
FORBIDDEN_ATTRS = ("restricted", "decrypt")


def _run(*args: str) -> str:
    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"[FAIL] {' '.join(args)}\n{proc.stderr.strip()}")
    return proc.stdout


def _persistent_handles() -> set[str]:
    out = _run("tpm2_getcap", "handles-persistent")
    return {line.strip("- ").strip().lower() for line in out.splitlines() if line.strip()}


def _attributes(handle: str) -> list[str]:
    out = _run("tpm2_readpublic", "-c", handle)
    for i, line in enumerate(out.splitlines()):
        if line.startswith("attributes:"):
            return out.splitlines()[i + 1].split("value:", 1)[1].strip().split("|")
    raise SystemExit("[FAIL] could not read key attributes")


def _public_key(handle: str) -> ec.EllipticCurvePublicKey:
    with tempfile.TemporaryDirectory() as tmp:
        pem = Path(tmp) / "pub.pem"
        _run("tpm2_readpublic", "-c", handle, "-f", "pem", "-o", str(pem))
        key = serialization.load_pem_public_key(pem.read_bytes())
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
        raise SystemExit(f"[FAIL] {handle} is not a P-256 key")
    return key


def _describe(handle: str) -> dict:
    key = _public_key(handle)
    attrs = _attributes(handle)
    nums = key.public_numbers()
    return {
        "handle": handle,
        "qx": f"0x{nums.x:064x}",
        "qy": f"0x{nums.y:064x}",
        "attributes": attrs,
        "tpm_resident_non_exportable": all(a in attrs for a in REQUIRED_ATTRS)
        and not any(a in attrs for a in FORBIDDEN_ATTRS),
    }


def cmd_init(handle: str) -> dict:
    if handle.lower() in _persistent_handles():
        raise SystemExit(f"[STOP] {handle} is already in use; refusing to overwrite it")
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        _run("tpm2_flushcontext", "-t")
        _run("tpm2_createprimary", "-C", "o", "-g", "sha256", "-G", "ecc256:null:aes128cfb",
             "-c", str(t / "primary.ctx"))
        _run("tpm2_flushcontext", "-t")  # the saved context file reloads it on demand
        _run("tpm2_create", "-C", str(t / "primary.ctx"), "-G", "ecc256:ecdsa-sha256",
             "-a", "fixedtpm|fixedparent|sensitivedataorigin|userwithauth|sign",
             "-u", str(t / "key.pub"), "-r", str(t / "key.priv"))
        _run("tpm2_flushcontext", "-t")
        _run("tpm2_load", "-C", str(t / "primary.ctx"), "-u", str(t / "key.pub"),
             "-r", str(t / "key.priv"), "-c", str(t / "key.ctx"))
        _run("tpm2_evictcontrol", "-C", "o", "-c", str(t / "key.ctx"), handle)
        _run("tpm2_flushcontext", "-t")
    info = _describe(handle)
    if not info["tpm_resident_non_exportable"]:
        raise SystemExit(f"[FAIL] key at {handle} lacks required attributes: {info['attributes']}")
    return info


def cmd_sign(handle: str, digest_hex: str) -> dict:
    digest = bytes.fromhex(digest_hex.removeprefix("0x"))
    if len(digest) != 32:
        raise SystemExit("[FAIL] --digest must be the 32-byte settlementDigest")
    key = _public_key(handle)
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "msg").write_bytes(digest)
        _run("tpm2_sign", "-c", handle, "-g", "sha256", "-s", "ecdsa", "-f", "plain",
             "-o", str(t / "sig"), str(t / "msg"))
        r, s = decode_dss_signature((t / "sig").read_bytes())
    if s > HALF_N:
        s = P256_N - s  # the settler (OpenZeppelin P256) only accepts low-s
    try:
        key.verify(encode_dss_signature(r, s), digest, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise SystemExit("[FAIL] TPM signature does not verify locally; not printing it")
    nums = key.public_numbers()
    return {
        "digest": "0x" + digest.hex(),
        "r": f"0x{r:064x}",
        "s": f"0x{s:064x}",
        "qx": f"0x{nums.x:064x}",
        "qy": f"0x{nums.y:064x}",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("init", "pubkey", "sign"):
        p = sub.add_parser(name)
        p.add_argument("--handle", default=DEFAULT_HANDLE)
        if name == "sign":
            p.add_argument("--digest", required=True)
    args = ap.parse_args()
    if args.cmd == "init":
        out = cmd_init(args.handle)
    elif args.cmd == "pubkey":
        out = _describe(args.handle)
    else:
        out = cmd_sign(args.handle, args.digest)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
