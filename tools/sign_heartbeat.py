#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════
  QUANTUM FLEX: EDGE TELEMETRY HEARTBEAT SIGNING UTILITY
═════════════════════════════════════════════════════════════════════
Generates canonical QF-EDGE-TRUST-v2 cryptographic signatures for node
heartbeat payloads using local enrolled private keys (e.g. Ed25519 on Yoga).

Usage:
  python3 tools/sign_heartbeat.py --node-id qfx-yoga --key ~/.config/quantumflex/keys/qf_release_ed25519.pem
  python3 tools/sign_heartbeat.py --payload payload.json --key <key_path>
"""

import argparse
import json
import os
import pathlib
import sys
import time
from typing import Any, Dict

ROOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.edge_verification import sign_heartbeat_v2
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519


def main():
    parser = argparse.ArgumentParser(description="Sign QuantumFlex edge heartbeat payload")
    parser.add_argument("--node-id", default="qfx-yoga", help="Node ID (e.g. qfx-yoga, qfx-pixel)")
    parser.add_argument("--key", default=None, help="Path to PEM private key")
    parser.add_argument("--timestamp", type=int, default=None, help="Unix timestamp (defaults to current time)")
    parser.add_argument("--nonce", default=None, help="Cryptographic nonce (defaults to random 16-byte hex)")
    parser.add_argument("--hardware-claim", default="Titan-M3", help="Hardware claim string")
    parser.add_argument("--entropy-h", type=float, default=0.0, help="Local entropy estimate")
    parser.add_argument("--tailscale-ip", default="100.72.3.123", help="Tailscale IP")
    parser.add_argument("--json", action="store_true", help="Output full JSON payload with signature")
    args = parser.parse_args()

    # Determine default key if not provided
    key_path = None
    if args.key:
        key_path = pathlib.Path(args.key)
    else:
        default_yoga_key = pathlib.Path.home() / ".config" / "quantumflex" / "keys" / "qf_release_ed25519.pem"
        if default_yoga_key.exists() and args.node_id == "qfx-yoga":
            key_path = default_yoga_key

    if not key_path or not key_path.exists():
        sys.stderr.write(f"Error: Private key file not found for node '{args.node_id}'.\n")
        if args.node_id == "qfx-pixel":
            sys.stderr.write("Note: For qfx-pixel, the private key is physically sealed inside the Pixel's Titan M3 StrongBox hardware chip.\n")
            sys.stderr.write("Signatures must be generated on-device via com.quantumflex.cockpit or supplied via QF_PQC_SIGNATURE.\n")
        sys.exit(1)

    key_bytes = key_path.read_bytes()
    privkey = serialization.load_pem_private_key(key_bytes, password=None)

    ts = int(time.time()) if args.timestamp is None else int(args.timestamp)
    nonce = args.nonce

    body: Dict[str, Any] = {
        "node_id": args.node_id,
        "timestamp": ts,
        "nonce": nonce or "placeholder",
        "hardware_claim": args.hardware_claim,
        "entropy_h": args.entropy_h,
        "pqc_algorithm": "ML-KEM-768",
        "tailscale_ip": args.tailscale_ip,
        "reported_ip": args.tailscale_ip,
    }

    sig_b64, final_ts, final_nonce = sign_heartbeat_v2(
        node_id=args.node_id,
        private_key=privkey,
        body=body,
        timestamp=ts,
        nonce=nonce,
    )

    body["timestamp"] = final_ts
    body["nonce"] = final_nonce
    body["pqc_signature"] = sig_b64

    if args.json:
        print(json.dumps(body, indent=2))
    else:
        # Just print signature for environment variable assignment
        print(sig_b64)


if __name__ == "__main__":
    main()
