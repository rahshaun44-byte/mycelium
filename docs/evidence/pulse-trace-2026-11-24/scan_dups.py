import os, sys, json, collections
sys.path.insert(0, os.path.expanduser("~/mycelium"))
for line in open(os.path.expanduser("~/.config/quantumflex/kafka-ca/kafka-consumer.env")):
    line=line.strip()
    if line and not line.startswith("#") and "=" in line:
        k,v=line.split("=",1); os.environ.setdefault(k,v.strip().strip('"'))
os.environ["QF_KAFKA_REQUIRE_SASL"]="1"
from kafka import KafkaConsumer, TopicPartition
from src.kafka_security import kafka_security_kwargs
tp=TopicPartition("qf-telemetry",0)
c=KafkaConsumer(bootstrap_servers=["100.110.134.92:9094"], group_id=None, enable_auto_commit=False, consumer_timeout_ms=10000, **kafka_security_kwargs())
c.assign([tp]); end=c.end_offsets([tp])[tp]; start=max(0,end-600); c.seek(tp,start)
rows=[]
for m in c:
    try: eid=json.loads(m.value).get("event_id")
    except Exception: eid=None
    rows.append((m.offset,eid,m.timestamp))
    if m.offset>=end-1: break
c.close()
cnt=collections.Counter(e for _,e,_ in rows if e)
d=[e for e,n in cnt.items() if n>1]
print(f"scanned offsets {start}..{end-1}: {len(rows)} msgs, {len(cnt)} unique event_ids, duplicated ids={len(d)}")
for o,e,t in rows:
    if e=="d400f40c-4890-480f-a0c7-fcde839c6956": print("  d400f40c at offset",o,"ts",t)
gaps=[ (rows[i][2]-rows[i-1][2]) for i in range(1,len(rows)) if rows[i][1] in d ]
print("example dup pairs (offset,offset):", [ [o for o,e,_ in rows if e==x][:2] for x in d[:5]])
