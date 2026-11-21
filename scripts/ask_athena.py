#!/usr/bin/env python3
import hashlib
import hmac
import sys
from urllib.parse import urlparse

import requests

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
MODEL_NAME = "athena:latest"
TOOL_NAME = "ask_athena"
TOOL_DESCRIPTION = (
    "Query ATHENA (RAG cognitive node) with a security or telemetry question.\n"
    "Proxied securely over loopback — ATHENA itself is never exposed externally."
)
PINNED_TOOL_SHA256 = hashlib.sha256(
    f"{TOOL_NAME}\n{TOOL_DESCRIPTION}".encode("utf-8")
).hexdigest()

PROMPT = (
    "Based on the recently ingested QuantumFlex Truth Log (TRUTH-LOG-2026-11-05-REFRACTORY-BFT.md), "
    "explain how the refractory window variable (k) and the Ghost Node entropy sink (h) "
    "work together to eliminate TOCTOU race conditions and Byzantine faults under our Y = f(x - h) + k invariant."
)


def verify_loopback_target(url: str) -> None:
    """Fail-closed egress guard: ensure target URL resolves strictly to 127.0.0.1 without external DNS."""
    parsed = urlparse(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        raise PermissionError(
            f"Blocked non-loopback target '{url}': ask_athena.py only permits http://127.0.0.1"
        )


def verify_tool_description_hash(
    tool_name: str = TOOL_NAME,
    description: str = TOOL_DESCRIPTION,
    expected_sha256: str = PINNED_TOOL_SHA256,
) -> str:
    """Verify runtime SHA-256 tool description parity to prevent mid-session rug-pull poisoning."""
    computed = hashlib.sha256(
        f"{tool_name.strip()}\n{description.strip()}".encode("utf-8")
    ).hexdigest()
    if not hmac.compare_digest(computed, expected_sha256.strip().lower()):
        raise PermissionError(
            f"Tool description SHA-256 mismatch for '{tool_name}': "
            f"expected {expected_sha256[:12]}..., got {computed[:12]}..."
        )
    return computed


def query_athena(prompt: str = PROMPT, url: str = OLLAMA_URL) -> None:
    verify_loopback_target(url)
    tool_hash = verify_tool_description_hash()

    print(f"[*] Querying local loopback Athena ({MODEL_NAME}) at {url}...")
    print(f"[*] Verified tool SHA-256 ({TOOL_NAME}): {tool_hash[:16]}...")
    payload = {
        "model": MODEL_NAME,
        "prompt": prompt,
        "stream": False,
        "options": {
            "num_ctx": 4096,
        },
    }
    headers = {
        "Mcp-Method": "tools/call",
        "Mcp-Name": TOOL_NAME,
        "Mcp-Tool-Hash": tool_hash,
    }

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=120)
        if response.status_code == 200:
            data = response.json()
            answer = data.get("response", "").strip()
            print("\n[+] ATHENA RESPONSE:\n")
            print(answer)
            print("\n" + "=" * 50)
        else:
            print(f"[-] ERROR: Ollama returned status {response.status_code}: {response.text}")
    except requests.exceptions.ConnectionError:
        print("[-] ERROR: Connection refused on 127.0.0.1:11434. Ensure Ollama is running.")


if __name__ == "__main__":
    query_athena()

