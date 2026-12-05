"""Jarvis speaks important alerts out loud when the house server publishes them on home/jarvis/say."""
import json
import logging
import os
import queue
import ssl
import threading
import time

log = logging.getLogger("jarvis.alerts")
TOPIC = "home/jarvis/say"
MAX_TEXT = 200


def secure(client) -> None:
    """Logs in and uses TLS from the environment, so the password is never on the command line or in a log.

    HOME_MQTT_USERNAME and HOME_MQTT_PASSWORD are this program's own login (jarvis-voice). With HOME_MQTT_TLS=true the
    broker's certificate and name are always checked, against HOME_MQTT_CA_FILE if it is set. See docs/MQTT_SECURITY.md.
    """
    if os.environ.get("HOME_MQTT_USERNAME"):
        client.username_pw_set(os.environ["HOME_MQTT_USERNAME"], os.environ.get("HOME_MQTT_PASSWORD", ""))
    if os.environ.get("HOME_MQTT_TLS", "").strip().lower() in ("1", "true", "yes"):
        client.tls_set(ca_certs=os.environ.get("HOME_MQTT_CA_FILE") or None, cert_reqs=ssl.CERT_REQUIRED)


class Deduper:
    """Stops the same sentence being spoken again and again."""

    def __init__(self, seconds: float = 20.0):
        self.seconds = seconds
        self._last: dict[str, float] = {}

    def allow(self, text: str, now: float) -> bool:
        last = self._last.get(text)
        if last is not None and now - last < self.seconds:
            return False
        self._last[text] = now
        return True


def clean(payload: bytes) -> str | None:
    """The sentence to speak, or None if the message is not a proper one."""
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        return None
    text = data.get("text") if isinstance(data, dict) else None
    if not isinstance(text, str) or not text.strip():
        return None
    return text.strip()[:MAX_TEXT]


class AlertListener:
    def __init__(self, host: str, port: int, speak):
        import paho.mqtt.client as mqtt

        self.speak = speak
        self.deduper = Deduper()
        self.queue: queue.Queue[str] = queue.Queue(maxsize=10)
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="jarvis-voice")
        secure(self.client)
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.connect_async(host, port, keepalive=30)
        self.client.loop_start()
        threading.Thread(target=self._worker, daemon=True).start()

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            log.warning("The broker refused the connection (%s). Check HOME_MQTT_USERNAME and HOME_MQTT_PASSWORD.", reason_code)
            return
        client.subscribe(TOPIC, qos=1)

    def _on_message(self, client, userdata, msg):
        text = clean(bytes(msg.payload))
        if text and not self.queue.full():
            self.queue.put(text)

    def _worker(self):
        while True:
            text = self.queue.get()
            if not self.deduper.allow(text, time.time()):
                continue
            try:
                log.info("Alert: %s", text)
                self.speak(text)
            except Exception:
                log.exception("Could not speak the alert")

    def close(self):
        self.client.loop_stop()
