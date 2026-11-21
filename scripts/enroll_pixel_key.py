#!/usr/bin/env python3
"""
QuantumFlex — enroll the Pixel's StrongBox operator key with QF-Bot.

Runs over USB ADB only. Generates a fresh challenge, asks the cockpit app to create
a StrongBox key attested over that challenge, pulls the attestation chain, and pins
the public key only if:
  * every certificate in the chain is signed by the next one,
  * the chain ends at one of Google's hardware attestation roots
    (fetched from android.googleapis.com over TLS at enrollment time),
  * the attestation carries our challenge,
  * both attestation and key security levels are StrongBox.

  python3 scripts/enroll_pixel_key.py --serial 65290DLKX002JD
"""

import argparse
import base64
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization

SENTINEL_PACKAGE = "com.quantumflex.sentinel"
COCKPIT_PACKAGE = "com.quantumflex.cockpit"
PACKAGE = SENTINEL_PACKAGE
KEY_DESCRIPTION_OID = x509.ObjectIdentifier("1.3.6.1.4.1.11129.2.1.17")
GOOGLE_ROOTS_URL = "https://android.googleapis.com/attestation/root"
STRONGBOX = 2


def adb(serial, *args, capture=True):
    return subprocess.run(["adb", "-s", serial, *args], capture_output=capture, check=True)


def resolve_target_package(serial: str, requested: str) -> str:
    if requested != "auto":
        return requested
    res = adb(serial, "shell", "pm", "list", "packages")
    pkgs = res.stdout.decode("utf-8", errors="replace")
    if f"package:{SENTINEL_PACKAGE}" in pkgs:
        return SENTINEL_PACKAGE
    if f"package:{COCKPIT_PACKAGE}" in pkgs:
        return COCKPIT_PACKAGE
    sys.exit("Neither com.quantumflex.sentinel nor com.quantumflex.cockpit is installed on the device.")


def der_elements(data):
    """Yields (tag, value) for a DER SEQUENCE's direct children."""
    assert data[0] == 0x30, "KeyDescription is not a SEQUENCE"
    i, end = _read_len(data, 1)
    while i < end:
        tag = data[i]
        j, l = _read_len_value(data, i + 1)
        yield tag, data[j:j + l]
        i = j + l


def _read_len(data, i):
    j, l = _read_len_value(data, i)
    return j, j + l


def _read_len_value(data, i):
    first = data[i]
    if first < 0x80:
        return i + 1, first
    n = first & 0x7F
    return i + 1 + n, int.from_bytes(data[i + 1:i + 1 + n], "big")


def parse_key_description(ext_value):
    fields = list(der_elements(ext_value))[:5]
    return {
        "attestation_version": int.from_bytes(fields[0][1], "big"),
        "attestation_security_level": int.from_bytes(fields[1][1], "big"),
        "keymint_security_level": int.from_bytes(fields[3][1], "big"),
        "challenge": fields[4][1],
    }


