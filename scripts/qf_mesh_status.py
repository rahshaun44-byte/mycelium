#!/usr/bin/env python3
"""
QuantumFlex CLI: Mesh Status Probe
==================================
Usage:
  python3 scripts/qf_mesh_status.py [--json] [--timeout 2.0]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mcp_layer.mesh_discovery import MeshDiscoveryEngine, format_mesh_status


def main() -> int:
    parser = argparse.ArgumentParser(description="QuantumFlex Sovereign Mesh Status")
    parser.add_argument("--json", action="store_true", help="Output raw JSON snapshot")
    parser.add_argument("--timeout", type=float, default=2.0, help="Per-node probe timeout (seconds)")
    args = parser.parse_args()

    engine = MeshDiscoveryEngine(timeout_sec=args.timeout)
    snapshot = asyncio.run(engine.scan_mesh())

    if args.json:
        print(json.dumps(snapshot.to_dict(), indent=2))
    else:
        print(format_mesh_status(snapshot))

    return 0 if snapshot.mesh_healthy else 1


if __name__ == "__main__":
    sys.exit(main())
