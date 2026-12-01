#!/usr/bin/env bash
# QuantumFlex Zero-Leak Alchemy Webhook Provisioner
# Registers $eventTopics + Custom (GRAPHQL) + Address Activity webhooks via Alchemy Notify API,
# and writes per-webhook signing keys directly to .env (chmod 600) without printing secrets.
#
# Usage:
#   NETWORK=ARC_TESTNET ./provision-webhooks.sh
#   NETWORK=BASE_SEPOLIA ./provision-webhooks.sh
#   NETWORK=ETH_SEPOLIA ./provision-webhooks.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NETWORK="${NETWORK:-ARC_TESTNET}"
FUNNEL_PORT="${FUNNEL_PORT:-10000}"
TS_DNS="quant-yoga-7-2-in-1-14akp10.tailad5805.ts.net"
PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-https://${TS_DNS}:${FUNNEL_PORT}}"
ENV_OUT="${SCRIPT_DIR}/.env"

# Load ALCHEMY_AUTH_TOKEN safely from ~/.env if not already in environment
if [[ -z "${ALCHEMY_AUTH_TOKEN:-}" ]] && [[ -f "${HOME}/.env" ]]; then
  ALCHEMY_AUTH_TOKEN="$(grep -E '^ALCHEMY_AUTH_TOKEN=' "${HOME}/.env" | tail -n 1 | cut -d= -f2- || true)"
fi

if [[ -z "${ALCHEMY_AUTH_TOKEN:-}" ]]; then
  echo "[!] Missing ALCHEMY_AUTH_TOKEN in ~/.env. Add it safely first (see instructions)." >&2
  exit 1
fi

# Map QuantumFlex canonical contracts & wallets per chain
WALLETS_JSON='[
  "0x57Eb04f61f768Fc604A028c14eDA56346a3356bC",
  "0x79684FA8c191748f63969988BF68e0368a1287D5",
  "0x5f327864f032c7a91b0d0cb30f2dad06829ec274"
]'

case "${NETWORK}" in
  ARC_TESTNET)
    CONTRACTS_JSON='[
      "0x885cb5df9c45f74aef596f3b160a788dae35e561",
      "0xe09369f4dbde7bbe7d4de9555bc2102a71445847",
      "0x651ddaf94a96a794db2cec70bce482f175e7d6ba"
    ]'
    ;;
  BASE_SEPOLIA)
    # Canonical Circle USDC on Base Sepolia (84532)
    CONTRACTS_JSON='[
      "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
    ]'
    ;;
  ETH_SEPOLIA)
    # Canonical Circle USDC on Ethereum Sepolia (11155111)
    CONTRACTS_JSON='[
      "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238"
    ]'
    ;;
  *)
    if [[ -z "${CONTRACTS_JSON:-}" ]]; then
      echo "[!] Unsupported NETWORK=${NETWORK} without explicit CONTRACTS_JSON." >&2
      exit 1
    fi
    ;;
esac

echo "[1/3] Registering \$eventTopics variable on Alchemy Notify API..."
TOPICS_BODY='{
  "items": [
    "0x86f4badbcad766ae02b1cc30981dd6f3a13d598c521288a1486802dd330b56c6",
    "0x85e097789c3ac56c0d1376d977138b099d5ccbdf055680a82bb03e6fb52bcbe8",
    "0x894ce7cc354d2a39de53f8dab6b0ad8c5ac65641e68aa2154fdb88bcc387e3dd",
    "0x457e4fe0c9f161a0c6f3bfb8d7809a4ac19f6291bd81b03b86b0d00f9af3717b",
    "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
    "0xc3d58168c5ae7397731d063d5bbf3d657854427343f4c083240f7aacaa2d0f62",
    "0x4a39dc06d4c0dbc64b70af90fd698a233a518aa5d07e595d983b8c0526c8f7fb",
    "0x8c5be1e5ebec7d5bd14f71427d1e84f3dd0314c0f7b2291e5b200ac8c7c3b925"
  ]
}'

HTTP_VAR="$(curl -sS -o /dev/null -w "%{http_code}" -X POST \
  "https://dashboard.alchemy.com/api/graphql/variables/eventTopics" \
  -H "Content-Type: application/json" \
  -H "X-Alchemy-Token: ${ALCHEMY_AUTH_TOKEN}" \
  -d "${TOPICS_BODY}")"

