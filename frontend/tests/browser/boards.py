"""Pretend boards that send exactly what a test asks for, and record every command the server sends.

Started by harness.mjs, which writes one JSON message per line and reads one per line. It only connects to the test
broker, with TLS and the test-only identity "test-boards", whose login comes from the environment (never from the
command line). The simulator is not used for this, because it keeps sending its own normal readings.
"""
import json
import os
import ssl
import sys
import threading

import paho.mqtt.client as mqtt

lock = threading.Lock()


def say(message):
    with lock:
        print(json.dumps(message), flush=True)


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code.is_failure:
        say({"refused": str(reason_code)})
        return
    for topic in ("home/actuator/+/command", "home/door/command"):
        client.subscribe(topic, qos=1)
    say({"connected": True})


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="test-boards")
client.username_pw_set(os.environ["TEST_MQTT_USERNAME"], os.environ["TEST_MQTT_PASSWORD"])
client.tls_set(ca_certs=os.environ["TEST_MQTT_CA_FILE"], cert_reqs=ssl.CERT_REQUIRED)
client.reconnect_delay_set(min_delay=1, max_delay=1)
client.on_connect = on_connect
client.on_message = lambda c, u, m: None if m.retain else say({"command": [m.topic, json.loads(m.payload)]})
client.connect("127.0.0.1", int(sys.argv[1]))
client.loop_start()

for line in sys.stdin:
    message = json.loads(line)
    sent = client.publish(message["topic"], json.dumps(message["payload"]), qos=1, retain=message["retain"])
    try:
        sent.wait_for_publish(5)
    except (RuntimeError, ValueError):
        pass  # not connected: the test sees that nothing happened
    say({"done": message["id"]})
