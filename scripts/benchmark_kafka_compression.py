#!/usr/bin/env python3
"""
Benchmark Kafka telemetry payload compression (none vs gzip vs lz4 vs zstd).

Runs an offline codec benchmark by default (CPU time, compressed size, ratio)
and supports `--live` to benchmark against an active Kafka broker.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from pathlib import Path
from typing import Callable, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.qf_kafka_telemetry_forwarder import get_system_vitals  # noqa: E402


def _build_codecs() -> Dict[str, Optional[Callable[[bytes], bytes]]]:
    codecs: Dict[str, Optional[Callable[[bytes], bytes]]] = {
        "none": lambda b: b,
        "gzip": lambda b: gzip.compress(b, compresslevel=6),
    }
    try:
        import lz4.frame  # type: ignore

        codecs["lz4"] = lz4.frame.compress
    except ImportError:
        codecs["lz4"] = None

    try:
        import zstandard  # type: ignore

        cctx = zstandard.ZstdCompressor(level=3)
        codecs["zstd"] = cctx.compress
    except ImportError:
        codecs["zstd"] = None

    return codecs


def run_offline_benchmark(count: int, batch_size: int) -> None:
    sample_vitals = get_system_vitals()
    records = [
        json.dumps(
            {
                "schema_version": "1.0.0",
                "sequence_id": i,
                "source": "yoga7-master",
                "event": "NODE_TELEMETRY_PULSE",
                "data": sample_vitals,
            }
        ).encode("utf-8")
        for i in range(count)
    ]
    batches = [
        b"".join(records[i : i + batch_size]) for i in range(0, len(records), batch_size)
    ]
    raw_bytes = sum(len(b) for b in batches)

    print(
        f"Offline codec benchmark: {count} records in {len(batches)} batches "
        f"(raw={raw_bytes / 1024:.1f} KiB)"
    )
    print(f"{'Codec':<8} {'Compressed KiB':>15} {'Ratio':>8} {'CPU ms':>10} {'Wall ms':>10}")
    print("-" * 57)

    for name, fn in _build_codecs().items():
        if fn is None:
            print(f"{name:<8} {'(not installed)':>15}")
            continue
        t_wall0 = time.perf_counter()
        t_cpu0 = time.process_time()
        comp_bytes = sum(len(fn(batch)) for batch in batches)
        cpu_ms = (time.process_time() - t_cpu0) * 1000.0
        wall_ms = (time.perf_counter() - t_wall0) * 1000.0
        ratio = raw_bytes / comp_bytes if comp_bytes else 0.0
        print(f"{name:<8} {comp_bytes / 1024:>15.2f} {ratio:>7.2f}x {cpu_ms:>10.2f} {wall_ms:>10.2f}")


def run_live_benchmark(broker: str, topic: str, count: int) -> None:
    from kafka import KafkaProducer  # type: ignore

    sample_vitals = get_system_vitals()
    codecs = _build_codecs()
    print(f"Live Kafka benchmark against {broker} topic={topic} ({count} msgs/codec)")
    for name, fn in codecs.items():
        if fn is None:
            print(f"  {name}: skipped (codec package not installed)")
            continue
        comp_arg = None if name == "none" else name
        producer = KafkaProducer(
            bootstrap_servers=[broker],
            value_serializer=lambda v: json.dumps(v).encode("utf-8"),
            compression_type=comp_arg,
            linger_ms=50,
            batch_size=16384,
            request_timeout_ms=3000,
        )
        t_wall0 = time.perf_counter()
        t_cpu0 = time.process_time()
        futures = [
            producer.send(topic, {"seq": i, "codec": name, "data": sample_vitals})
            for i in range(count)
        ]
        producer.flush(timeout=10)
        for fut in futures:
            fut.get(timeout=5)
        cpu_ms = (time.process_time() - t_cpu0) * 1000.0
        wall_ms = (time.perf_counter() - t_wall0) * 1000.0
        producer.close(timeout=5)
        print(f"  {name:<6}: wall={wall_ms:.1f}ms cpu={cpu_ms:.1f}ms")


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark QuantumFlex Kafka compression")
    parser.add_argument("--count", type=int, default=2000, help="Number of telemetry messages")
    parser.add_argument("--batch-size", type=int, default=20, help="Messages per batch (offline)")
    parser.add_argument("--live", action="store_true", help="Also publish to live Kafka broker")
    parser.add_argument("--broker", default="127.0.0.1:9092")
    parser.add_argument("--topic", default="qf-telemetry-bench")
    args = parser.parse_args()

    run_offline_benchmark(args.count, args.batch_size)
    if args.live:
        run_live_benchmark(args.broker, args.topic, args.count)


if __name__ == "__main__":
    main()
