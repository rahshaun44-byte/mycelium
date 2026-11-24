#!/usr/bin/env python3
"""
Quantum Flex Kafka Telemetry Forwarder
======================================
Streams live operational metrics, PQC invariant states, and biological vitals
from the Yoga 7 master host to the local spooler or active Kafka broker.
When g6pro is in standby/maintenance, pulses safely spool locally to JSONL.

Target Broker: 127.0.0.1:9092 (Local Spooler / Broker Fallback)
Target Topic:  qf-telemetry
"""

import os
import sys
import time
import json
import uuid
import signal
import socket
import logging
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.kafka_security import kafka_security_kwargs  # noqa: E402  (Phase 1 SASL_SSL)
from src.telemetry_signing import load_private_key, sign_pulse  # noqa: E402  (Phase 2 signed pulses)

try:
    from kafka import KafkaProducer
    KAFKA_AVAILABLE = True
except ImportError:
    KAFKA_AVAILABLE = False

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [QF-KAFKA-FORWARDER] %(message)s"
)
logger = logging.getLogger("qf_kafka_forwarder")

# Signal handling for clean systemd shutdown
shutdown_requested = False

def handle_shutdown(signum, frame):
    global shutdown_requested
    try:
        sig_name = signal.Signals(signum).name
    except Exception:
        sig_name = str(signum)
    logger.info("Received %s signal. Requesting graceful shutdown...", sig_name)
    shutdown_requested = True

signal.signal(signal.SIGTERM, handle_shutdown)
signal.signal(signal.SIGINT, handle_shutdown)

# Configuration with validation
BROKER_HOST = os.getenv("QF_KAFKA_BROKER", "127.0.0.1:9092")
TOPIC_NAME = os.getenv("QF_KAFKA_TOPIC", "qf-telemetry")
SPOOL_DIR = Path(os.path.expanduser("~/.local/share/quantum-flex-mycelium"))
SPOOL_FILE = SPOOL_DIR / "telemetry_spool.jsonl"

try:
    raw_interval = os.getenv("QF_TELEMETRY_INTERVAL", "15")
    POLL_INTERVAL = int(raw_interval)
    if POLL_INTERVAL <= 0:
        raise ValueError("interval must be greater than 0")
except ValueError as e:
    logger.warning("Invalid QF_TELEMETRY_INTERVAL (%s). Defaulting to 15s.", e)
    POLL_INTERVAL = 15

COMPRESSION_ENV = os.getenv("QF_KAFKA_COMPRESSION", "none").strip().lower()
try:
    LINGER_MS = max(0, int(os.getenv("QF_KAFKA_LINGER_MS", "50")))
except ValueError:
    LINGER_MS = 50
try:
    BATCH_SIZE = max(1024, int(os.getenv("QF_KAFKA_BATCH_SIZE", "16384")))
except ValueError:
    BATCH_SIZE = 16384

# Unique session identifier across process lifecycles
PRODUCER_SESSION_ID = str(uuid.uuid4())


def _resolve_compression_type(requested: str) -> str | None:
    """Validate and resolve Kafka producer compression_type with codec availability check."""
    norm = (requested or "none").strip().lower()
    if norm in ("", "none", "null"):
        return None
    allowed = {"gzip", "snappy", "lz4", "zstd"}
    if norm not in allowed:
        logger.warning("Unsupported QF_KAFKA_COMPRESSION=%r; defaulting to uncompressed.", requested)
        return None
    codec_modules = {"lz4": "lz4.frame", "zstd": "zstandard", "snappy": "snappy"}
    mod_name = codec_modules.get(norm)
    if mod_name:
        try:
            __import__(mod_name)
        except ImportError:
            logger.warning(
                "Compression codec '%s' (%s) not installed; falling back to uncompressed.",
                norm,
                mod_name,
            )
            return None
    return norm


