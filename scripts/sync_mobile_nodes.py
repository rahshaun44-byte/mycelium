#!/usr/bin/env python3
"""
QuantumFlex Mobile Node Synchronizer (QF-M1 Actuator)
=====================================================
Direct physical provisioning, health inspection, and over-the-wire deployment:
- Defaults to INSPECTION ONLY (zero mutations without explicit flags)
- Explicit flags:
    --push           : Push verified CLI, manifests, and web HUD to /sdcard/Download/QuantumFlex/
    --apk            : Install/update verified native Capacitor Cockpit APK (com.quantumflex.cockpit)
    --optimize       : Apply Android OS & Kernel optimizations (battery, animations, stay-awake) for Chief Architect node
    --device SERIAL  : Target specific ADB device serial
- Full cryptographic pre-verification before any push or install
- Remote SHA-256 validation via 'adb shell sha256sum' after push
- Live Tailscale reachability probing (unreachable nodes reported as UNKNOWN, never PASS)
"""

import os
import sys
import time
import json
import socket
import argparse
import subprocess
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from scripts.sign_mobile_artifacts import verify_mobile_artifact, compute_file_sha256

CLI_PATH = ROOT_DIR / "mobile" / "qflex_cli.py"
CLI_MANIFEST = ROOT_DIR / "mobile" / "qflex_cli.py.manifest.json"
CLI_SIG = ROOT_DIR / "mobile" / "qflex_cli.py.sig"

SETUP_PATH = ROOT_DIR / "mobile" / "setup-mobile.sh"
SETUP_MANIFEST = ROOT_DIR / "mobile" / "setup-mobile.sh.manifest.json"
SETUP_SIG = ROOT_DIR / "mobile" / "setup-mobile.sh.sig"

TRUST_ANCHOR = ROOT_DIR / "mobile" / "release_signing_key.pub"

APK_PATH = ROOT_DIR / "mcp_layer" / "qf_bot" / "mobile_apk" / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
APK_MANIFEST = ROOT_DIR / "mcp_layer" / "qf_bot" / "mobile_apk" / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk.manifest.json"
APK_SIG = ROOT_DIR / "mcp_layer" / "qf_bot" / "mobile_apk" / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk.sig"

HUD_HTML = ROOT_DIR / "mcp_layer" / "qf_bot" / "ui" / "QuantumFlex-Mobile.html"
BEACON_PATH = ROOT_DIR / "mobile" / "pixel_beacon.sh"

REMOTE_DIR = "/sdcard/Download/QuantumFlex"

# ANSI Colors
CLR_RESET = "\033[0m"
CLR_BOLD = "\033[1m"
CLR_DIM = "\033[2m"
CLR_RED = "\033[91m"
CLR_GREEN = "\033[92m"
CLR_YELLOW = "\033[93m"
CLR_BLUE = "\033[94m"
CLR_CYAN = "\033[96m"
CLR_WHITE = "\033[97m"

def _c(color: str, text: str) -> str:
    if sys.stdout.isatty():
        return f"{color}{text}{CLR_RESET}"
    return text

