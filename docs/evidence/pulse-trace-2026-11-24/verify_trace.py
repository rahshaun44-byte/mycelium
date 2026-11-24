import os, sys, json, copy, hashlib
sys.path.insert(0, os.path.expanduser("~/mycelium"))
for line in open(os.path.expanduser("~/.config/quantumflex/kafka-ca/kafka-consumer.env")):
    line=line.strip()
    if line and not line.startswith("#") and "=" in line:
        k,v=line.split("=",1); os.environ.setdefault(k,v.strip().strip('"'))
os.environ["QF_KAFKA_REQUIRE_SASL"]="1"
from kafka import KafkaConsumer, TopicPartition
from src.kafka_security import kafka_security_kwargs
from src.telemetry_signing import verify_envelope, TelemetrySignatureError, load_public_key
pub_path = os.path.expanduser("~/.config/quantumflex/telemetry/qfx-yoga-telemetry-v1.pub.pem")
pins = {"qfx-yoga-telemetry-v1": load_public_key(pub_path)}           # same pin as the live unit
tp=TopicPartition("qf-telemetry",0)
c=KafkaConsumer(bootstrap_servers=["100.110.134.92:9094"], group_id=None, enable_auto_commit=False, consumer_timeout_ms=10000, **kafka_security_kwargs())
c.assign([tp]); c.seek(tp,10970)
msgs=[]
for m in c:
    msgs.append(m)
    if m.offset>=10971: break
c.close()
for m in msgs:
    d=json.loads(m.value)
    v=verify_envelope(d, pins)
    print(f"offset {m.offset}: key_id={d['key_id']} event_id={d['event_id']} VERIFIED; pulse.event_id={v.pulse.get('event_id')} host={v.pulse.get('hostname') or v.pulse.get('node_id')}")
a=json.loads(msgs[0].value); b=json.loads(msgs[1].value)
print("offsets 10970 and 10971 byte-identical:", msgs[0].value==msgs[1].value)
bad=copy.deepcopy(a); s=bad["signed"]; bad["signed"]=(s[:-2]+("0" if s[-2]!="0" else "1")+s[-1]) if isinstance(s,str) else s
try:
    verify_envelope(bad, pins); print("NEGATIVE CONTROL FAILED: tampered envelope verified")
except TelemetrySignatureError as e:
    print("negative control: tampered copy rejected ->", type(e).__name__)
print("pinned key sha256:", hashlib.sha256(open(pub_path,'rb').read()).hexdigest()[:16])