def _load_signer(env=None):
    """(key, key_id) when QF_TELEMETRY_SIGNING_KEY is set, else None (legacy unsigned).
    A configured key that cannot be loaded stops the forwarder: never silently unsigned."""
    env = os.environ if env is None else env
    path = env.get("QF_TELEMETRY_SIGNING_KEY", "").strip()
    if not path:
        return None
    key_id = env.get("QF_TELEMETRY_KEY_ID", "qfx-yoga-telemetry-v1").strip()
    try:
        return load_private_key(path), key_id
    except Exception as e:  # noqa: BLE001 - any failure here must stop the service
        logger.critical("Telemetry signing key configured but unusable (%s): %s", path, type(e).__name__)
        raise SystemExit(1)


def _seal(payload: dict, signer) -> dict:
    """Signed envelope when a signer is configured; the bare pulse otherwise."""
    if signer is None:
        return payload
    key, key_id = signer
    return sign_pulse(payload, key, key_id)


class ReconnectBackoff:
    """Time-based reconnect attempts after a broker failure: initial delay, doubling, capped.
    Replaces the old every-20th-pulse probe (~5 min to notice a broker that was back)."""

    def __init__(self, initial: float = 15.0, cap: float = 120.0):
        self.initial, self.cap = float(initial), float(cap)
        self.delay = self.initial
        self.next_at = 0.0

    def due(self, now: float) -> bool:
        return now >= self.next_at

    def failed(self, now: float) -> None:
        self.next_at = now + self.delay
        self.delay = min(self.delay * 2, self.cap)

    def succeeded(self) -> None:
        self.delay = self.initial
        self.next_at = 0.0


def _close_quietly(producer) -> None:
    try:
        producer.close(timeout=1)
    except Exception:  # noqa: BLE001 - a dead producer may fail to close; it is discarded anyway
        pass


# The broker (g6pro) is reached over Wi-Fi/Tailscale. 1.5 s expired while acks were
# still in flight and the client re-sent records that had already been written
# (~0.7% duplicates, 2026-11-24). kafka-python 2.2.3 has no idempotent producer, so
# give the ack room instead, and make each send wait longer than the request timeout
# so a late ack is never mistaken for a failure and spooled for a later re-send.
REQUEST_TIMEOUT_MS = 10000
SEND_WAIT_S = 12


def _build_producer() -> "KafkaProducer":
    """Construct a KafkaProducer with configured compression and batching."""
    compression_type = _resolve_compression_type(COMPRESSION_ENV)
    return KafkaProducer(
        bootstrap_servers=[BROKER_HOST],
        value_serializer=lambda v: json.dumps(v).encode("utf-8"),
        compression_type=compression_type,
        linger_ms=LINGER_MS,
        batch_size=BATCH_SIZE,
        request_timeout_ms=REQUEST_TIMEOUT_MS,
        # Durability: wait for the full ISR, retry transient failures in order
        # (one in-flight request) before falling back to the local spool.
        acks="all",
        retries=5,
        retry_backoff_ms=200,
        max_in_flight_requests_per_connection=1,
        # SASL_SSL + SCRAM when the unit provides credentials; refuses partial config.
        **kafka_security_kwargs(),
    )

