"""Read-only consumer-lag check: committed offsets of the live group vs end offsets.
Never subscribes or joins the group, so it cannot trigger a rebalance."""
import os, sys, time
sys.path.insert(0, os.path.expanduser("~/mycelium"))
for line in open(os.path.expanduser("~/.config/quantumflex/kafka-ca/kafka-consumer.env")):
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1); os.environ.setdefault(k, v.strip().strip('"'))
os.environ["QF_KAFKA_REQUIRE_SASL"] = "1"
from kafka import KafkaAdminClient, KafkaConsumer, TopicPartition
from src.kafka_security import kafka_security_kwargs
broker = "100.110.134.92:9094"; topic = "qf-telemetry"; group = "qf-amara-athena-group"
sec = kafka_security_kwargs()
admin = KafkaAdminClient(bootstrap_servers=[broker], client_id="qf-lag-probe", **sec)
committed = (admin.list_consumer_group_offsets(group) if hasattr(admin, "list_consumer_group_offsets") else admin.list_group_offsets(group))
probe = KafkaConsumer(bootstrap_servers=[broker], client_id="qf-lag-probe", enable_auto_commit=False, **sec)
parts = [TopicPartition(topic, p) for p in sorted(probe.partitions_for_topic(topic) or [])]
end = probe.end_offsets(parts)
total = 0
for tp in parts:
    c = (committed.get(group) if group in committed else committed).get(tp); c = c.offset if c else None
    lag = None if c is None else end[tp] - c
    total += lag or 0
    print(f"{time.strftime('%H:%M:%S')} {topic}[{tp.partition}] end={end[tp]} committed={c} lag={lag}")
print("TOTAL_LAG", total)
probe.close(); admin.close()
