import json
import logging
import os
import sys
import urllib.request
from pathlib import Path

base_dir = Path(__file__).resolve().parent.parent
sys.path.append(str(base_dir))
from src.privacy_filter import PrivacyFilter

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger("qf-ingestion-node")

# Load environment variables from .env if present
for env_path in [Path(".env"), base_dir / ".env"]:
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip())
        break

KAFKA_BROKER = os.environ.get("KAFKA_BROKER", "127.0.0.1:9092")
KAFKA_TOPIC = os.environ.get("KAFKA_TOPIC", "qf-telemetry")
KAFKA_GROUP = "qf-amara-athena-group"
ATHENA_INGEST_URL = "http://127.0.0.1:8001/ingest"


def get_amara_connection():
    """
    Acquires an append-only (qf_writer) PostgreSQL connection via role-credential isolation.
    Fails closed if credentials cannot be resolved or connection cannot be established.
    Never falls back to administrative or shared credentials.
    """
    from src.db_credentials import DatabaseRole, open_role_connection
    return open_role_connection(
        role=DatabaseRole.WRITER,
        dbname=os.environ.get("AMARA_DB_NAME", os.environ.get("DB_NAME", "telemetry")),
    )



def athena_ingest_headers():
    """Athena /ingest is fail-closed unless x-api-key matches the configured secret."""
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("ATHENA_API_KEY") or os.environ.get("DASHBOARD_API_KEY")
    if api_key:
        headers["x-api-key"] = api_key
    return headers


