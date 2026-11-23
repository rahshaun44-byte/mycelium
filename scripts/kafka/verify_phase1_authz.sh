#!/usr/bin/env bash
# Kafka Phase 1 acceptance: prove the SASL_SSL listener on g6pro admits exactly what the ACLs say.
# Runs the broker's own CLI inside the qfx-kafka container against localhost:9094 (the cert SAN
# covers localhost), so it works before the tailnet policy admits 9094 from the Yoga.
#
#   scripts/kafka/verify_phase1_authz.sh
#
# Passwords go Yoga 0600 file -> ssh stdin -> a temp client config inside the container that is
# deleted after each check. All output is redacted. Writes ONE deliberately non-JSON probe
# message to qf-telemetry (the live consumer drops it as malformed; nothing reaches AMARA).
set -uo pipefail
CA_DIR="${QF_KAFKA_CA_DIR:-$HOME/.config/quantumflex/kafka-ca}"
PROD_ENV="$CA_DIR/kafka-producer.env"
CONS_ENV="$CA_DIR/kafka-consumer.env"
redact() { sed -E 's/password="?[^" ;,]*"?/password=<redacted>/g'; }
pw() { grep -E '^QF_KAFKA_SASL_PASSWORD=' "$1" | cut -d= -f2- | tr -d '\n'; }

ssh -o BatchMode=yes g6pro "podman exec -i qfx-kafka sh -c 'cat > /tmp/qf-ca.pem'" < "$CA_DIR/ca.pem"

# as <user> <password-source: env file | WRONG> <shell command using $CFG>
as() {
  local user="$1" src="$2" cmd="$3" secret
  if [[ "$src" == WRONG ]]; then secret="not-the-password-$(date +%s)"; else secret="$(pw "$src")"; fi
  printf '%s' "$secret" | ssh -o BatchMode=yes g6pro "podman exec -i qfx-kafka sh -c '
    IFS= read -r P || [ -n \"\$P\" ]
    CFG=\$(mktemp /tmp/qf-client.XXXXXX)
    printf \"%s\n\" \"security.protocol=SASL_SSL\" \"sasl.mechanism=SCRAM-SHA-512\" \
      \"ssl.truststore.type=PEM\" \"ssl.truststore.location=/tmp/qf-ca.pem\" \
      \"sasl.jaas.config=org.apache.kafka.common.security.scram.ScramLoginModule required username=\\\"$user\\\" password=\\\"\$P\\\";\" > \$CFG
    unset P
    B=/opt/kafka/bin
    $cmd
    rc=\$?; rm -f \$CFG; exit \$rc'" 2>&1 | redact
}

pass=0; fail=0
check() { # check <name> <expect-regex> <output>
  if grep -qE "$2" <<<"$3"; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; echo "$3" | tail -5 | sed 's/^/      /'; fail=$((fail+1)); fi
}

PROBE="qf-phase1-authz-probe $(date -u +%FT%TZ) not-json"
END_BEFORE=$(ssh -o BatchMode=yes g6pro "podman exec qfx-kafka /opt/kafka/bin/kafka-get-offsets.sh --bootstrap-server localhost:9095 --topic qf-telemetry --time -1" | awk -F: '{print $3}')

out=$(as qf-telemetry-producer "$PROD_ENV" "echo \"$PROBE\" | timeout 40 \$B/kafka-console-producer.sh --bootstrap-server localhost:9094 --topic qf-telemetry --producer.config \$CFG && echo PRODUCED")
check "producer can write qf-telemetry" '^PRODUCED$' "$out"

out=$(as qf-telemetry-consumer "$CONS_ENV" "timeout 40 \$B/kafka-console-consumer.sh --bootstrap-server localhost:9094 --topic qf-telemetry --partition 0 --offset $END_BEFORE --max-messages 1 --timeout-ms 20000 --consumer.config \$CFG")
check "consumer can read qf-telemetry (the probe)" "qf-phase1-authz-probe" "$out"

out=$(as qf-telemetry-producer "$PROD_ENV" "timeout 40 \$B/kafka-console-consumer.sh --bootstrap-server localhost:9094 --topic qf-telemetry --partition 0 --offset $END_BEFORE --max-messages 1 --timeout-ms 15000 --consumer.config \$CFG")
check "producer cannot read" "TopicAuthorizationException|Not authorized" "$out"

out=$(as qf-telemetry-consumer "$CONS_ENV" "echo x | timeout 40 \$B/kafka-console-producer.sh --bootstrap-server localhost:9094 --topic qf-telemetry --producer.config \$CFG")
# Idempotent console producer: denied at cluster level (no Write on any topic) or topic level.
check "consumer cannot write" "ClusterAuthorizationException|TopicAuthorizationException|Not authorized" "$out"

out=$(as qf-telemetry-consumer "$CONS_ENV" "timeout 40 \$B/kafka-console-consumer.sh --bootstrap-server localhost:9094 --topic qf-telemetry --group qf-unauthorized-probe --max-messages 1 --timeout-ms 15000 --consumer.config \$CFG")
check "consumer cannot use another group" "GroupAuthorizationException|Not authorized to access group" "$out"

out=$(as qf-telemetry-producer WRONG "timeout 40 \$B/kafka-topics.sh --bootstrap-server localhost:9094 --list --command-config \$CFG")
check "wrong password is refused" "SaslAuthenticationException|Authentication failed" "$out"

out=$(as qf-telemetry-producer "$PROD_ENV" "timeout 40 \$B/kafka-topics.sh --bootstrap-server localhost:9094 --create --topic qf-should-not-exist --command-config \$CFG")
check "producer cannot create topics" "ClusterAuthorizationException|TopicAuthorizationException|Not authorized|Authorization failed" "$out"

# TLS from the g6pro host to the published port: 1.3 verifies against our CA, 1.2 is refused.
scp -q -o BatchMode=yes "$CA_DIR/ca.pem" g6pro:/tmp/qf-ca.pem
out=$(ssh -o BatchMode=yes g6pro "echo | timeout 10 openssl s_client -connect 100.110.134.92:9094 -tls1_3 -CAfile /tmp/qf-ca.pem -verify_return_error -verify_ip 100.110.134.92 2>&1 | grep -E 'Verify return code|Protocol'")
check "TLS 1.3 verifies against the Kafka CA (IP SAN)" "Verify return code: 0" "$out"
out=$(ssh -o BatchMode=yes g6pro "echo | timeout 10 openssl s_client -connect 100.110.134.92:9094 -tls1_2 2>&1 | grep -E 'alert|Cipher is|no protocols|handshake failure' | head -2")
check "TLS 1.2 is refused" "alert|handshake failure|no protocols|Cipher is \(NONE\)" "$out"

ssh -o BatchMode=yes g6pro "rm -f /tmp/qf-ca.pem; podman exec qfx-kafka sh -c 'rm -f /tmp/qf-ca.pem /tmp/qf-client.*'"
echo "---"; echo "passed $pass, failed $fail"
[[ $fail -eq 0 ]]
