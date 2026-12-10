import json
import logging
import math
import os
import re
import ssl
import time

import paho.mqtt.client as mqtt

log = logging.getLogger("vision.mqtt")
TOPIC = "home/camera/event"
TYPES = {"person", "face", "fire", "smoke"}
NAME_RE = re.compile(r"^[a-z0-9_]{1,40}$")  # the same names as ai/face/store.py
VISIT_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
PICTURE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}\.jpg$")


def valid_event(event: dict) -> bool:
    """Only what docs/CONTRACT.md allows is sent: a wrong or misleading event is dropped, never "fixed"."""
    if not isinstance(event, dict) or set(event) - {"type", "confidence", "name", "visit", "people", "snapshot"}:
        return False
    c = event.get("confidence")
    if event.get("type") not in TYPES or isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c) or not 0 <= c <= 1:
        return False
    if "name" in event and not (isinstance(event["name"], str) and NAME_RE.match(event["name"])):
        return False
    if "name" in event and event["type"] != "face":
        return False  # a name only comes from a recognised face
    if "visit" in event and not (isinstance(event["visit"], str) and VISIT_RE.match(event["visit"])):
        return False
    people = event.get("people", 0)
    if isinstance(people, bool) or not isinstance(people, int) or not 0 <= people <= 50:
        return False
    return "snapshot" not in event or (isinstance(event["snapshot"], str) and bool(PICTURE_RE.match(event["snapshot"])))


def secure(client: mqtt.Client) -> None:
    """Logs in and uses TLS from the environment, so the password is never on the command line or in a log.

    HOME_MQTT_USERNAME and HOME_MQTT_PASSWORD are this program's own login. With HOME_MQTT_TLS=true the broker's
    certificate and name are always checked, against HOME_MQTT_CA_FILE if it is set. See docs/MQTT_SECURITY.md.
    """
    if os.environ.get("HOME_MQTT_USERNAME"):
        client.username_pw_set(os.environ["HOME_MQTT_USERNAME"], os.environ.get("HOME_MQTT_PASSWORD", ""))
    if os.environ.get("HOME_MQTT_TLS", "").strip().lower() in ("1", "true", "yes"):
        client.tls_set(ca_certs=os.environ.get("HOME_MQTT_CA_FILE") or None, cert_reqs=ssl.CERT_REQUIRED)


class EventPublisher:
    """Sends camera events to the message broker. Reconnects by itself."""

    def __init__(self, host: str, port: int, client_id: str = "camera-ai"):
        self.connected = False
        self._quiet_until = 0.0
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        secure(self._client)
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.connect_async(host, port, keepalive=30)
        self._client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = reason_code == 0
        if self.connected:
            log.info("Connected to the broker")
        else:
            log.error("The broker refused the connection (%s). Check HOME_MQTT_USERNAME and HOME_MQTT_PASSWORD.", reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        if self.connected:
            log.warning("Lost the broker, will retry")
        self.connected = False

    def wait_until_connected(self, timeout: float = 3.0) -> bool:
        """Give the broker a moment to answer, so the very first event is not lost."""
        end = time.time() + timeout
        while not self.connected and time.time() < end:
            time.sleep(0.05)
        return self.connected

    def publish(self, event: dict) -> bool:
        """True only if the event was handed to the broker connection. False: try again later (or never, if invalid)."""
        if not valid_event(event):
            log.error("Not sent, it is not a valid camera event: %s", event)
            return False
        if not self.connected:
            if time.monotonic() >= self._quiet_until:  # at most one warning every 10 seconds
                log.warning("Not connected to the broker: %s waits", event.get("type"))
                self._quiet_until = time.monotonic() + 10
            return False
        info = self._client.publish(TOPIC, json.dumps(event), qos=1)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def close(self) -> None:
        self.connected = False  # stopping on purpose: not "lost"
        self._client.loop_stop()
        try:
            self._client.disconnect()
        except Exception:  # noqa: BLE001
            pass
