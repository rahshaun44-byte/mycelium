#!/bin/sh
# QuantumFlex Telemetry Heartbeat Beacon (Pixel 11 Pro / Titan M3 & Yoga 7 Workstation)
# Communicates over encrypted Tailscale mesh to Yoga 7 gateway

SCRIPT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
MYCELIUM_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

TARGET_HOST="${QF_GATEWAY:-100.72.3.123}"
TARGET_PORT="${QF_GATEWAY_PORT:-8080}"
TARGET="http://${TARGET_HOST}:${TARGET_PORT}/api/v1/telemetry/heartbeat"
NODE_ID="${QF_NODE_ID:-qfx-pixel}"
HARDWARE_CLAIM="${QF_HARDWARE_CLAIM:-Titan-M3}"
TAILSCALE_IP="${QF_TAILSCALE_IP:-100.108.225.93}"
KEY_PATH="${QF_KEY_PATH:-}"

# Parse optional command-line flags
while [ "$#" -gt 0 ]; do
    case "$1" in
        --node|--node-id)
            NODE_ID="$2"; shift 2 ;;
        --gateway)
            TARGET_HOST="$2"; shift 2 ;;
        --port)
            TARGET_PORT="$2"; shift 2 ;;
        --key)
            KEY_PATH="$2"; shift 2 ;;
        --dry-run)
            DRY_RUN=1; shift ;;
        *)
            shift ;;
    esac
done

TARGET="http://${TARGET_HOST}:${TARGET_PORT}/api/v1/telemetry/heartbeat"

# If node is Yoga, default to Yoga Tailscale IP and hardware root
if [ "$NODE_ID" = "qfx-yoga" ]; then
    TAILSCALE_IP="${QF_TAILSCALE_IP:-100.72.3.123}"
    HARDWARE_CLAIM="Pluton-TPM2.0"
    if [ -z "$KEY_PATH" ] && [ -f "$HOME/.config/quantumflex/keys/qf_release_ed25519.pem" ]; then
        KEY_PATH="$HOME/.config/quantumflex/keys/qf_release_ed25519.pem"
    fi
fi

# Gather local entropy from kernel pool
ENTROPY_H=$(cat /proc/sys/kernel/random/entropy_avail 2>/dev/null || echo 0)

TIMESTAMP="${QF_TIMESTAMP:-$(date +%s)}"
NONCE="${QF_NONCE:-$(cat /proc/sys/kernel/random/uuid 2>/dev/null || od -x /dev/urandom 2>/dev/null | head -1 | awk '{print $2$3$4$5}' || echo "nonce_${TIMESTAMP}")}"
SIGNATURE="${QF_PQC_SIGNATURE:-}"

# If signature missing but local key is available, auto-sign via tools/sign_heartbeat.py
if [ -z "$SIGNATURE" ] && [ -n "$KEY_PATH" ] && [ -f "$KEY_PATH" ] && command -v python3 >/dev/null 2>&1; then
    SIGNER_TOOL="${MYCELIUM_DIR}/tools/sign_heartbeat.py"
    if [ -f "$SIGNER_TOOL" ]; then
        SIGNATURE=$(python3 "$SIGNER_TOOL" --node-id "$NODE_ID" --key "$KEY_PATH" --timestamp "$TIMESTAMP" --nonce "$NONCE" --tailscale-ip "$TAILSCALE_IP" 2>/dev/null)
    fi
fi

# Informative diagnostic if signature is still missing
if [ -z "$SIGNATURE" ]; then
    if [ "$NODE_ID" = "qfx-pixel" ]; then
        echo "Notice: Running on qfx-pixel without QF_PQC_SIGNATURE." >&2
        echo "  • On Pixel hardware: Signatures are generated inside the Titan M3 StrongBox by com.quantumflex.cockpit." >&2
        echo "  • When testing on Yoga: Run with '--node qfx-yoga' to auto-sign with the Yoga workstation key." >&2
    else
        echo "Warning: QF_PQC_SIGNATURE is required for authenticated telemetry heartbeat." >&2
    fi
fi

PAYLOAD=$(cat <<EOF
{
    "node_id": "$NODE_ID",
    "timestamp": $TIMESTAMP,
    "nonce": "$NONCE",
    "hardware_claim": "$HARDWARE_CLAIM",
    "entropy_h": $ENTROPY_H,
    "pqc_signature": "$SIGNATURE",
    "pqc_algorithm": "ML-KEM-768",
    "tailscale_ip": "$TAILSCALE_IP",
    "reported_ip": "$TAILSCALE_IP"
}
EOF
)

if [ "${DRY_RUN:-0}" -eq 1 ]; then
    echo "=== QuantumFlex Telemetry Heartbeat Payload (DRY-RUN) ==="
    echo "$PAYLOAD"
    echo "Target: $TARGET"
    exit 0
fi

# Construct payload and emit to API gateway with strict timeout
# Returns 202 Accepted immediately so mobile radio can return to low-power state
if command -v curl >/dev/null 2>&1; then
    curl -s --connect-timeout 3 --max-time 5 -X POST "$TARGET" \
        -H "Content-Type: application/json" \
        -H "X-Node-ID: $NODE_ID" \
        -d "$PAYLOAD" >/dev/null 2>&1
elif command -v wget >/dev/null 2>&1; then
    wget -q -O- --timeout=5 --post-data="$PAYLOAD" \
        --header="Content-Type: application/json" "$TARGET" >/dev/null 2>&1
fi