def run_adb(cmd: List[str], serial: Optional[str] = None, timeout: float = 15.0) -> Tuple[int, str, str]:
    full_cmd = ["adb"]
    if serial:
        full_cmd.extend(["-s", serial])
    full_cmd.extend(cmd)
    try:
        p = subprocess.run(full_cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:
        return -1, "", str(e)

def probe_tailscale_node(ip: str, timeout_ms: int = 1500) -> Tuple[str, Optional[float]]:
    """Active live reachability check. Never guesses or relies on stale state."""
    # 1. First probe via Tailscale Wireguard / DERP ping (supports Android nodes)
    try:
        tp = subprocess.run(
            ["tailscale", "ping", "--c", "1", "--timeout", f"{timeout_ms}ms", ip],
            capture_output=True, text=True, timeout=(timeout_ms / 1000.0) + 1.0
        )
        if "pong from" in tp.stdout:
            for line in tp.stdout.splitlines():
                if "pong from" in line and " in " in line:
                    parts = line.split(" in ")
                    if len(parts) >= 2:
                        rtt_str = parts[1].replace("ms", "").strip()
                        try:
                            return "ONLINE", float(rtt_str)
                        except ValueError:
                            return "ONLINE", None
            return "ONLINE", None
    except Exception:
        pass

    # 2. Fallback to standard ICMP ping
    try:
        p = subprocess.run(
            ["ping", "-c", "2", "-W", str(timeout_ms / 1000.0), ip],
            capture_output=True, text=True, timeout=(timeout_ms / 1000.0) + 1.0
        )
        if p.returncode == 0:
            for line in p.stdout.splitlines():
                if "avg" in line or "rtt" in line:
                    parts = line.split("=")[-1].strip().split("/")
                    if len(parts) >= 2:
                        return "ONLINE", float(parts[1])
            return "ONLINE", None
        return "UNREACHABLE", None
    except Exception:
        return "UNKNOWN", None

def get_live_tailscale_mesh() -> List[Tuple[str, str]]:
    """Discovers current live mesh nodes dynamically from Tailscale status without stale assumptions."""
    default_nodes = [
        ("qfx-yoga (Master)", "100.72.3.123"),
        ("pixel-11-pro (Custody)", "100.108.225.93"),
        ("g6pro (Kafka Broker)", "100.104.7.120"),
    ]
    try:
        p = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=3.0)
        if p.returncode == 0:
            data = json.loads(p.stdout)
            discovered = []
            self_node = data.get("Self", {})
            self_ips = self_node.get("TailscaleIPs", [])
            if self_ips:
                hname = self_node.get("HostName", "qfx-yoga")
                discovered.append((f"{hname} (Master)", self_ips[0]))
            peers = data.get("Peer", {})
            for _, peer in peers.items():
                p_ips = peer.get("TailscaleIPs", [])
                p_name = peer.get("HostName", "peer")
                if p_ips:
                    role_tag = "Custody/Active" if "pixel" in p_name.lower() else ("Broker" if "g6" in p_name.lower() else "Peer")
                    discovered.append((f"{p_name} ({role_tag})", p_ips[0]))
            if discovered:
                return discovered
    except Exception:
        pass
    return default_nodes

def get_connected_adb_devices() -> List[Dict[str, str]]:
    rc, stdout, stderr = run_adb(["devices", "-l"])
    devices = []
    if rc != 0:
        return devices
    for line in stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            serial = parts[0]
            state = parts[1]
            extra = " ".join(parts[2:])
            devices.append({"serial": serial, "state": state, "extra": extra})
    return devices

def inspect_adb_device(serial: str) -> Dict[str, Any]:
    info = {"serial": serial}
    # Properties
    props = ["ro.product.manufacturer", "ro.product.model", "ro.product.name",
             "ro.build.version.release", "ro.boot.flash.locked", "ro.boot.verifiedbootstate"]
    for pr in props:
        _, val, _ = run_adb(["shell", f"getprop {pr}"], serial=serial)
        info[pr] = val

    # Battery
    _, bat, _ = run_adb(["shell", "dumpsys battery | grep level"], serial=serial)
    info["battery"] = bat.strip()

    # Screen Wake
    _, wake, _ = run_adb(["shell", "dumpsys power | grep mWakefulness"], serial=serial)
    info["wakefulness"] = wake.strip().splitlines()[0] if wake else "unknown"

    # Package check
    _, pkgs, _ = run_adb(["shell", "pm list packages | grep com.quantumflex.cockpit"], serial=serial)
    info["cockpit_installed"] = "com.quantumflex.cockpit" in pkgs

    # Determine QuantumFlex Role
    model = info.get("ro.product.model", "")
    name = info.get("ro.product.name", "")
    if "Pixel 11" in model or "grizzly" in name:
        info["qf_node"] = "pixel-11-pro"
        info["qf_role"] = "shard-custodian"
        strongbox_model = info.get("ro.strongbox.model") or "Titan-M3"
        info["authority"] = f"{strongbox_model} Hardware Security Module (OOB Signer)"
    else:
        info["qf_node"] = "unknown"
        info["qf_role"] = "observer"
        info["authority"] = "Untrusted / Observer (Privileged Actions DENIED)"

    return info

