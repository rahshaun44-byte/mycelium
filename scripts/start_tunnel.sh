#!/usr/bin/env bash
# QuantumFlex Cloudflare Tunnel Runner
# Runs the tunnel in userspace using ~/.local/bin/cloudflared (no sudo required)

set -e

CLOUDFLARED_BIN="${HOME}/.local/bin/cloudflared"

if [ ! -x "$CLOUDFLARED_BIN" ]; then
    echo "[-] Error: cloudflared not found at $CLOUDFLARED_BIN"
    exit 1
fi

TOKEN="$1"

if [ -z "$TOKEN" ]; then
    echo "=========================================================="
    echo " QuantumFlex Cloudflare Tunnel Launcher"
    echo "=========================================================="
    echo "Please paste your Cloudflare Tunnel Token (starts with eyJhIjoi...):"
    read -r -s TOKEN
    echo ""
fi

if [ -z "$TOKEN" ]; then
    echo "[-] Error: Token cannot be empty."
    exit 1
fi

echo "[+] Starting Cloudflare Tunnel with verified binary..."
exec "$CLOUDFLARED_BIN" tunnel run --token "$TOKEN"