if [[ "${HTTP_VAR}" != "200" && "${HTTP_VAR}" != "201" ]]; then
  echo "[!] Failed creating \$eventTopics variable (HTTP ${HTTP_VAR}). Verify ALCHEMY_AUTH_TOKEN." >&2
  exit 1
fi
echo "    [+] \$eventTopics variable ready (HTTP ${HTTP_VAR})."

echo "[2/3] Creating Custom (GRAPHQL) webhook on ${NETWORK}..."
ADDR_LIST="$(jq -c '.' <<<"${CONTRACTS_JSON}")"
GQL_QUERY="query (\$eventTopics: [Bytes32!]!) {
  block {
    hash
    number
    timestamp
    logs(filter: { addresses: ${ADDR_LIST}, topics: [\$eventTopics] }) {
      index
      account { address }
      topics
      data
      transaction {
        hash
        from { address }
        to { address }
        value
        status
      }
    }
  }
}"

GQL_REQ="$(jq -n \
  --arg net "${NETWORK}" \
  --arg url "${PUBLIC_BASE_URL}/webhooks/graphql" \
  --arg name "qf-${NETWORK,,}-graphql" \
  --arg q "${GQL_QUERY}" \
  '{
    network: $net,
    webhook_type: "GRAPHQL",
    webhook_url: $url,
    name: $name,
    graphql_query: { query: $q, skip_empty_messages: true }
  }')"

GQL_RESP="$(curl -sS -X POST "https://dashboard.alchemy.com/api/create-webhook" \
  -H "Content-Type: application/json" \
  -H "X-Alchemy-Token: ${ALCHEMY_AUTH_TOKEN}" \
  -d "${GQL_REQ}")"

GQL_ID="$(jq -r '.data.id // empty' <<<"${GQL_RESP}")"
GQL_SIGNING_KEY="$(jq -r '.data.signing_key // empty' <<<"${GQL_RESP}")"
if [[ -z "${GQL_ID}" || -z "${GQL_SIGNING_KEY}" ]]; then
  echo "[!] GRAPHQL webhook creation failed: $(jq -c 'del(.data.signing_key)' <<<"${GQL_RESP}" 2>/dev/null || echo "HTTP error")" >&2
  exit 1
fi
echo "    [+] Created GRAPHQL webhook id=${GQL_ID}"

echo "[3/3] Creating Address Activity webhook on ${NETWORK}..."
ADDR_REQ="$(jq -n \
  --arg net "${NETWORK}" \
  --arg url "${PUBLIC_BASE_URL}/webhooks/address-activity" \
  --arg name "qf-${NETWORK,,}-wallets" \
  --argjson addrs "${WALLETS_JSON}" \
  '{
    network: $net,
    webhook_type: "ADDRESS_ACTIVITY",
    webhook_url: $url,
    name: $name,
    addresses: $addrs
  }')"

ADDR_RESP="$(curl -sS -X POST "https://dashboard.alchemy.com/api/create-webhook" \
  -H "Content-Type: application/json" \
  -H "X-Alchemy-Token: ${ALCHEMY_AUTH_TOKEN}" \
  -d "${ADDR_REQ}")"

ADDR_ID="$(jq -r '.data.id // empty' <<<"${ADDR_RESP}")"
ADDR_SIGNING_KEY="$(jq -r '.data.signing_key // empty' <<<"${ADDR_RESP}")"
if [[ -z "${ADDR_ID}" || -z "${ADDR_SIGNING_KEY}" ]]; then
  echo "[!] ADDRESS_ACTIVITY webhook creation failed: $(jq -c 'del(.data.signing_key)' <<<"${ADDR_RESP}" 2>/dev/null || echo "HTTP error")" >&2
  exit 1
fi
echo "    [+] Created ADDRESS_ACTIVITY webhook id=${ADDR_ID}"

umask 077
cat > "${ENV_OUT}" <<EOF
PORT=3000
ALCHEMY_DB_PATH=${SCRIPT_DIR}/data/alchemy_webhooks.db
ALCHEMY_SIGNING_KEY_ADDRESS_ACTIVITY=${ADDR_SIGNING_KEY}
ALCHEMY_SIGNING_KEY_GRAPHQL=${GQL_SIGNING_KEY}
EOF
chmod 600 "${ENV_OUT}"

echo "[+] Wrote signing keys to ${ENV_OUT} (mode 0600, zero secrets printed)."
echo "[+] Ready to start: systemctl --user enable --now alchemy-webhook-receiver.service"
