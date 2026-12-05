"""One MQTT client for a security check: it logs in, subscribes, publishes, and says what the broker answered.

harness.mjs writes the plan as JSON on stdin, so no password is ever on the command line, and reads the result as JSON
from stdout. MQTT 5 is used, so the broker says when it refuses a message.
"""
import json
import ssl
import sys
import time

import paho.mqtt.client as mqtt

plan = json.loads(sys.stdin.read())
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=plan.get("client_id", ""), protocol=mqtt.MQTTv5)
if plan.get("username") is not None:
    client.username_pw_set(plan["username"], plan.get("password", ""))
if plan.get("ca_file"):
    client.tls_set(ca_certs=plan["ca_file"], cert_reqs=ssl.CERT_REQUIRED)
if plan.get("will"):
    client.will_set(plan["will"][0], json.dumps(plan["will"][1]), qos=1, retain=True)
result = {"connect": None, "subscribed": [], "published": {}, "received": []}
client.on_connect = lambda c, u, f, rc, p=None: result.update(connect=str(rc))
client.on_subscribe = lambda c, u, mid, rcs, p=None: result["subscribed"].extend(str(r) for r in rcs)
client.on_message = lambda c, u, m: result["received"].append([m.topic, m.payload.decode(errors="replace"), bool(m.retain)])
sent = {}
client.on_publish = lambda c, u, mid, rc, p=None: result["published"].__setitem__(sent.get(mid, str(mid)), str(rc))


def wait(test, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not test():
        time.sleep(0.05)


try:
    client.connect("127.0.0.1", plan["port"], keepalive=30)
    client.loop_start()
    wait(lambda: result["connect"] is not None, 5)
    if result["connect"] == "Success":
        for topic in plan.get("subscribe", []):
            client.subscribe(topic, qos=1)
        wait(lambda: len(result["subscribed"]) >= len(plan.get("subscribe", [])), 3)
        for message in plan.get("publish", []):
            info = client.publish(message["topic"], json.dumps(message["payload"]), qos=1, retain=message.get("retain", False))
            sent[info.mid] = message["topic"]
        wait(lambda: len(result["published"]) >= len(plan.get("publish", [])), 3)
        time.sleep(plan.get("listen", 0))
        if plan.get("drop"):  # an abrupt drop, so the broker would send the Last Will
            client.socket().close()
            time.sleep(1)
except (OSError, ssl.SSLError) as e:
    result["connect"] = f"error: {type(e).__name__}"
finally:
    client.loop_stop()
print(json.dumps(result))
