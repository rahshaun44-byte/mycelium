#!/usr/bin/env bash
# Kafka hardening Phase 1: PKI and SCRAM secrets for the g6pro broker.
#
# Creates, under $OUT (default ~/.config/quantumflex/kafka-ca, mode 0700):
#   ca.key            EC P-256 CA private key            — stays on the Yoga, never copied
#   ca.pem            CA certificate (clients trust this; it is NOT the engine mTLS CA)
#   broker.key/.pem   broker key + cert, SAN = g6pro tailnet IP/name + localhost
#   broker.p12        PKCS#12 keystore (key + cert + CA) for the apache/kafka image
#   broker_keystore_creds   keystore password file (the image reads it)
#   broker_key_creds        key password file (same password; PKCS#12 has one)
#   kafka_server_jaas.conf  KafkaServer SCRAM login module (no secrets in it)
#   kafka-producer.env / kafka-consumer.env  client EnvironmentFile= for the Yoga units (secret);
#     set the broker side with scripts/kafka/set_scram_user.sh <env file>
#
# Refuses to overwrite an existing CA. Prints no secret values.
set -euo pipefail
umask 077

OUT="${1:-$HOME/.config/quantumflex/kafka-ca}"
BROKER_IP="100.110.134.92"
BROKER_DNS="g6pro-1.tailad5805.ts.net"
DAYS_CA=730
DAYS_LEAF=365

if [[ -e "$OUT/ca.key" ]]; then
  echo "refusing: $OUT/ca.key already exists" >&2
  exit 1
fi
mkdir -p "$OUT"
chmod 700 "$OUT"
cd "$OUT"

rand() { openssl rand -base64 33 | tr '+/' '-_' | tr -d '=\n'; }

# --- CA ---------------------------------------------------------------------
openssl ecparam -name prime256v1 -genkey -noout -out ca.key
openssl req -x509 -new -key ca.key -sha256 -days "$DAYS_CA" -out ca.pem \
  -subj "/O=QuantumFlex/CN=QuantumFlex Kafka CA (g6pro)" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
  -addext "keyUsage=critical,keyCertSign,cRLSign"

# --- broker leaf --------------------------------------------------------------
openssl ecparam -name prime256v1 -genkey -noout -out broker.ec.key
openssl pkcs8 -topk8 -nocrypt -in broker.ec.key -out broker.key
rm -f broker.ec.key
openssl req -new -key broker.key -out broker.csr -subj "/O=QuantumFlex/CN=${BROKER_DNS}"
cat > broker.ext <<EOF
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyAgreement
extendedKeyUsage=serverAuth
subjectAltName=IP:${BROKER_IP},DNS:${BROKER_DNS},DNS:localhost,IP:127.0.0.1
EOF
openssl x509 -req -in broker.csr -CA ca.pem -CAkey ca.key -CAcreateserial \
  -days "$DAYS_LEAF" -sha256 -extfile broker.ext -out broker.pem
rm -f broker.csr broker.ext ca.srl
openssl verify -CAfile ca.pem broker.pem >/dev/null

# --- PKCS#12 keystore for the image (it insists on password files) -----------
KS_PASS="$(rand)"
printf '%s' "$KS_PASS" > broker_keystore_creds
printf '%s' "$KS_PASS" > broker_key_creds
openssl pkcs12 -export -name broker -inkey broker.key -in broker.pem -certfile ca.pem \
  -passout file:broker_keystore_creds -out broker.p12
unset KS_PASS

# --- JAAS: server side of SCRAM needs no credentials -------------------------
cat > kafka_server_jaas.conf <<'EOF'
KafkaServer {
  org.apache.kafka.common.security.scram.ScramLoginModule required;
};
EOF

# --- SCRAM principals ---------------------------------------------------------
for who in producer consumer; do
  P="$(rand)"
  {
    echo "QF_KAFKA_SASL_USERNAME=qf-telemetry-${who}"
    echo "QF_KAFKA_SASL_PASSWORD=${P}"
    echo "QF_KAFKA_SSL_CAFILE=${OUT}/ca.pem"
  } > "kafka-${who}.env"
  unset P
done

chmod 600 ./*
echo "PKI written to $OUT"
openssl x509 -in ca.pem -noout -subject -enddate -fingerprint -sha256
openssl x509 -in broker.pem -noout -subject -enddate -ext subjectAltName