def spki(cert):
    return cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", required=True, help="USB serial of the Pixel (not a host:port wireless target)")
    ap.add_argument("--device-id", default="pixel-11-pro")
    ap.add_argument(
        "--package",
        default="auto",
        choices=["auto", SENTINEL_PACKAGE, COCKPIT_PACKAGE],
        help="Target Android package to enroll (auto prefers com.quantumflex.sentinel)",
    )
    ap.add_argument("--keys-dir", default=os.environ.get(
        "QF_DEVICE_KEYS_DIR", str(Path.home() / ".config" / "quantumflex" / "devices")))
    args = ap.parse_args()

    if ":" in args.serial:
        sys.exit("Refusing a network ADB target; enrollment must run over USB.")

    package = resolve_target_package(args.serial, args.package)
    activity = f"{package}/.MainActivity"
    print(f"Enrolling StrongBox key from package: {package}")

    challenge = secrets.token_bytes(32)
    adb(args.serial, "shell", "run-as", package, "rm", "-f", "files/qf_enroll.json")
    adb(args.serial, "shell", "am", "force-stop", package)
    # The challenge goes into the app's private storage via run-as (debuggable build,
    # authorised USB). The app no longer honours a challenge passed as an intent extra:
    # its activity is exported, so any app could have reset the operator key that way.
    # challenge.hex() is [0-9a-f] only, so it is safe inside the remote shell string.
    adb(args.serial, "shell",
        f"run-as {package} sh -c 'umask 077 && printf %s {challenge.hex()} > files/qf_enroll_request'")
    written = adb(args.serial, "shell", "run-as", package, "cat", "files/qf_enroll_request")
    if written.stdout.decode("ascii", "replace").strip() != challenge.hex():
        sys.exit("Could not place the enrollment challenge in app storage (is the build debuggable?). NOT enrolled.")
    adb(args.serial, "shell", "am", "start", "-n", activity)

    print("If the phone already has an operator key, confirm the replacement on its screen "
          "(the request expires after 2 minutes).")
    raw = None
    for _ in range(120):
        time.sleep(1)
        p = subprocess.run(["adb", "-s", args.serial, "exec-out", "run-as", package, "cat", "files/qf_enroll.json"],
                           capture_output=True)
        if p.returncode == 0 and p.stdout.strip().startswith(b"{"):
            raw = json.loads(p.stdout)
            break
    if raw is None:
        sys.exit("No enrollment result from the device (new APK installed? screen unlocked? "
                 "replacement declined on the phone?). NOT enrolled.")
    if "error" in raw:
        sys.exit(f"Device reported: {raw['error']}")

    chain = [x509.load_der_x509_certificate(base64.b64decode(c)) for c in raw["attestationChain"]]
    for child, issuer in zip(chain, chain[1:]):
        child.verify_directly_issued_by(issuer)

    with urllib.request.urlopen(GOOGLE_ROOTS_URL, timeout=15) as r:
        google_roots = [x509.load_pem_x509_certificate(pem.encode()) for pem in json.loads(r.read())]
    if spki(chain[-1]) not in {spki(root) for root in google_roots}:
        sys.exit("Attestation chain does not end at a Google hardware attestation root. NOT enrolled.")

    desc = parse_key_description(chain[0].extensions.get_extension_for_oid(KEY_DESCRIPTION_OID).value.value)
    if not secrets.compare_digest(desc["challenge"], challenge):
        sys.exit("Attestation challenge mismatch. NOT enrolled.")
    if desc["attestation_security_level"] != STRONGBOX or desc["keymint_security_level"] != STRONGBOX:
        sys.exit(f"Key is not StrongBox-backed ({desc}). NOT enrolled.")

    keys_dir = Path(args.keys_dir)
    keys_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(keys_dir, 0o700)
    out = keys_dir / f"{args.device_id}.pem"
    out.write_bytes(chain[0].public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    os.chmod(out, 0o600)

    import hashlib
    from datetime import datetime, timezone

    receipt_path = keys_dir / f"{args.device_id}.attestation.json"
    receipt = {
        "device_id": args.device_id,
        "package": package,
        "enrolled_at_utc": datetime.now(timezone.utc).isoformat(),
        "attestation_version": desc["attestation_version"],
        "attestation_security_level": desc["attestation_security_level"],
        "keymint_security_level": desc["keymint_security_level"],
        "strongbox_verified": True,
        "chain_length": len(chain),
        "leaf_spki_sha256": hashlib.sha256(spki(chain[0])).hexdigest(),
        "root_spki_sha256": hashlib.sha256(spki(chain[-1])).hexdigest(),
        "attestation_chain_b64": raw["attestationChain"],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    os.chmod(receipt_path, 0o600)

    adb(args.serial, "shell", "run-as", package, "rm", "-f", "files/qf_enroll.json")

    print(f"Enrolled {args.device_id} ({package}): StrongBox key, attestation v{desc['attestation_version']}, "
          f"chain of {len(chain)} to Google root -> {out} (receipt -> {receipt_path})")


if __name__ == "__main__":
    main()