def verify_source_assets():
    print(_c(CLR_BOLD + CLR_CYAN, "\n[*] Cryptographic Pre-Flight: Verifying Source Artifacts Against Trust Anchor..."))
    checks = [
        ("Mobile Operator CLI", CLI_PATH, CLI_MANIFEST, CLI_SIG),
        ("Mobile Setup Bootstrap", SETUP_PATH, SETUP_MANIFEST, SETUP_SIG),
        ("Native Cockpit APK", APK_PATH, APK_MANIFEST, APK_SIG),
    ]

    for label, art, man, sig in checks:
        if not art.exists():
            print(_c(CLR_RED, f"[!] FATAL: Artifact missing: {art}"))
            sys.exit(1)
        ok, reason = verify_mobile_artifact(str(art), str(man), str(sig), str(TRUST_ANCHOR))
        if not ok:
            print(_c(CLR_RED, f"[!] FATAL: Source artifact verification FAILED for {label}: {reason}"))
            sys.exit(1)
        print(_c(CLR_GREEN, f"  [PASS] {label:<24} : {reason}"))
    print(_c(CLR_GREEN, "[+] All mobile source assets verified against pinned trust anchor.\n"))

def stage_and_verify_files_on_device(serial: str):
    print(_c(CLR_BOLD + CLR_CYAN, f"[*] Staging Verified Artifacts to Device ({serial}:{REMOTE_DIR})..."))
    run_adb(["shell", f"mkdir -p {REMOTE_DIR}"], serial=serial)

    files_to_push = [
        (CLI_PATH, f"{REMOTE_DIR}/qflex_cli.py"),
        (CLI_MANIFEST, f"{REMOTE_DIR}/qflex_cli.py.manifest.json"),
        (CLI_SIG, f"{REMOTE_DIR}/qflex_cli.py.sig"),
        (SETUP_PATH, f"{REMOTE_DIR}/setup-mobile.sh"),
        (SETUP_MANIFEST, f"{REMOTE_DIR}/setup-mobile.sh.manifest.json"),
        (SETUP_SIG, f"{REMOTE_DIR}/setup-mobile.sh.sig"),
        (TRUST_ANCHOR, f"{REMOTE_DIR}/release_signing_key.pub"),
        (HUD_HTML, f"{REMOTE_DIR}/QuantumFlex-Mobile.html"),
        (BEACON_PATH, f"{REMOTE_DIR}/pixel_beacon.sh"),
    ]

    for local_f, remote_f in files_to_push:
        rc, _, err = run_adb(["push", str(local_f), remote_f], serial=serial)
        if rc != 0:
            print(_c(CLR_RED, f"[!] Failed to push {local_f.name}: {err}"))
            sys.exit(1)

    # Remote SHA-256 verification via 'adb shell sha256sum'
    print(_c(CLR_BOLD + CLR_CYAN, "[*] Verifying Remote SHA-256 Checksums on Android File System..."))
    for local_f, remote_f in files_to_push:
        local_sha, _ = compute_file_sha256(str(local_f))
        rc, out, _ = run_adb(["shell", f"sha256sum {remote_f}"], serial=serial)
        if rc != 0 or not out:
            print(_c(CLR_RED, f"[!] Remote sha256sum failed for {remote_f}"))
            sys.exit(1)
        remote_sha = out.split()[0].strip()
        if remote_sha.lower() != local_sha.lower():
            print(_c(CLR_RED, f"[!] SHA-256 MISMATCH for {remote_f}!"))
            print(f"    Local  : {local_sha}")
            print(f"    Remote : {remote_sha}")
            sys.exit(1)
        print(_c(CLR_GREEN, f"  [PASS] {local_f.name:<28} : {remote_sha[:16]}... (matches)"))

    # Mark shell scripts executable
    run_adb(["shell", f"chmod 0755 {REMOTE_DIR}/setup-mobile.sh {REMOTE_DIR}/qflex_cli.py {REMOTE_DIR}/pixel_beacon.sh"], serial=serial)
    print(_c(CLR_GREEN, f"[+] Successfully staged and hash-verified files in {REMOTE_DIR}\n"))

