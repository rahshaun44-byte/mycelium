# QFKAFKA-01: Live Kafka Broker, Spool Replay & Compression Benchmark Report

**Date:** 2026-11-17  
**Objective:** Phase II Priority 2 — Live Kafka Broker Validation (`127.0.0.1:9092`)  
**Highest Level Achieved:** **Level 3 (Runtime Verified)** on `qfx-yoga`

---

## 1. Broker & Client Environment
* **Broker Container:** `qf-kafka-broker` (`docker.io/confluentinc/cp-kafka:7.6.0`, KRaft mode, rootless Podman `5.7.0`, `--memory 1536m`, `--cpus 2.0`, bound to `127.0.0.1:9092`)
* **Client Library:** `kafka-python-ng==2.2.3`, `lz4==4.4.5`, `zstandard==0.25.0`
* **Benchmark Script:** [benchmark_kafka_compression.py](file:///home/quant/mycelium/scripts/benchmark_kafka_compression.py)
* **Forwarder & Replay:** [qf_kafka_telemetry_forwarder.py](file:///home/quant/mycelium/scripts/qf_kafka_telemetry_forwarder.py)

---

## 2. Experiment A & B: Live Broker Availability, Durable Spool Replay & Consumer Round-Trip
* **Topic:** `qf-live-verify-558de1ff` (1 partition)
* **Input Spool:** `5` unique telemetry events (`sequence_id` `1..5`) + `1` duplicate `event_id` (`live-3`)
* **Observed Results:**
  * `replay_spool(...)` over `lz4` producer (`linger_ms=20`) replayed **`5`**, skipped **`1` duplicate**, and drained `telemetry_spool.jsonl` to **`0` bytes**.
  * `KafkaConsumer` (`auto_offset_reset='earliest'`) consumed **`[1, 2, 3, 4, 5]`** in exact order (`LIVE_KAFKA_REPLAY_AND_CONSUME_OK`).

---

## 3. Experiment C: Live 2,000-Message Compression Benchmark (`127.0.0.1:9092`)
Command executed:
```bash
/home/quant/mycelium/venv/bin/python3 scripts/benchmark_kafka_compression.py --live --count 2000
```

### Offline Batch Codec Ratio (2,000 records, 100 batches, `1147.35 KiB` raw)
| Codec | Compressed KiB | Ratio | Codec CPU ms | Codec Wall ms |
| :--- | ---: | ---: | ---: | ---: |
| `none` | 1147.35 | 1.00x | 0.01 | 0.01 |
| `gzip` | 52.38 | 21.90x | 2.90 | 2.90 |
| `lz4` | 65.72 | 17.46x | **0.31** | **0.31** |
| `zstd` | **46.96** | **24.43x** | 0.79 | 0.80 |

### Live Broker Publish (`2000 msgs/codec` to `qf-telemetry-bench`, `linger_ms=50`, `batch_size=16384`)
| Codec | Live Wall ms | Live Producer CPU ms | Speedup vs `none` (Wall) |
| :--- | ---: | ---: | ---: |
| `none` | 384.0 ms | 124.6 ms | 1.00x |
| `gzip` | 53.0 ms | 40.9 ms | 7.25x |
| `lz4` | 49.5 ms | **38.9 ms** | 7.76x |
| `zstd` | **49.3 ms** | 50.3 ms | **7.79x** |

*Conclusion:* Enabling `lz4` or `zstd` with `linger_ms=50` reduces live 2,000-message publish wall time by **~7.8x** (`384.0 ms` → `49.3–49.5 ms`) and cuts producer CPU by **2.5x–3.2x** vs. uncompressed `none`, while shrinking wire volume by **17.46x (`lz4`)** to **24.43x (`zstd`)**.

---

## 4. Explicit Scope Boundaries
* **Verified:** Single-node KRaft broker (`127.0.0.1:9092`) live publish, `lz4`/`zstd`/`gzip` compression, `replay_spool` deduplication, and `KafkaConsumer` delivery.
* **Outstanding:** Cross-node Kafka transport over Tailscale when `g6pro-1` (`100.110.134.92`) is brought online.