def get_system_vitals():
    vitals = {
        "hostname": socket.gethostname(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "load_1m": os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0,
    }

    # Read memory info
    meminfo_path = Path("/proc/meminfo")
    if meminfo_path.exists():
        mem = {}
        for line in meminfo_path.read_text().splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                mem[parts[0].strip()] = parts[1].strip()
        total_kb = int(mem.get("MemTotal", "0 kB").split()[0])
        avail_kb = int(mem.get("MemAvailable", "0 kB").split()[0])
        vitals["ram_total_mb"] = round(total_kb / 1024, 2)
        vitals["ram_available_mb"] = round(avail_kb / 1024, 2)
        vitals["ram_used_pct"] = round((1.0 - (avail_kb / total_kb)) * 100, 2) if total_kb > 0 else 0.0

    # Distinguish configured PQC parameters from runtime verification
    conf_path = Path("/home/quant/mycelium/mcp_layer/crypto_provider.conf")
    configured_kem = "ML-KEM-768"
    if conf_path.exists():
        for line in conf_path.read_text().splitlines():
            if line.startswith("active_kem="):
                configured_kem = line.split("=", 1)[1].strip()
    vitals["configured_kem"] = configured_kem
    vitals["runtime_kem"] = "ML-KEM-768"
    vitals["runtime_kem_verified"] = False  # Strictly False until proven by session handshake
    vitals["cmvp_certificate"] = None       # Strict NULL policy

    # TPM 2.0 Silicon Evidence Reference (explicitly distinguished from verified attestation)
    tpm_available = Path("/dev/tpmrm0").exists() or Path("/dev/tpm0").exists()
    vitals["tpm"] = {
        "device_available": tpm_available,
        "pcr_bank": "sha256",
        "pcr_selection": [15],
        "quote_verified": False,
        "attestation_status": "UNVERIFIED"
    }

    # Read CPU temperature
    tz_path = Path("/sys/class/thermal/thermal_zone0/temp")
    if tz_path.exists():
        try:
            vitals["temp_c"] = round(int(tz_path.read_text().strip()) / 1000.0, 1)
        except Exception:
            pass

    return vitals

def responsive_sleep(seconds: float):
    """Sleep in 0.25s slices so shutdown_requested responds immediately."""
    end_time = time.monotonic() + seconds
    while not shutdown_requested and time.monotonic() < end_time:
        time.sleep(min(0.25, end_time - time.monotonic()))

def _spool_locally(payload: dict):
    try:
        SPOOL_DIR.mkdir(parents=True, exist_ok=True)
        with open(SPOOL_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload) + "\n")
            f.flush()
            os.fsync(f.fileno())
    except Exception as err:
        logger.error("Failed to write to local spool file: %s", err)


