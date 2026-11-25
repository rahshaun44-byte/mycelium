#!/usr/bin/env python3
"""
QuantumFlex AI Training Factory — Privacy & Household Boundary Scrubber.

Ensures no household identifiers (MAC addresses, LAN IPs, personal emails,
secrets, tokens, or local home paths) ever enter training or evaluation datasets.
"""

import re
from typing import Any, Dict, List, Tuple

# Patterns that must never appear in approved training or evaluation datasets.
SENSITIVE_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("mac_address", re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")),
    (
        "private_lan_ip",
        re.compile(
            r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
        ),
    ),
    ("email_address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    (
        "secret_key_token",
        re.compile(
            r"\b(?:sk_(?:live|test)_[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35})\b"
        ),
    ),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("home_user_path", re.compile(r"/home/[A-Za-z0-9._-]+/")),
    ("tailscale_ip", re.compile(r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b")),
]

REDACTED_TOKEN = {
    "mac_address": "[REDACTED_MAC]",
    "private_lan_ip": "[REDACTED_LAN_IP]",
    "email_address": "[REDACTED_EMAIL]",
    "secret_key_token": "[REDACTED_SECRET]",
    "private_key_block": "[REDACTED_PRIVATE_KEY]",
    "home_user_path": "/home/[REDACTED_USER]/",
    "tailscale_ip": "[REDACTED_TAILSCALE_IP]",
}


def scan_text(text: str) -> List[Dict[str, str]]:
    """Return all sensitive pattern findings in a string."""
    if not text:
        return []
    findings: List[Dict[str, str]] = []
    for kind, pattern in SENSITIVE_PATTERNS:
        for match in pattern.finditer(text):
            findings.append({"kind": kind, "match": match.group(0)})
    return findings


def scrub_text(text: str) -> Tuple[str, List[str]]:
    """Redact all sensitive patterns in a string; returns (scrubbed_text, kinds_redacted)."""
    if not text:
        return text, []
    redacted_kinds: List[str] = []
    out = text
    for kind, pattern in SENSITIVE_PATTERNS:
        if pattern.search(out):
            out = pattern.sub(REDACTED_TOKEN[kind], out)
            redacted_kinds.append(kind)
    return out, redacted_kinds


def scrub_record(record: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Recursively scrub all string fields of a JSON-serializable dataset record."""
    kinds: List[str] = []

    def _walk(obj: Any) -> Any:
        if isinstance(obj, str):
            cleaned, found = scrub_text(obj)
            kinds.extend(found)
            return cleaned
        if isinstance(obj, list):
            return [_walk(v) for v in obj]
        if isinstance(obj, dict):
            return {k: _walk(v) for k, v in obj.items()}
        return obj

    cleaned_record = _walk(record)
    return cleaned_record, sorted(set(kinds))


def scan_record(record: Dict[str, Any]) -> List[Dict[str, str]]:
    """Recursively scan a record and return any sensitive findings (fail-closed audit)."""
    findings: List[Dict[str, str]] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, str):
            findings.extend(scan_text(obj))
        elif isinstance(obj, list):
            for v in obj:
                _walk(v)
        elif isinstance(obj, dict):
            for v in obj.values():
                _walk(v)

    _walk(record)
    return findings