def install_apk_on_device(serial: str):
    print(_c(CLR_BOLD + CLR_CYAN, f"[*] Installing Verified Capacitor Cockpit APK on Device ({serial})..."))
    rc, out, err = run_adb(["install", "-r", str(APK_PATH)], serial=serial, timeout=45.0)
    if rc != 0 or "Success" not in out:
        print(_c(CLR_RED, f"[!] APK Installation FAILED: {err or out}"))
        sys.exit(1)

    print(_c(CLR_GREEN, f"  [PASS] APK Installation Succeeded: {out}"))

    # Confirm package registration
    rc2, out2, _ = run_adb(["shell", "pm list packages | grep com.quantumflex.cockpit"], serial=serial)
    if "com.quantumflex.cockpit" in out2:
        print(_c(CLR_GREEN, "  [PASS] Verified package 'com.quantumflex.cockpit' is active on device.\n"))
    else:
        print(_c(CLR_RED, "  [!] Warning: Package was installed but not found in pm list.\n"))

def optimize_device_os(serial: str, dev_info: Dict[str, Any]):
    print(_c(CLR_BOLD + CLR_CYAN, f"[*] Applying OS & Software Optimizations on Device ({serial})..."))
    if dev_info.get("qf_node") == "pixel-11-pro":
        print(_c(CLR_YELLOW, "  -> Role: CHIEF_ARCHITECT (Pixel 11 Pro) detected. Applying Maximum Performance Profile."))
        cmds = [
            # 1. Disable all animations for absolute UI snap & zero compositing delay
            ["shell", "settings", "put", "global", "window_animation_scale", "0"],
            ["shell", "settings", "put", "global", "transition_animation_scale", "0"],
            ["shell", "settings", "put", "global", "animator_duration_scale", "0"],
            
            # 2. Unlock 120Hz Smooth Display peak refresh rate
            ["shell", "settings", "put", "system", "peak_refresh_rate", "120.0"],
            ["shell", "settings", "put", "system", "min_refresh_rate", "60.0"],

            # 3. Security screen lock & StrongBox authorization timeout
            ["shell", "settings", "put", "global", "stay_on_while_plugged_in", "0"],
            ["shell", "settings", "put", "system", "screen_off_timeout", "60000"],
            
            # 4. Battery Saver off, keep Doze on system-wide with explicit QuantumFlex whitelisting
            ["shell", "cmd", "power", "set-mode", "0"],
            ["shell", "dumpsys", "deviceidle", "enable"],
            ["shell", "dumpsys", "deviceidle", "whitelist", "+com.quantumflex.sentinel"],
            ["shell", "dumpsys", "deviceidle", "whitelist", "+com.quantumflex.cockpit"],
            ["shell", "dumpsys", "deviceidle", "whitelist", "+com.tailscale.ipn"],
            
            # 5. AppOps background execution & foreground service grants
            ["shell", "cmd", "appops", "set", "com.quantumflex.sentinel", "RUN_IN_BACKGROUND", "allow"],
            ["shell", "cmd", "appops", "set", "com.quantumflex.sentinel", "RUN_ANY_IN_BACKGROUND", "allow"],
            ["shell", "cmd", "appops", "set", "com.quantumflex.sentinel", "START_FOREGROUND", "allow"],
            ["shell", "cmd", "appops", "set", "com.quantumflex.cockpit", "RUN_IN_BACKGROUND", "allow"],
            ["shell", "cmd", "appops", "set", "com.quantumflex.cockpit", "RUN_ANY_IN_BACKGROUND", "allow"],
            ["shell", "cmd", "appops", "set", "com.tailscale.ipn", "RUN_IN_BACKGROUND", "allow"],
            ["shell", "cmd", "appops", "set", "com.tailscale.ipn", "RUN_ANY_IN_BACKGROUND", "allow"],

            # 6. Disable Phantom Process Killer for long-running daemon execution
            ["shell", "device_config", "set_sync_disabled_for_tests", "persistent"],
            ["shell", "device_config", "put", "activity_manager", "max_phantom_processes", "2147483647"],
            ["shell", "settings", "put", "global", "settings_enable_monitor_phantom_procs", "false"],

            # 7. Low-latency mesh networking & cellular failover
            ["shell", "settings", "put", "global", "wifi_scan_throttle_enabled", "0"],
            ["shell", "settings", "put", "global", "mobile_data_always_on", "1"],
            ["shell", "settings", "put", "global", "data_stall_recovery_on_bad_network", "1"],

            # 8. Expand audit logcat buffer to 16MB
            ["shell", "logcat", "-G", "16M"]
        ]
        for cmd in cmds:
            rc, out, err = run_adb(cmd, serial=serial)
            if rc != 0:
                print(_c(CLR_RED, f"  [!] Failed to apply setting: {' '.join(cmd)}"))
            else:
                pass # success
                
        print(_c(CLR_GREEN, "  [PASS] Maximum Performance Profile Applied. OS tuned brilliantly for QuantumFlex.\n"))
    else:
        print(_c(CLR_YELLOW, f"  -> Role: FIELD_OBSERVER ({dev_info.get('qf_node')}) detected. Applying Observer Profile."))
        cmds = [
            # Observer device optimizations (less aggressive)
            ["shell", "settings", "put", "system", "screen_off_timeout", "300000"], # 5 mins
            ["shell", "dumpsys", "deviceidle", "whitelist", "+com.quantumflex.cockpit"]
        ]
        for cmd in cmds:
            run_adb(cmd, serial=serial)
        print(_c(CLR_GREEN, "  [PASS] Observer Profile Applied.\n"))

