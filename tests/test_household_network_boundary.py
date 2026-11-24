"""Household network boundary (owner requirement, 2026-11-24).

The home LAN and Wi-Fi are shared with the owner's partner and her son. QuantumFlex
must never capture, sniff, scan or probe their devices or traffic: Pennsylvania
requires all-party consent to intercept communications, and accessing other people's
devices without permission is unlawful. QuantumFlex talks only to its own enrolled
nodes (Tailscale addresses / localhost).

This test fails if packet-capture, sniffing or network-scanning tooling appears in
the running code. Reading the host's own ARP cache (/proc/net/arp) for the enrolled
nodes' addresses is allowed; collision records must not store foreign MACs (see
tests/test_ip_collision_guard.py).
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ["api_node", "mcp_layer", "sentinel", "scripts", "src", "pqc-immune-daemon", "amara"]
SCAN_FILES = ["monitor_mesh.py", "active_defense.py"]
FORBIDDEN = re.compile(
    r"^\s*(import|from)\s+(scapy|pcapy|pyshark|dpkt|nmap|netfilterqueue)\b"
    r"|[\"'](tcpdump|tshark|dumpcap|nmap|masscan|arp-scan|arpspoof|ettercap|bettercap|aircrack-ng|airodump-ng|aireplay-ng)[\"']"
    r"|IFF_PROMISC|PACKET_MR_PROMISC"
    r"|\.hosts\(\)",  # ipaddress network sweep
    re.MULTILINE,
)


def _files():
    for d in SCAN_DIRS:
        base = ROOT / d
        if base.is_dir():
            for p in base.rglob("*"):
                if p.suffix in {".py", ".sh"} and "__pycache__" not in p.parts:
                    yield p
    for f in SCAN_FILES:
        if (ROOT / f).is_file():
            yield ROOT / f


def test_no_packet_capture_or_lan_scanning_in_running_code():
    hits = []
    for p in _files():
        text = p.read_text(encoding="utf-8", errors="ignore")
        for m in FORBIDDEN.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            hits.append(f"{p.relative_to(ROOT)}:{line}: {m.group(0).strip()}")
    assert not hits, "household boundary violated (capture/scan tooling):\n" + "\n".join(hits)


def test_boundary_pattern_catches_the_things_it_must():
    for bad in ["import scapy.all as s", "from pyshark import LiveCapture",
                'subprocess.run(["nmap", "-sn", net])', 'subprocess.run(["tcpdump", "-i", "wlp3s0"])',
                "for h in ipaddress.ip_network('192.168.4.0/22').hosts(): ping(h)"]:
        assert FORBIDDEN.search(bad), bad
    for ok in ['Path("/proc/net/arp").read_text()', "socket.create_connection((tailscale_ip, 9094))"]:
        assert not FORBIDDEN.search(ok), ok
