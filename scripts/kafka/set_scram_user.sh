#!/usr/bin/env bash
# Set (or rotate) a SCRAM-SHA-512 user on the g6pro broker from a Yoga-side env file.
#
#   scripts/kafka/set_scram_user.sh ~/.config/quantumflex/kafka-ca/kafka-producer.env
#
# The password travels Yoga file -> ssh stdin -> container shell variable; it is never an
# argument on the Yoga, never echoed, and any tool output is redacted before display.
# (kafka-configs --add-config-file rejects the SCRAM key and echoes the whole line,
# password included — do not use it.)
set -euo pipefail
ENV_FILE="${1:?usage: $0 <kafka-*.env>}"
[[ "$(stat -c %a "$ENV_FILE")" == "600" ]] || { echo "refusing: $ENV_FILE must be mode 0600" >&2; exit 1; }

USER_NAME="$(grep -E '^QF_KAFKA_SASL_USERNAME=' "$ENV_FILE" | cut -d= -f2-)"
[[ "$USER_NAME" =~ ^qf-telemetry-(producer|consumer)$ ]] || { echo "refusing: unexpected user '$USER_NAME'" >&2; exit 1; }

grep -E '^QF_KAFKA_SASL_PASSWORD=' "$ENV_FILE" | cut -d= -f2- | tr -d '\n' |
  ssh -o BatchMode=yes g6pro "podman exec -i qfx-kafka sh -c 'IFS= read -r P || [ -n \"\$P\" ]; [ \${#P} -ge 32 ] || { echo \"password too short\" >&2; exit 1; }; /opt/kafka/bin/kafka-configs.sh --bootstrap-server localhost:9095 --alter --entity-type users --entity-name $USER_NAME --add-config \"SCRAM-SHA-512=[iterations=8192,password=\$P]\"'" 2>&1 |
  sed -E 's/password=[^],]*/password=<redacted>/g'