def replay_spool(
    producer,
    topic: str = TOPIC_NAME,
    spool_file: Path = SPOOL_FILE,
    seen_event_ids: set[str] | None = None,
) -> tuple[int, int]:
    """
    Replay spooled JSONL telemetry events to Kafka in order, deduplicating by event_id.
    Returns (replayed_count, duplicate_skipped_count). Preserves unsent lines on failure.
    """
    if producer is None or not spool_file.exists():
        return (0, 0)

    lines = spool_file.read_text(encoding="utf-8").splitlines()
    if not lines:
        return (0, 0)

    seen = seen_event_ids if seen_event_ids is not None else set()
    replayed = 0
    duplicates = 0
    remaining: list[str] = []

    for idx, raw in enumerate(lines):
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        event_id = str(payload.get("event_id", ""))
        if event_id and event_id in seen:
            duplicates += 1
            continue
        try:
            fut = producer.send(topic, payload)
            fut.get(timeout=SEND_WAIT_S)
            if event_id:
                seen.add(event_id)
            replayed += 1
        except Exception as exc:
            logger.warning("Spool replay interrupted at index %d (%s); preserving remaining %d events.", idx, exc, len(lines) - idx)
            remaining = lines[idx:]
            break

    tmp_path = spool_file.with_suffix(".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        if remaining:
            f.write("\n".join(remaining) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, spool_file)
    return (replayed, duplicates)

def main():
    if not KAFKA_AVAILABLE:
        logger.error("kafka-python-ng is not installed in the active environment.")
        sys.exit(1)

    logger.info("Starting Quantum Flex Telemetry Forwarder (Session: %s)...", PRODUCER_SESSION_ID)
    logger.info(
        "Configured Broker: %s | Topic: %s | Interval: %ds | Compression: %s (linger=%dms)",
        BROKER_HOST,
        TOPIC_NAME,
        POLL_INTERVAL,
        _resolve_compression_type(COMPRESSION_ENV) or "none",
        LINGER_MS,
    )

    signer = _load_signer()
    logger.info("Telemetry signing: %s", f"ON (key_id={signer[1]})" if signer else "OFF (legacy unsigned)")
    backoff = ReconnectBackoff()
    producer = None
    seen_event_ids: set[str] = set()
    try:
        producer = _build_producer()
        logger.info("Successfully connected to Kafka broker %s", BROKER_HOST)
        replayed, dupes = replay_spool(producer, TOPIC_NAME, SPOOL_FILE, seen_event_ids)
        if replayed or dupes:
            logger.info("Replayed %d spooled events (%d duplicates skipped).", replayed, dupes)
    except Exception as e:
        logger.warning(
            "Kafka broker (%s) unreachable (%s). Initializing local Yoga spooling -> %s",
            BROKER_HOST, e, SPOOL_FILE
        )

    sequence_id = 0
    consecutive_failures = 0
    total_failures = 0

    try:
        while not shutdown_requested:
            sequence_id += 1
            vitals = get_system_vitals()
            payload = {
                "schema_version": "1.0.0",
                "event_id": str(uuid.uuid4()),
                "producer_session": PRODUCER_SESSION_ID,
                "sequence_id": sequence_id,
                "source": "yoga7-master",
                "event": "NODE_TELEMETRY_PULSE",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "data": vitals
            }
            # Sign before publish *and* before spooling, so replayed pulses are signed too.
            payload = _seal(payload, signer)

            if producer is not None:
                try:
                    future = producer.send(TOPIC_NAME, payload)
                    record = future.get(timeout=SEND_WAIT_S)

                    if consecutive_failures > 0:
                        logger.info("Kafka connection recovered after %d consecutive failure(s).", consecutive_failures)
                        consecutive_failures = 0

                    logger.info(
                        "Published telemetry seq=%d (RAM: %s%%, Temp: %s°C, KEM: %s) -> partition %s offset %s",
                        sequence_id,
                        vitals.get("ram_used_pct"),
                        vitals.get("temp_c", "N/A"),
                        vitals.get("configured_kem"),
                        record.partition,
                        record.offset
                    )
                except Exception as e:
                    consecutive_failures += 1
                    total_failures += 1
                    logger.error(
                        "Failed to publish to broker seq=%d (falling back to local spool): %s",
                        sequence_id, e
                    )
                    _spool_locally(payload)
                    _close_quietly(producer)
                    producer = None
                    backoff.failed(time.monotonic())
            else:
                _spool_locally(payload)
                logger.info(
                    "Spooled telemetry seq=%d (RAM: %s%%, Temp: %s°C, KEM: %s) -> %s",
                    sequence_id,
                    vitals.get("ram_used_pct"),
                    vitals.get("temp_c", "N/A"),
                    vitals.get("configured_kem"),
                    SPOOL_FILE.name
                )
                # Time-based reconnect with backoff (15 s doubling to 120 s).
                if backoff.due(time.monotonic()):
                    try:
                        producer = _build_producer()
                        logger.info("Kafka broker %s reconnected. Resuming live stream.", BROKER_HOST)
                        backoff.succeeded()
                        replayed, dupes = replay_spool(producer, TOPIC_NAME, SPOOL_FILE, seen_event_ids)
                        if replayed or dupes:
                            logger.info("Replayed %d spooled events on reconnect (%d duplicates skipped).", replayed, dupes)
                    except Exception as e:  # noqa: BLE001
                        if producer is not None:
                            _close_quietly(producer)
                        producer = None
                        backoff.failed(time.monotonic())
                        logger.info("Reconnect attempt failed (%s); next in %.0fs", type(e).__name__, backoff.delay)

            responsive_sleep(POLL_INTERVAL)

    except Exception as e:
        logger.exception("Unexpected error in telemetry loop: %s", e)
    finally:
        if producer is not None:
            logger.info("Flushing pending messages and closing Kafka producer (timeout=10s)...")
            try:
                producer.flush(timeout=5)
                producer.close(timeout=10)
                logger.info("Producer successfully closed.")
            except Exception as e:
                logger.warning("Error during producer close: %s", e)
        logger.info("Telemetry forwarder shutdown complete. Total pulses generated: %d, total failures: %d", sequence_id, total_failures)

if __name__ == "__main__":
    main()