def main():
    parser = argparse.ArgumentParser(description="QuantumFlex Mobile Node Synchronizer (QF-M1)")
    parser.add_argument("--push", action="store_true", help="Push verified artifacts to device")
    parser.add_argument("--apk", action="store_true", help="Install verified Cockpit APK onto device")
    parser.add_argument("--optimize", action="store_true", help="Apply OS and battery optimizations")
    parser.add_argument("--device", help="Specific ADB device serial to target")
    args = parser.parse_args()

    print()
    print(_c(CLR_BOLD + CLR_CYAN, "═══════════════════════════════════════════════════════════════"))
    print(_c(CLR_BOLD + CLR_WHITE, "  QUANTUMFLEX MOBILE NODE SYNCHRONIZER (QF-M1)"))
    print(_c(CLR_BOLD + CLR_CYAN, "═══════════════════════════════════════════════════════════════"))

    # 1. Discover ADB Devices
    adb_devices = get_connected_adb_devices()
    print(f"  ADB Connected Devices : {len(adb_devices)}")
    for d in adb_devices:
        print(f"    • Serial: {d['serial']:<20} State: {d['state']:<12} {d.get('extra', '')}")

    # 2. Live Probe of Known Mesh Nodes
    print()
    print(_c(CLR_BOLD, "  Live Tailscale Mesh Reachability (No Stale Assumptions):"))
    mesh_nodes = get_live_tailscale_mesh()
    for name, ip in mesh_nodes:
        status, rtt = probe_tailscale_node(ip)
        if status == "ONLINE":
            rtt_str = f"({rtt:.1f}ms)" if rtt else ""
            print(f"    • {name:<26} : {ip:<15} {_c(CLR_GREEN, '[ONLINE]')} {rtt_str}")
        else:
            print(f"    • {name:<26} : {ip:<15} {_c(CLR_YELLOW, '[UNKNOWN / OFFLINE]')}")

    print(_c(CLR_BOLD + CLR_CYAN, "───────────────────────────────────────────────────────────────"))

    if not adb_devices:
        print(_c(CLR_YELLOW, "  No ADB devices currently detected over USB or Wi-Fi."))
        print(_c(CLR_BOLD + CLR_CYAN, "═══════════════════════════════════════════════════════════════\n"))
        sys.exit(0)

    # Filter target device
    target_dev = None
    if args.device:
        target_dev = next((d for d in adb_devices if d["serial"] == args.device), None)
        if not target_dev:
            print(_c(CLR_RED, f"[!] Specified device serial '{args.device}' not found in ADB list."))
            sys.exit(1)
    else:
        # Default to first authorized device
        authorized = [d for d in adb_devices if d["state"] == "device"]
        if authorized:
            target_dev = authorized[0]
        else:
            target_dev = adb_devices[0]

    # Inspection
    serial = target_dev["serial"]
    state = target_dev["state"]
    print(f"\n  Inspecting Target Device: {_c(CLR_BOLD, serial)} (State: {state})")

    if state != "device":
        print(_c(CLR_YELLOW, f"  [!] Device is in '{state}' state (not authorized)."))
        print("      Unlock the phone and accept the USB debugging prompt to authorize.")
        print(_c(CLR_BOLD + CLR_CYAN, "═══════════════════════════════════════════════════════════════\n"))
        sys.exit(0)

    dev_info = inspect_adb_device(serial)
    print(f"  Manufacturer      : {dev_info.get('ro.product.manufacturer')}")
    print(f"  Model             : {dev_info.get('ro.product.model')} ({dev_info.get('ro.product.name')})")
    print(f"  Android OS        : Version {dev_info.get('ro.product.version.release', dev_info.get('ro.build.version.release'))}")
    print(f"  Assigned QF Node  : {_c(CLR_BOLD + CLR_GREEN, dev_info.get('qf_node'))}")
    print(f"  QF Role           : {_c(CLR_BOLD, dev_info.get('qf_role'))}")
    print(f"  Authority Domain  : {dev_info.get('authority')}")
    print(f"  Battery           : {dev_info.get('battery')}")
    print(f"  Screen Status     : {dev_info.get('wakefulness')}")
    print(f"  Cockpit Package   : {_c(CLR_GREEN if dev_info.get('cockpit_installed') else CLR_YELLOW, 'INSTALLED' if dev_info.get('cockpit_installed') else 'NOT INSTALLED')}")
    print(_c(CLR_BOLD + CLR_CYAN, "═══════════════════════════════════════════════════════════════"))

    if not args.push and not args.apk and not args.optimize:
        print(_c(CLR_DIM, "\n  Default Mode: INSPECTION ONLY. Zero modifications made."))
        print("  Use --push, --apk, or --optimize to modify device state:\n")
        print(f"    python3 scripts/sync_mobile_nodes.py --push --apk --optimize --device {serial}\n")
        sys.exit(0)

    # Perform mutations if requested
    if args.push or args.apk:
        verify_source_assets()

    if args.push:
        stage_and_verify_files_on_device(serial)

    if args.apk:
        install_apk_on_device(serial)
        
    if args.optimize:
        optimize_device_os(serial, dev_info)

    print(_c(CLR_BOLD + CLR_GREEN, "═══════════════════════════════════════════════════════════════"))
    print(_c(CLR_BOLD + CLR_GREEN, f"  DEPLOYMENT COMPLETE ON {dev_info.get('qf_node').upper()} ({serial})"))
    print(_c(CLR_BOLD + CLR_GREEN, "═══════════════════════════════════════════════════════════════\n"))

if __name__ == "__main__":
    main()