def push_to_athena(payload):
    try:
        req = urllib.request.Request(
            ATHENA_INGEST_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers=athena_ingest_headers()
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.error(f"Athena neural ingest failed: {e}")
        return None


# Athena is a derived search index fed best-effort. When the local model is busy (an eval run,
# a long ARIA chat) ingest times out; without this outbox those entries were silently lost
# (2026-11-24: ~80 narratives during a benchmark). Failed payloads are queued (0600, capped) and
# replayed oldest-first after the next success. A retry after a response timeout can duplicate one
# chunk; Athena has no dedupe, and a duplicate is cheaper than a hole.
ATHENA_OUTBOX = Path(os.environ.get(
    "QF_ATHENA_OUTBOX", str(Path.home() / ".local/state/quantum-flex-mycelium/athena_ingest_outbox.jsonl")))
ATHENA_OUTBOX_MAX = 20000
ATHENA_DRAIN_BATCH = 20


def _outbox_write(lines):
    ATHENA_OUTBOX.parent.mkdir(parents=True, exist_ok=True)
    tmp = ATHENA_OUTBOX.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.writelines(l + "\n" for l in lines)
    os.replace(tmp, ATHENA_OUTBOX)


def _outbox_read():
    try:
        return [l for l in ATHENA_OUTBOX.read_text().splitlines() if l.strip()]
    except FileNotFoundError:
        return []


def deliver_to_athena(payload):
    """Send one payload; queue it on failure; on success replay a batch of queued ones."""
    if push_to_athena(payload) is None:
        queued = _outbox_read() + [json.dumps(payload)]
        if len(queued) > ATHENA_OUTBOX_MAX:
            logger.error(f"Athena outbox over {ATHENA_OUTBOX_MAX}; dropping {len(queued) - ATHENA_OUTBOX_MAX} oldest")
            queued = queued[-ATHENA_OUTBOX_MAX:]
        _outbox_write(queued)
        return False
    queued = _outbox_read()
    if queued:
        sent = 0
        for line in queued[:ATHENA_DRAIN_BATCH]:
            if push_to_athena(json.loads(line)) is None:
                break
            sent += 1
        if sent:
            _outbox_write(queued[sent:])
            logger.info(f"Athena outbox: replayed {sent}, {len(queued) - sent} still queued")
    return True


# ---- Phase 2: signed pulses ---------------------------------------------------------------
# Pinned telemetry public keys (key_id -> key) and whether unsigned pulses are still accepted.
# Set by configure_signature_policy() from the unit environment:
#   QF_TELEMETRY_PUBKEYS="qfx-yoga-telemetry-v1=/path/to/pub.pem[,kid=path...]"
#   QF_TELEMETRY_REQUIRE_SIGNED=1   (after rollout; unsigned pulses are then dropped)
_PINNED_TELEMETRY_KEYS = {}
_REQUIRE_SIGNED = False
SIGNATURE_DROPS = {"bad_signature": 0, "unsigned": 0}


def configure_signature_policy(env=None):
    """Load pinned telemetry keys. Refuses (RuntimeError) to require signatures with no pins."""
    from src.telemetry_signing import load_public_key
    global _PINNED_TELEMETRY_KEYS, _REQUIRE_SIGNED
    env = os.environ if env is None else env
    pins = {}
    for item in filter(None, (x.strip() for x in env.get("QF_TELEMETRY_PUBKEYS", "").split(","))):
        kid, _, path = item.partition("=")
        if not kid or not path:
            raise RuntimeError(f"malformed QF_TELEMETRY_PUBKEYS entry: {item!r}")
        pins[kid.strip()] = load_public_key(path.strip())
    require = env.get("QF_TELEMETRY_REQUIRE_SIGNED", "").strip() in {"1", "true", "yes"}
    if require and not pins:
        raise RuntimeError("QF_TELEMETRY_REQUIRE_SIGNED is set but no telemetry keys are pinned")
    _PINNED_TELEMETRY_KEYS, _REQUIRE_SIGNED = pins, require
    return pins, require


def _admit(data):
    """Return (pulse, verified envelope or None), or (None, None) to drop it. Signed envelopes must verify against a
    pinned key, always; unsigned pulses are accepted only while signatures are not required."""
    from src.telemetry_signing import TelemetrySignatureError, verify_envelope
    if isinstance(data, dict) and "signed" in data and "sig" in data:
        try:
            v = verify_envelope(data, _PINNED_TELEMETRY_KEYS)
        except TelemetrySignatureError as e:
            SIGNATURE_DROPS["bad_signature"] += 1
            logger.warning(f"[SECURITY] Dropping telemetry with invalid signature "
                           f"(key_id={data.get('key_id')!r}): {e} "
                           f"[total bad={SIGNATURE_DROPS['bad_signature']}]")
            return None, None
        return v.pulse, data
    if _REQUIRE_SIGNED:
        SIGNATURE_DROPS["unsigned"] += 1
        logger.warning(f"[SECURITY] Dropping unsigned telemetry (signatures required) "
                       f"[total unsigned={SIGNATURE_DROPS['unsigned']}]")
        return None, None
    return data, None


# ---- Phase 2 part 3: ledger bridge -----------------------------------------------------------
# Verified, newly stored pulses are handed to the C++ evidence engine (src/ledger_bridge.py).
# Off unless QF_LEDGER_BRIDGE=1; never blocks telemetry.
_LEDGER_BRIDGE = None


def _record_anchor(event_id, state_root):
    with get_amara_connection() as conn:
        with conn.cursor() as cur:
            # Bare ON CONFLICT: qf_writer is INSERT-only (see scripts/sql/007 and 008).
            cur.execute(
                "INSERT INTO ledger_anchors (event_id, state_root) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (event_id, state_root),
            )
        conn.commit()


def configure_ledger_bridge(env=None):
    global _LEDGER_BRIDGE
    env = os.environ if env is None else env
    if env.get("QF_LEDGER_BRIDGE", "").strip() not in {"1", "true", "yes"}:
        _LEDGER_BRIDGE = None
        return None
    from src.engine_ipc import make_engine_sender
    from src.ledger_bridge import LedgerBridge
    outbox = env.get("QF_LEDGER_OUTBOX",
                     os.path.expanduser("~/.local/share/quantum-flex-mycelium/ledger_outbox.jsonl"))
    _LEDGER_BRIDGE = LedgerBridge(make_engine_sender(env), outbox, record_anchor=_record_anchor)
    return _LEDGER_BRIDGE


def _bridge(envelope):
    if _LEDGER_BRIDGE is None or envelope is None:
        return
    try:
        result = _LEDGER_BRIDGE.submit(envelope)
        logger.info(f"[LEDGER] {envelope.get('event_id')} -> {result}")
    except Exception as e:  # noqa: BLE001 - the ledger must never block telemetry
        logger.error(f"[LEDGER] bridge error for {envelope.get('event_id')}: {type(e).__name__}: {e}")


# ---- 010: signed envelopes stored with their row ----------------------------------------------
# Off until scripts/sql/010_telemetry_envelopes.sql is applied (a missing table would fail every
# insert and stall the topic). Enabled by drop-in: Environment=QF_STORE_ENVELOPES=1
STORE_ENVELOPES = os.environ.get("QF_STORE_ENVELOPES") == "1"
ENVELOPE_CONFLICT_MARK = "[QF-ENVELOPE-CONFLICT]"


def envelope_digest(envelope):
    import hashlib
    from src.telemetry_signing import canonical_json
    body = {k: envelope.get(k) for k in ("v", "key_id", "event_id", "signed", "sig")}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def _describe_kem(vitals, data):
    """KEM label for the AMARA note and Athena narrative.

    The forwarder sends configured_kem / runtime_kem / runtime_kem_verified (checked
    against a live pulse 2026-11-24); the old 'active_kem' key no longer exists, which
    made every record say 'KEM NULL'. A runtime KEM is only reported as such when the
    producer verified it; otherwise the configured value is labelled as unverified."""
    def get(key):
        return vitals.get(key, data.get(key) if isinstance(data, dict) else None)
    runtime, configured = get("runtime_kem"), get("configured_kem")
    if runtime and get("runtime_kem_verified") is True:
        return runtime
    if configured or runtime:
        return f"{configured or runtime} (configured, runtime unverified)"
    return get("active_kem") or "NULL"  # legacy producers


def process_pulse(msg_value):
    """Persist one telemetry pulse.

    Returns True when the Kafka offset is safe to commit:
    - AMARA insert succeeded (Athena is best-effort and must not duplicate rows)
    - or the payload is dropped due to opt-out privacy filter
    - or the payload is a poison pill that will never succeed
    Returns False on transient AMARA/DB failure so the message is retried.
    """
    try:
        data = json.loads(msg_value)
    except (TypeError, json.JSONDecodeError) as e:
        logger.error(f"Pulse processing failure: dropping malformed payload: {e}")
        return True

    data, envelope = _admit(data)
    if data is None:
        return True   # never verifies: commit the offset, store nothing, embed nothing

    try:
        vitals = data.get("data") if isinstance(data.get("data"), dict) else data

        # Edge privacy & opt-out filter: check node-level SSID
        top_level_ssid = vitals.get("ssid") or (data.get("ssid") if isinstance(data, dict) else None)
        if top_level_ssid and PrivacyFilter.should_exclude_ssid(top_level_ssid):
            logger.warning(f"Dropping telemetry pulse from {data.get('hostname', 'unknown') if isinstance(data, dict) else 'unknown'}: opt-out SSID detected ({top_level_ssid})")
            return True

        if "frames" in vitals and isinstance(vitals["frames"], list):
            sanitized = [
                f for f in vitals["frames"]
                if isinstance(f, dict) and PrivacyFilter.sanitize_telemetry_frame(f) is not None
            ]
            if vitals["frames"] and not sanitized:
                logger.warning(f"Dropping telemetry pulse from {data.get('hostname', 'unknown') if isinstance(data, dict) else 'unknown'}: all telemetry frames opted out")
                return True
            vitals["frames"] = sanitized
        elif PrivacyFilter.contains_optout(data):
            logger.warning(f"Dropping telemetry pulse from {data.get('hostname', 'unknown') if isinstance(data, dict) else 'unknown'}: opt-out privacy tag detected")
            return True

        node_id = vitals.get("hostname") or data.get("hostname") or data.get("source", "unknown-node")
        cpu_load = vitals.get("cpu_load_1m", vitals.get("load_1m", data.get("cpu_load_1m", 0.0)))
        ram_used = vitals.get("ram_used_pct", data.get("ram_used_pct", 0.0))
        timestamp = vitals.get("timestamp", data.get("timestamp"))
        status = vitals.get("status", data.get("status", "PULSE_OK"))
        temp_c = vitals.get("temp_c", data.get("temp_c", "N/A"))
        active_kem = _describe_kem(vitals, data)
        verdict = vitals.get("verdict", data.get("verdict", "ADMIT"))

        note = f"PQC KEM: {active_kem} | Temp: {temp_c}°C | Gate: {verdict}"
        raw_event_id = data.get("event_id") if isinstance(data, dict) else None
        event_id = str(raw_event_id) if raw_event_id else None

        # 1. AMARA PostgreSQL Structured Insert. event_id is unique
        # (scripts/sql/007), so a replayed offset inserts nothing. The conflict
        # target is deliberately omitted: ON CONFLICT (event_id) needs SELECT on
        # event_id, and qf_writer is INSERT-only.
        with get_amara_connection() as conn:
            with conn.cursor() as cur:
                if STORE_ENVELOPES and envelope is not None:
                    # Same transaction as the row: a stored pulse always has its envelope.
                    cur.execute("""
                        INSERT INTO telemetry_envelopes (event_id, key_id, signed, sig, envelope_sha256)
                        VALUES (%s, %s, %s, %s, %s)
                        ON CONFLICT DO NOTHING
                    """, (str(envelope.get("event_id")), envelope.get("key_id"), envelope.get("signed"),
                          envelope.get("sig"), envelope_digest(envelope)))
                    if any(ENVELOPE_CONFLICT_MARK in n for n in (getattr(conn, "notices", None) or [])):
                        conn.commit()  # keeps the conflict record the trigger wrote
                        logger.warning(f"[SECURITY] Pulse {event_id}: same event_id, different signed content; "
                                       f"recorded in telemetry_envelope_conflicts, not stored")
                        return True
                cur.execute("""
                    INSERT INTO telemetry_log (node_id, cpu_load_1m, ram_used_pct, timestamp, status, note, event_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                """, (node_id, cpu_load, ram_used, timestamp, status, note, event_id))
                inserted = cur.rowcount != 0
            conn.commit()

        if not inserted:
            logger.info(f"[REPLAY] Pulse {event_id} from {node_id} already anchored; skipping.")
            return True

        # 2. Athena ChromaDB Neural Embedding (best-effort; do not block AMARA commit)
        narrative = f"Host {node_id} telemetry pulse: RAM {ram_used}%, Temp {temp_c}°C, KEM {active_kem}, Gate: {verdict}"
        athena_payload = {
            "text": narrative,
            "source": "qf-telemetry-stream",
            "metadata": {"hostname": node_id, "verdict": verdict, "status": status}
        }
        # Ledger first: the evidence anchor must not wait on the best-effort search index
        # (measured 2026-11-24: a slow Athena delayed every anchor by its full 10 s timeout).
        _bridge(envelope)
        athena_ok = deliver_to_athena(athena_payload)
        if athena_ok:
            logger.info(f"[INGESTED] Pulse from {node_id} anchored in AMARA and embedded in Athena.")
        else:
            logger.warning(f"[INGESTED] Pulse from {node_id} anchored in AMARA; Athena embedding queued for retry.")
        return True

    except Exception as e:
        logger.error(f"Pulse processing failure: {e}")
        return False


try:  # a stubbed kafka module (tests) may lack kafka.errors
    from kafka.errors import CommitFailedError as _CommitFailedError
except ImportError:  # pragma: no cover
    class _CommitFailedError(Exception):
        pass

# Heartbeats on a Wi-Fi/Tailscale link to g6pro: the 10 s client default expired three
# times on 2026-11-23/24 and the broker evicted the member. 30 s rides out short blips;
# heartbeats stay at <= 1/3 of the session as Kafka requires.
SESSION_TIMEOUT_MS = 30000
RETRY_BACKOFF_START_S = 1.0
RETRY_BACKOFF_MAX_S = 30.0


def _retry_sleep(seconds):
    import time
    time.sleep(seconds)
HEARTBEAT_INTERVAL_MS = 10000


def consume_messages(consumer):
    """Process each pulse, then commit its offset.

    A commit can fail with CommitFailedError when the group rebalanced (for example
    after a missed heartbeat). The pulse is already stored, and a redelivered pulse is
    skipped by the event_id conflict guard, so log it and keep consuming: the client
    rejoins the group on its next poll. Crashing here only bounced the service.
    """
    backoff = RETRY_BACKOFF_START_S
    for message in consumer:
        if not process_pulse(message.value):
            # Transient failure (AMARA/DB down). Do NOT move on: a later successful
            # commit() would commit past this offset and the pulse would be lost.
            # Rewind to it and retry with capped exponential backoff.
            from kafka import TopicPartition
            logger.warning(
                f"[KAFKA] pulse at {message.topic}[{message.partition}]@{message.offset} not stored; "
                f"retrying in {backoff:.0f}s"
            )
            consumer.seek(TopicPartition(message.topic, message.partition), message.offset)
            _retry_sleep(backoff)
            backoff = min(backoff * 2, RETRY_BACKOFF_MAX_S)
            continue
        backoff = RETRY_BACKOFF_START_S
        try:
            consumer.commit()
        except _CommitFailedError as exc:
            logger.warning(
                f"[KAFKA] offset commit failed after a group rebalance ({type(exc).__name__}); "
                "rejoining, the pulse will be redelivered and skipped as a replay"
            )


def connect_with_retry(factory, attempts=6, delay=2.0, retry_on=(), sleep=None):
    """Call factory() until it succeeds, retrying only errors in retry_on, with doubling backoff.

    A broker that is briefly unreachable (for example right after a restart) should not kill the
    consumer. One that stays down re-raises after `attempts`, so systemd's restart policy takes over.
    """
    import time
    sleep = sleep or time.sleep
    wait = delay
    for attempt in range(1, attempts + 1):
        try:
            return factory()
        except retry_on as exc:
            if attempt == attempts:
                raise
            logger.warning(f"Kafka connect attempt {attempt}/{attempts} failed ({type(exc).__name__}); retrying in {wait:.0f}s")
            sleep(wait)
            wait *= 2


def main():
    from kafka import KafkaConsumer
    from src.kafka_security import kafka_security_kwargs

    pins, require = configure_signature_policy()
    bridge = configure_ledger_bridge()
    logger.info(f"Ledger bridge: {'ON' if bridge else 'OFF'}")
    logger.info(f"Telemetry signature policy: pinned={sorted(pins)} require_signed={require}")
    logger.info(f"Initializing Gatekeeper Ingestion Membrane on {KAFKA_BROKER}")
    try:
        from kafka.errors import NoBrokersAvailable
        retry_on = (NoBrokersAvailable,)
    except ImportError:  # a stubbed kafka module (tests) has no errors submodule
        retry_on = ()

    consumer = connect_with_retry(lambda: KafkaConsumer(
        KAFKA_TOPIC,
        bootstrap_servers=[KAFKA_BROKER],
        group_id=KAFKA_GROUP,
        # A lost group offset replays retained pulses; event_id makes that a no-op.
        auto_offset_reset='earliest',
        enable_auto_commit=False,
        session_timeout_ms=SESSION_TIMEOUT_MS,
        heartbeat_interval_ms=HEARTBEAT_INTERVAL_MS,
        value_deserializer=lambda x: x.decode('utf-8'),
        # SASL_SSL + SCRAM when the unit provides credentials; refuses partial config.
        **kafka_security_kwargs(),
    ), retry_on=retry_on)

    consume_messages(consumer)

if __name__ == "__main__":
    main()
