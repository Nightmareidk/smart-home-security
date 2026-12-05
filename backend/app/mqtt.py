import json
import logging
import ssl
import threading
from collections.abc import Callable

import paho.mqtt.client as mqtt

from .config import Settings

log = logging.getLogger("home.mqtt")

SUBSCRIPTIONS = [
    "home/env/+",
    "home/plant/soil",
    "home/sensor/fire",
    "home/door/state",
    "home/door/access",
    "home/actuator/+/state",
    "home/camera/event",
    "home/node/+/status",
]


class MqttBridge:
    """Connects to the MQTT broker and reconnects by itself if it drops.

    It logs in as its own identity (HOME_MQTT_USERNAME), and uses TLS if HOME_MQTT_TLS is set. With TLS, the broker's
    certificate and name are always checked, and it never falls back to a connection without TLS. MQTT 5 is used so
    that the broker says when it refuses a command (MQTT 3 says "success" either way). See docs/MQTT_SECURITY.md.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.connected = False
        self.on_message: Callable[[str, bytes, bool], None] = lambda topic, payload, retained: None
        self.on_connected: Callable[[], None] = lambda: None
        self.on_disconnected: Callable[[], None] = lambda: None
        self.on_refused_login: Callable[[str], None] = lambda reason: None  # the broker refused the login
        self.on_refused_command: Callable[[str], None] = lambda topic: None  # the broker refused something that was sent
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="home-server", protocol=mqtt.MQTTv5)
        if settings.mqtt_username:
            self._client.username_pw_set(settings.mqtt_username, settings.mqtt_password)
        if settings.mqtt_tls:
            # None uses the computer's own trusted authorities. The host name is checked too.
            self._client.tls_set(ca_certs=settings.mqtt_ca_file or None, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
        elif settings.mqtt_host not in ("localhost", "127.0.0.1", "::1"):
            log.warning("MQTT to %s is not encrypted, so the password and the messages can be read on the network. Set HOME_MQTT_TLS.", settings.mqtt_host)
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message
        self._client.on_subscribe = self._on_subscribe
        self._client.on_publish = self._on_publish
        # What was sent, until the broker answers. The lock is never held while paho runs.
        self._lock = threading.Lock()
        self._sent: dict[int, str] = {}
        self._early: dict[int, mqtt.ReasonCode] = {}
        self._subscribing: dict[int, list[str]] = {}

    def start(self) -> None:
        s = self.settings
        log.info("Connecting to MQTT broker at %s:%s%s, as %s", s.mqtt_host, s.mqtt_port, " with TLS" if s.mqtt_tls else "", s.mqtt_username or "nobody")
        self._client.connect_async(s.mqtt_host, s.mqtt_port, keepalive=30)
        self._client.loop_start()

    def stop(self) -> None:
        self._client.loop_stop()
        try:
            self._client.disconnect()
        except Exception:  # shutting down anyway
            pass

    def publish(self, topic: str, payload: dict, retain: bool = False) -> bool:
        """True if it was handed to the broker. If the broker then refuses it, on_refused_command is called."""
        if not self.connected:
            log.warning("Not connected to the broker, dropped message for %s", topic)
            return False
        info = self._client.publish(topic, json.dumps(payload), qos=1, retain=retain)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            return False
        with self._lock:
            early = self._early.pop(info.mid, None)
            if early is None:
                self._sent[info.mid] = topic
        if early is not None:
            self._answered(topic, early)
        return True

    def _on_publish(self, client, userdata, mid, reason_code, properties=None):
        with self._lock:
            topic = self._sent.pop(mid, None)
            if topic is None:  # the answer came before publish() could note it
                self._early[mid] = reason_code
                return
        self._answered(topic, reason_code)

    def _answered(self, topic: str, reason_code) -> None:
        if reason_code.is_failure:
            log.error("The broker refused the message to %s (%s). Check the server's MQTT permissions.", topic, reason_code)
            try:
                self.on_refused_command(topic)
            except Exception:
                log.exception("on_refused_command hook failed")

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            self.connected = False
            if reason_code in ("Not authorized", "Bad user name or password"):
                log.error("The broker refused the server's login (%s). Check HOME_MQTT_USERNAME and HOME_MQTT_PASSWORD.", reason_code)
            else:
                log.error("The broker refused the connection (%s)", reason_code)
            try:
                self.on_refused_login(str(reason_code))
            except Exception:
                log.exception("on_refused_login hook failed")
            return
        self.connected = True
        log.info("Connected to the broker")
        for topic in SUBSCRIPTIONS:
            _, mid = client.subscribe(topic, qos=1)
            with self._lock:
                self._subscribing[mid] = [topic]
        try:
            self.on_connected()
        except Exception:
            log.exception("on_connected hook failed")

    def _on_subscribe(self, client, userdata, mid, reason_code_list, properties=None):
        with self._lock:
            topics = self._subscribing.pop(mid, [])
        for topic, code in zip(topics, reason_code_list):
            if code.is_failure:
                log.error("The broker refused the subscription to %s (%s), so those messages cannot arrive.", topic, code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = False
        log.warning("Disconnected from the broker (%s), will retry", reason_code)
        try:
            self.on_disconnected()
        except Exception:
            log.exception("on_disconnected hook failed")

    def _on_message(self, client, userdata, msg):
        try:
            # msg.retain is only set when the broker had stored the message, not when a new one arrives.
            self.on_message(msg.topic, bytes(msg.payload), bool(msg.retain))
        except Exception:
            log.exception("Error handling message on %s", msg.topic)
