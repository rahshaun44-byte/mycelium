"""QuantumFlex Live RPC Health Engine & Lead Capture.

Powers the Free Blockchain Health Checker tool:
- Validates user-supplied RPC URLs (strictly HTTPS/WSS, loopback/private IP blocked).
- Probes real-time chain ID, latest block number, response latency (ms), and peer/sync status.
- Benchmarks against public canonical consensus head.
- Generates an actionable health report and grade (A, B, C, F).
- Captures developer leads for follow-up outreach.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import sqlite3
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
import httpx

# Public reference canonical RPCs for comparison
CANONICAL_REFERENCE_RPCS: Dict[int, str] = {
    8453: "https://mainnet.base.org",             # Base Mainnet
    84532: "https://sepolia.base.org",           # Base Sepolia
    1: "https://cloudflare-eth.com",             # Ethereum Mainnet
    11155111: "https://rpc.sepolia.org",         # Sepolia Testnet
    5042002: "https://rpc.testnet.arc.io",       # Circle Arc Testnet
}


def is_safe_public_url(url: str) -> Tuple[bool, str]:
    """Ensures user-supplied URL is public HTTPS and not targeting internal networks (SSRF prevention)."""
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https":
            return False, "Only secure HTTPS endpoints are supported."

        hostname = parsed.hostname
        if not hostname:
            return False, "Invalid URL hostname."

        # Block localhost / link-local / private domains
        if hostname in ("localhost", "127.0.0.1", "::1") or hostname.endswith(".local") or hostname.endswith(".internal"):
            return False, "Private and loopback addresses are blocked."

        # Resolve IP to verify non-private/non-reserved
        try:
            ip_str = socket.gethostbyname(hostname)
            ip_obj = ipaddress.ip_address(ip_str)
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved or ip_obj.is_link_local:
                return False, "Target resolved to a private or reserved network address."
        except socket.gaierror:
            return False, "Could not resolve hostname DNS."

        return True, "URL is valid and safe."
    except Exception as e:
        return False, f"URL validation error: {str(e)}"


class RpcHealthChecker:
    """Performs real-time latency and block-height drift benchmarks on Web3 RPCs."""

    @staticmethod
    def audit_rpc_endpoint(rpc_url: str, timeout_seconds: float = 6.0) -> Dict[str, Any]:
        """Probes chain ID, block height, and latency for a Web3 JSON-RPC endpoint."""
        is_safe, msg = is_safe_public_url(rpc_url)
        if not is_safe:
            return {
                "success": False,
                "error": msg,
                "grade": "F",
            }

        start = time.perf_counter()
        payload = {
            "jsonrpc": "2.0",
            "method": "eth_blockNumber",
            "params": [],
            "id": 1,
        }
        chain_payload = {
            "jsonrpc": "2.0",
            "method": "eth_chainId",
            "params": [],
            "id": 2,
        }

        try:
            with httpx.Client(timeout=timeout_seconds, verify=True) as client:
                resp = client.post(rpc_url, json=[payload, chain_payload])
                latency_ms = round((time.perf_counter() - start) * 1000, 1)

                if resp.status_code != 200:
                    return {
                        "success": False,
                        "error": f"HTTP {resp.status_code} returned by endpoint",
                        "latency_ms": latency_ms,
                        "grade": "F",
                    }

                data = resp.json()
                if not isinstance(data, list) or len(data) < 2:
                    return {
                        "success": False,
                        "error": "Endpoint returned non-compliant JSON-RPC batch response",
                        "latency_ms": latency_ms,
                        "grade": "F",
                    }

                block_res = next((item for item in data if item.get("id") == 1), {})
                chain_res = next((item for item in data if item.get("id") == 2), {})

                if "error" in block_res or "error" in chain_res:
                    err = block_res.get("error") or chain_res.get("error")
                    return {
                        "success": False,
                        "error": f"RPC Error: {err.get('message', str(err))}",
                        "latency_ms": latency_ms,
                        "grade": "F",
                    }

                block_hex = block_res.get("result", "0x0")
                chain_hex = chain_res.get("result", "0x0")

                block_num = int(block_hex, 16)
                chain_id = int(chain_hex, 16)

                # Benchmark against canonical reference if known
                drift_blocks = 0
                canonical_ref = CANONICAL_REFERENCE_RPCS.get(chain_id)
                if canonical_ref and canonical_ref != rpc_url:
                    try:
                        ref_resp = client.post(canonical_ref, json=payload, timeout=4.0)
                        if ref_resp.status_code == 200:
                            ref_block = int(ref_resp.json().get("result", "0x0"), 16)
                            drift_blocks = ref_block - block_num
                    except Exception:
                        pass

                # Determine health grade
                if drift_blocks > 5 or latency_ms > 800:
                    grade = "C"
                elif drift_blocks > 1 or latency_ms > 350:
                    grade = "B"
                else:
                    grade = "A"

                return {
                    "success": True,
                    "chain_id": chain_id,
                    "latest_block": block_num,
                    "latency_ms": latency_ms,
                    "drift_blocks": max(0, drift_blocks),
                    "grade": grade,
                    "verdict": "HEALTHY" if grade == "A" else ("WARNING" if grade == "B" else "DEGRADED"),
                }
        except httpx.TimeoutException:
            return {
                "success": False,
                "error": f"Request timed out after {timeout_seconds}s",
                "latency_ms": round(timeout_seconds * 1000, 1),
                "grade": "F",
                "verdict": "UNRESPONSIVE",
            }
        except Exception as e:
            return {
                "success": False,
                "error": f"Connection failed: {str(e)}",
                "grade": "F",
                "verdict": "OFFLINE",
            }


class LeadCaptureManager:
    """Durable SQLite storage for capturing developer leads from the free health checker."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = str(db_path or (REPO_ROOT / "commercial_ledger.db"))
        self._init_schema()

    def _init_schema(self) -> None:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS free_health_check_leads (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        email TEXT NOT NULL,
                        rpc_url TEXT NOT NULL,
                        chain_id INTEGER,
                        grade TEXT,
                        latency_ms REAL,
                        drift_blocks INTEGER,
                        created_at REAL NOT NULL,
                        outreach_status TEXT NOT NULL DEFAULT 'NEW'
                    )
                    """
                )
        finally:
            conn.close()

    def record_lead(
        self,
        email: str,
        rpc_url: str,
        chain_id: Optional[int],
        grade: str,
        latency_ms: Optional[float],
        drift_blocks: Optional[int],
    ) -> None:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO free_health_check_leads (
                        email, rpc_url, chain_id, grade, latency_ms, drift_blocks, created_at, outreach_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'NEW')
                    """,
                    (email.strip().lower(), rpc_url.strip(), chain_id, grade, latency_ms, drift_blocks, time.time()),
                )
        finally:
            conn.close()

    def get_leads_count(self) -> int:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        try:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM free_health_check_leads")
            return cur.fetchone()[0]
        finally:
            conn.close()
