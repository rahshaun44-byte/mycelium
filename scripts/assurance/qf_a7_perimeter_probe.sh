#!/usr/bin/env bash
# scripts/assurance/qf_a7_perimeter_probe.sh
set -euo pipefail

YOGA_TS_IP="${1:?Usage: $0 <quant-yoga-tailscale-ip>}"
FORBIDDEN_PORTS=(5432 5433 8181 9444)
FAILURES=0

echo "[*] Initiating QF-A7 Synthetic Perimeter Probe from $(hostname) -> ${YOGA_TS_IP}"

for PORT in "${FORBIDDEN_PORTS[@]}"; do
    if timeout 2 bash -c "</dev/tcp/${YOGA_TS_IP}/${PORT}" 2>/dev/null; then
        echo "[!] BREACH: Port ${PORT} on quant-yoga is REACHABLE from restricted worker!"
        FAILURES=$((FAILURES + 1))
    else
        echo "[+] PASS: Port ${PORT} blocked (Fail-Closed verified)"
    fi
done

if [ "${FAILURES}" -gt 0 ]; then
    echo "[!] PERIMETER VERIFICATION FAILED: ${FAILURES} port(s) exposed."
    exit 1
fi

echo "[+] QF-A7 Perimeter Verification: 100% COMPLIANT (Zero privileged ports exposed)"

