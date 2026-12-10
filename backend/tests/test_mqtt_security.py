"""MQTT security with the real broker: who may log in, which topics each one may use, and TLS.

These start Mosquitto with backend/tools/secure_broker.py, on free ports on 127.0.0.1, with temporary passwords and
certificates in a temporary folder. They are skipped if Mosquitto is not installed. Nothing here uses real hardware.
"""
import asyncio
import json
import os
import logging
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

import paho.mqtt.client as mqtt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import secure_broker  # noqa: E402

from app.config import Settings  # noqa: E402
from app.mqtt import MqttBridge  # noqa: E402

try:
    MOSQUITTO = secure_broker.find_mosquitto()
except secure_broker.SetupError:
    MOSQUITTO = None
pytestmark = pytest.mark.skipif(MOSQUITTO is None, reason="Mosquitto is not installed")

DEVICES = ("light", "growlight", "pump", "fan", "humidifier", "heater", "buzzer")
# Every topic in docs/CONTRACT.md, and the simulator's.
TOPICS = [
    "home/env/bathroom", "home/plant/soil", "home/sensor/fire", "home/door/state", "home/door/access", "home/door/command",
    *(f"home/actuator/{d}/{kind}" for d in DEVICES for kind in ("state", "command")),
    "home/camera/event", *(f"home/node/{b}/status" for b in ("plant", "door", "cam")),
    "home/security/armed", "home/alert", "home/jarvis/say", "home/sim/scenario",
]
PLANT_DEVICES = ("light", "growlight", "pump", "fan", "humidifier")
# What each identity may publish and receive. Written out here, not read from mosquitto/acl, so a mistake in that file
# is found. See the permissions matrix in docs/MQTT_SECURITY.md.
WRITE = {
    "home-server": {*(f"home/actuator/{d}/command" for d in DEVICES), "home/door/command", "home/security/armed", "home/alert", "home/jarvis/say"},
    "plant-board": {"home/env/bathroom", "home/plant/soil", "home/sensor/fire", "home/node/plant/status", *(f"home/actuator/{d}/state" for d in PLANT_DEVICES)},
    "door-board": {"home/door/state", "home/door/access", "home/node/door/status", "home/actuator/buzzer/state"},
    "cam-board": {"home/node/cam/status"},
    "camera-ai": {"home/camera/event"},
    "face-ai": {"home/camera/event"},
    "jarvis-voice": set(),
    "sim-plant": {"home/env/bathroom", "home/plant/soil", "home/sensor/fire", "home/node/plant/status", *(f"home/actuator/{d}/state" for d in DEVICES)},
    "sim-door": {"home/door/state", "home/door/access", "home/node/door/status"},
    "sim-cam": {"home/node/cam/status", "home/camera/event"},
    "sim-control": {"home/sim/scenario"},
}
READ = {
    "home-server": {"home/env/bathroom", "home/plant/soil", "home/sensor/fire", "home/door/state", "home/door/access", "home/camera/event",
                    *(f"home/actuator/{d}/state" for d in DEVICES), *(f"home/node/{b}/status" for b in ("plant", "door", "cam"))},
    "plant-board": {f"home/actuator/{d}/command" for d in PLANT_DEVICES},
    "door-board": {"home/door/command", "home/actuator/buzzer/command", "home/security/armed"},
    "cam-board": set(),
    "camera-ai": set(),
    "face-ai": set(),
    "jarvis-voice": {"home/jarvis/say"},
    "sim-plant": {f"home/actuator/{d}/command" for d in DEVICES},
    "sim-door": {"home/door/command"},
    "sim-cam": {"home/sim/scenario"},
    "sim-control": set(),
}
# Someone who may publish each topic, so that a reader can be tested.
WRITER = {topic: next(user for user, topics in WRITE.items() if topic in topics) for topic in TOPICS}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(test, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.05)
    return test()


class Broker:
    def __init__(self, folder: Path, **options):
        self.port, self.tls_port = free_port(), free_port()
        made = secure_broker.prepare(folder, self.port, self.tls_port, test=True, **options)
        self.folder, self.ca = folder, made["ca"]
        self.logins = json.loads((folder / "logins.json").read_text(encoding="utf-8"))
        self.process = None
        self.start()

    def start(self):
        self.process = subprocess.Popen([str(MOSQUITTO), "-c", str(self.folder / "mosquitto.conf")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert wait_for(lambda: self._listening(self.tls_port) and self._listening(self.port)), "the broker did not start"

    @staticmethod
    def _listening(port):
        with socket.socket() as s:
            return s.connect_ex(("127.0.0.1", port)) == 0

    def stop(self):
        self.process.terminate()
        self.process.wait(10)

    def log(self) -> str:
        return (self.folder / "broker.log").read_text(encoding="utf-8", errors="replace")


@pytest.fixture(scope="module")
def broker(tmp_path_factory):
    b = Broker(tmp_path_factory.mktemp("mqtt") / "setup", without=("test-removed",))  # an account that was removed
    yield b
    b.stop()


class Client:
    """One MQTT connection, which records everything that happens to it."""

    def __init__(self, broker, user=None, password=None, *, tls=True, client_id="", will=None, v5=True, clean=True, ca=None, host="127.0.0.1", port=None):
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv5 if v5 else mqtt.MQTTv311,
                             **({} if v5 else {"clean_session": clean}))
        if user is not None:
            self.c.username_pw_set(user, broker.logins.get(user, "") if password is None else password)
        if tls:
            self.c.tls_set(ca_certs=ca or broker.ca, cert_reqs=ssl.CERT_REQUIRED)
        if will:
            self.c.will_set(*will, qos=1, retain=True)
        self.rc, self.disconnected, self.got, self.subacks, self.pubacks, self.error = None, None, [], [], {}, None
        self.c.on_connect = lambda c, u, f, rc, p=None: setattr(self, "rc", str(rc))
        self.c.on_disconnect = lambda c, u, f, rc, p=None: setattr(self, "disconnected", str(rc))
        self.c.on_message = lambda c, u, m: self.got.append((m.topic, m.payload.decode(errors="replace"), bool(m.retain)))
        self.c.on_subscribe = lambda c, u, mid, rcs, p=None: self.subacks.extend(str(r) for r in rcs)
        self.c.on_publish = lambda c, u, mid, rc, p=None: self.pubacks.__setitem__(mid, str(rc))
        try:
            props = None
            if v5 and not clean:
                from paho.mqtt.packettypes import PacketTypes
                from paho.mqtt.properties import Properties

                props = Properties(PacketTypes.CONNECT)
                props.SessionExpiryInterval = 300
            self.c.connect(host, port or (broker.tls_port if tls else broker.port), keepalive=30, clean_start=clean if v5 else mqtt.MQTT_CLEAN_START_FIRST_ONLY, properties=props)
            self.c.loop_start()
            wait_for(lambda: self.rc is not None or self.disconnected is not None, 5)
        except (OSError, ssl.SSLError) as e:
            self.error = type(e).__name__

    @property
    def accepted(self):
        return self.rc == "Success"

    def subscribe(self, topic):
        self.c.subscribe(topic, qos=1)
        wait_for(lambda: self.subacks, 3)

    def publish(self, topic, payload="{}", retain=False):
        info = self.c.publish(topic, payload, qos=1, retain=retain)
        wait_for(lambda: info.mid in self.pubacks, 3)
        return self.pubacks.get(info.mid)

    def topics(self):
        return {topic for topic, _, _ in self.got}

    def close(self, abruptly=False):
        if abruptly and self.c.socket():
            self.c.socket().close()
        else:
            self.c.disconnect()
        self.c.loop_stop()


@pytest.fixture()
def opened():
    clients = []

    def open_client(*args, **kwargs):
        clients.append(Client(*args, **kwargs))
        return clients[-1]

    yield open_client
    for client in clients:
        try:
            client.close()
        except Exception:
            pass


def watcher(opened, broker):
    """Sees every new home/ message that reaches the broker's subscribers. Only the tests have this user."""
    w = opened(broker, "test-observer")
    w.subscribe("home/#")
    time.sleep(0.3)
    w.got.clear()  # messages that an earlier test left stored on the broker
    return w


ALLOWED = ("Success", "No matching subscribers")  # MQTT 5: both mean that the broker took the message


# ---- logging in ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tls", [True, False], ids=["tls", "localhost"])
@pytest.mark.parametrize("v5", [True, False], ids=["mqtt5", "mqtt3"])
@pytest.mark.parametrize(
    "user,password",
    [(None, None), ("home-server", "wrong"), ("nobody", "x"), ("", ""), ("home-server", ""), ("test-removed", "anything")],
    ids=["no login", "wrong password", "unknown user", "empty", "empty password", "removed account"],
)
def test_a_login_that_is_not_right_is_refused(broker, opened, user, password, tls, v5):
    client = opened(broker, user, password, tls=tls, v5=v5)
    assert not client.accepted and client.rc in ("Not authorized", "Bad user name or password", None), client.rc


@pytest.mark.parametrize("user", sorted(WRITE))
def test_every_identity_can_log_in_with_its_own_password(broker, opened, user):
    assert opened(broker, user).accepted


def test_a_wrong_password_never_falls_back_to_no_login(broker, opened):
    refused = opened(broker, "home-server", "wrong")
    assert not refused.accepted and not wait_for(lambda: refused.accepted, 2)
    assert opened(broker, None, None).rc != "Success"


# ---- topics ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("user", sorted(WRITE))
def test_each_identity_may_only_publish_its_own_topics(broker, opened, user):
    watch = watcher(opened, broker)
    client = opened(broker, user)
    answers = {topic: client.publish(topic) for topic in TOPICS}
    time.sleep(0.4)
    assert {t for t, a in answers.items() if a in ALLOWED} == WRITE[user]
    assert all(a == "Not authorized" for t, a in answers.items() if t not in WRITE[user])  # MQTT 5 tells the sender
    assert watch.topics() == {t for t in WRITE[user] if t.startswith("home/")}  # nothing else reached anyone


PATTERNS = ["#", "home/#", "home/+/+", "home/+/+/+", "+/#", "$SYS/#", "$share/group/home/#", "home/actuator/#", "home/sensor/fire"]


@pytest.mark.parametrize("user", sorted(READ))
def test_each_identity_only_receives_its_own_topics_whatever_it_subscribes_to(broker, opened, user):
    client = opened(broker, user)
    for pattern in PATTERNS:  # the broker accepts each one, but may only deliver what this identity may read
        client.subscribe(pattern)
    # The messages come from other identities: a second connection with the same login would replace this one.
    writers, skipped = {}, set()
    for topic in TOPICS:
        others = [u for u, topics in WRITE.items() if topic in topics and u != user]
        if not others:
            skipped.add(topic)
            continue
        writer = writers.get(others[0]) or writers.setdefault(others[0], opened(broker, others[0]))
        assert writer.publish(topic) in ALLOWED, (others[0], topic)
    time.sleep(0.6)
    assert not skipped & READ[user]  # nobody else could send these, and this identity may not read them anyway
    assert client.disconnected is None and client.topics() == READ[user], sorted(client.topics() ^ READ[user])
    assert not any(topic.startswith("$SYS") for topic in client.topics())


def test_a_retained_message_cannot_be_overwritten_by_someone_else(broker, opened):
    plant = opened(broker, "plant-board")
    try:
        assert plant.publish("home/sensor/fire", '{"flame": true}', retain=True) in ALLOWED
        for user in ("camera-ai", "door-board", "jarvis-voice", "home-server", "sim-control"):
            assert opened(broker, user).publish("home/sensor/fire", '{"flame": false}', retain=True) == "Not authorized", user
        later = opened(broker, "home-server")
        later.subscribe("home/sensor/fire")
        assert wait_for(lambda: later.got, 2) and later.got == [("home/sensor/fire", '{"flame": true}', True)]
    finally:
        plant.publish("home/sensor/fire", "", retain=True)  # an empty retained message removes the stored one


def test_a_last_will_only_works_on_the_identitys_own_topic(broker, opened):
    watch = watcher(opened, broker)
    fake = opened(broker, "camera-ai", will=("home/node/plant/status", json.dumps({"online": False})))
    real = opened(broker, "door-board", will=("home/node/door/status", json.dumps({"online": False})))
    try:
        assert fake.accepted and real.accepted
        fake.close(abruptly=True)
        real.close(abruptly=True)
        assert wait_for(lambda: "home/node/door/status" in watch.topics(), 5)
        time.sleep(0.5)
        assert "home/node/plant/status" not in watch.topics()  # the camera could not pretend that the plant board went offline
    finally:
        opened(broker, "door-board").publish("home/node/door/status", "", retain=True)


@pytest.mark.parametrize("wanted", ["home-server", "plant-board", ""])
def test_nobody_can_take_another_identitys_connection_by_using_its_client_id(broker, opened, wanted):
    server = opened(broker, "home-server", client_id="home-server")
    server.subscribe("home/sensor/fire")
    for user, password in (("camera-ai", None), ("home-server", "wrong"), (None, None)):
        opened(broker, user, password, client_id=wanted or "home-server")
    time.sleep(0.8)
    assert server.disconnected is None
    opened(broker, "plant-board").publish("home/sensor/fire", '{"flame": true}')
    assert wait_for(lambda: server.got, 2), "the server stopped receiving"


@pytest.mark.parametrize("v5", [True, False])
def test_a_saved_session_does_not_collect_messages_that_are_not_allowed(broker, opened, v5):
    camera = opened(broker, "camera-ai", clean=False, v5=v5, client_id="camera-ai")  # MQTT 3 needs a client id to keep a session
    camera.subscribe("home/#")
    camera.close()
    plant = opened(broker, "plant-board")
    plant.publish("home/sensor/fire", '{"flame": false}')
    again = opened(broker, "camera-ai", clean=False, v5=v5, client_id="camera-ai")
    time.sleep(0.8)
    assert again.accepted and again.got == []


# ---- TLS ------------------------------------------------------------------------------------------------------------


def test_tls_is_encrypted_and_checks_the_broker(broker, opened, tmp_path):
    assert opened(broker, "home-server").accepted
    assert "TLS" in broker.log()  # Mosquitto writes the TLS version of each TLS connection
    other = tmp_path / "other"
    other.mkdir()
    secure_broker.make_certificates(other, ["localhost"], ["127.0.0.1"])  # a certificate authority that is not ours
    assert not opened(broker, "home-server", ca=str(other / "ca.crt")).accepted
    plain_to_tls = opened(broker, "home-server", tls=False, port=broker.tls_port)
    assert not plain_to_tls.accepted
    tls_to_plain = opened(broker, "home-server", tls=True, port=broker.port)
    assert not tls_to_plain.accepted


def test_tls_checks_the_name_of_the_broker(tmp_path_factory, opened):
    named = Broker(tmp_path_factory.mktemp("named") / "setup", hostnames=("broker.example",), addresses=())
    try:
        assert not opened(named, "home-server", host="localhost").accepted  # the certificate is for broker.example only
        assert not opened(named, "home-server").accepted  # not for 127.0.0.1 either
        b, _ = bridge(named)
        try:
            time.sleep(4)
            assert not b.connected
        finally:
            b.stop()
        assert "as home-server" not in named.log()
    finally:
        named.stop()


# ---- the server's connection (backend/app/mqtt.py) ----------------------------------------------------------------------


def bridge(broker, *, user="home-server", password=None, tls=True, ca=None, port=None):
    settings = Settings(
        _env_file=None, mqtt_host="127.0.0.1", mqtt_port=port or (broker.tls_port if tls else broker.port), mqtt_tls=tls,
        mqtt_ca_file=ca or (broker.ca if tls else None), mqtt_username=user, mqtt_password=broker.logins.get(user, "") if password is None else password,
    )
    b = MqttBridge(settings)
    events = {"up": 0, "refused": [], "commands": []}
    b.on_connected = lambda: events.__setitem__("up", events["up"] + 1)
    b.on_refused_login = lambda reason: events["refused"].append(reason)
    b.on_refused_command = lambda topic: events["commands"].append(topic)
    b.start()
    return b, events


def test_the_server_logs_in_with_tls_and_its_own_identity(broker):
    b, events = bridge(broker)
    try:
        assert wait_for(lambda: b.connected and events["up"] == 1, 8)
        assert "as home-server" in broker.log()
        assert b.publish("home/actuator/fan/command", {"action": "on"}) and not wait_for(lambda: events["commands"], 1)
    finally:
        b.stop()


def test_a_refused_login_is_reported_and_tried_again_slowly(broker, caplog):
    before = broker.log().count("disconnected: not authorised")
    with caplog.at_level(logging.INFO, logger="home.mqtt"):
        b, events = bridge(broker, password="definitely wrong")
        try:
            assert wait_for(lambda: events["refused"], 8) and not b.connected and events["up"] == 0
            time.sleep(6)
        finally:
            b.stop()
    tries = broker.log().count("disconnected: not authorised") - before
    assert 1 <= tries <= 5, tries  # it waits longer each time, so it cannot flood the broker
    assert "Not authorized" in events["refused"][0] or "Bad user name" in events["refused"][0]
    assert "HOME_MQTT_PASSWORD" in caplog.text and "definitely wrong" not in caplog.text
    assert b.publish("home/actuator/fan/command", {"action": "on"}) is False


def test_a_command_the_broker_refuses_is_reported(broker):
    b, events = bridge(broker, user="camera-ai")  # the wrong identity for commands, as after a mistake in the rules
    try:
        assert wait_for(lambda: b.connected, 8)
        assert b.publish("home/actuator/buzzer/command", {"action": "off"}) is True  # handed to the broker...
        assert wait_for(lambda: events["commands"] == ["home/actuator/buzzer/command"], 3)  # ...which refused it
    finally:
        b.stop()


@pytest.mark.parametrize("problem", ["untrusted", "no certificate authority", "plain port"])
def test_the_server_never_connects_without_a_trusted_certificate_and_never_falls_back(broker, problem, tmp_path):
    ca, port = broker.ca, broker.tls_port
    if problem == "untrusted":
        secure_broker.make_certificates(tmp_path, ["localhost"], ["127.0.0.1"])
        ca = str(tmp_path / "ca.crt")
    elif problem == "no certificate authority":
        ca = None  # only the computer's own trusted authorities, which do not know this broker
    elif problem == "plain port":
        port = broker.port
    settings = Settings(_env_file=None, mqtt_host="127.0.0.1", mqtt_port=port, mqtt_tls=True, mqtt_ca_file=ca, mqtt_username="home-server",
                        mqtt_password=broker.logins["home-server"])
    log = broker.log()
    logins, plain = log.count("as home-server"), log.count(f"on port {broker.port}.")
    b = MqttBridge(settings)
    b.start()
    try:
        time.sleep(4)
        assert not b.connected
    finally:
        b.stop()
    log = broker.log()
    assert log.count("as home-server") == logins, "it logged in"
    if problem != "plain port":
        assert log.count(f"on port {broker.port}.") == plain, "it tried the port without TLS"


def test_tls_settings_that_cannot_work_stop_the_server_at_once(tmp_path):
    with pytest.raises(ValueError, match="HOME_MQTT_CA_FILE"):
        Settings(_env_file=None, mqtt_tls=True, mqtt_ca_file=str(tmp_path / "missing.crt"))
    with pytest.raises(ValueError, match="HOME_MQTT_USERNAME"):
        Settings(_env_file=None, env="production", api_token="x" * 40, mqtt_enabled=True)


def test_the_server_logs_in_again_after_the_broker_restarts(tmp_path_factory):
    b2 = Broker(tmp_path_factory.mktemp("restart") / "setup")
    br, events = bridge(b2)
    try:
        assert wait_for(lambda: br.connected, 8)
        b2.stop()
        assert wait_for(lambda: not br.connected, 10)
        b2.start()
        assert wait_for(lambda: br.connected and events["up"] == 2, 40)
    finally:
        br.stop()
        b2.stop()


def run_settings(test, text: str):
    """Starts the broker of `test` with these settings instead of its own, on new free ports."""
    test.stop()
    plain, tls = free_port(), free_port()
    folder = str(test.folder).replace("\\", "/")
    text = (text.replace("listener 1883", f"listener {plain} 127.0.0.1").replace("listener 8883", f"listener {tls} 127.0.0.1")
            .replace(f"listener {test.port} ", f"listener {plain} ").replace(f"listener {test.tls_port} ", f"listener {tls} ")
            .replace("/mosquitto/config/", f"{folder}/").replace("/mosquitto/certs/", f"{folder}/").replace("/mosquitto/data/", f"{folder}/"))
    (test.folder / "other.conf").write_text(text, encoding="utf-8")
    test.port, test.tls_port = plain, tls
    test.process = subprocess.Popen([str(MOSQUITTO), "-c", str(test.folder / "other.conf")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert wait_for(lambda: Broker._listening(tls) and Broker._listening(plain))


@pytest.mark.parametrize("which", ["development", "deployment"])
@pytest.mark.parametrize("client_id_rule", [True, False], ids=["as written", "without the client id rule"])
def test_the_broker_settings_refuse_anonymous_clients(tmp_path_factory, opened, which, client_id_rule):
    """mosquitto/mosquitto.conf is for Docker, so it is run here with this computer's paths and free ports.

    use_username_as_clientid also refuses a client with no username. Without it, allow_anonymous false must still do it.
    """
    test = Broker(tmp_path_factory.mktemp(which) / "setup")
    try:
        conf = Path(secure_broker.PROJECT) / "mosquitto" / "mosquitto.conf" if which == "deployment" else test.folder / "mosquitto.conf"
        text = conf.read_text(encoding="utf-8")
        if not client_id_rule:
            text = text.replace("use_username_as_clientid true", "")
        run_settings(test, text)
        for tls in (True, False):
            assert not opened(test, None, None, tls=tls).accepted, f"anonymous accepted (tls={tls})"
            assert not opened(test, "", "", tls=tls).accepted, f"an empty login accepted (tls={tls})"
        assert opened(test, "home-server").accepted and opened(test, "plant-board", tls=False).accepted
        assert opened(test, "plant-board").publish("home/actuator/buzzer/command") == "Not authorized"
    finally:
        test.stop()


# ---- the laptop programs in ai/ ---------------------------------------------------------------------------------------


def load(relative: str, name: str):
    """One file from ai/, loaded on its own. It only needs paho, so no AI model is loaded."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, Path(secure_broker.PROJECT) / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def login(monkeypatch, broker, user, password=None):
    monkeypatch.setenv("HOME_MQTT_USERNAME", user)
    monkeypatch.setenv("HOME_MQTT_PASSWORD", broker.logins.get(user, "") if password is None else password)
    monkeypatch.setenv("HOME_MQTT_TLS", "true")
    monkeypatch.setenv("HOME_MQTT_CA_FILE", broker.ca)


def test_the_camera_ai_logs_in_as_itself_and_can_only_send_camera_events(broker, opened, monkeypatch):
    login(monkeypatch, broker, "camera-ai")
    watch = watcher(opened, broker)
    publisher = load("ai/vision/publisher.py", "vision_publisher").EventPublisher("127.0.0.1", broker.tls_port)
    try:
        assert publisher.wait_until_connected(8)
        assert publisher.publish({"type": "person", "confidence": 0.9})
        assert wait_for(lambda: "home/camera/event" in watch.topics(), 3)
        publisher._client.publish("home/sensor/fire", json.dumps({"flame": False}), qos=1)  # its own connection, not allowed
        time.sleep(0.8)
        assert watch.topics() == {"home/camera/event"}
    finally:
        publisher.close()


def test_the_camera_program_with_a_wrong_password_cannot_log_in_and_the_password_is_never_logged(broker, monkeypatch, caplog):
    # Stage 3.1: faces are recognised by the one camera program (ai/vision), which logs in as camera-ai.
    login(monkeypatch, broker, "camera-ai", password="the old password")
    with caplog.at_level(logging.INFO):
        publisher = load("ai/vision/publisher.py", "camera_publisher_wrong").EventPublisher("127.0.0.1", broker.tls_port)
        try:
            assert not publisher.wait_until_connected(4)
            assert publisher.publish({"type": "face", "name": "x", "confidence": 0.9}) is False
        finally:
            publisher.close()
    assert "the old password" not in caplog.text and "HOME_MQTT_PASSWORD" in caplog.text


def test_jarvis_voice_hears_the_servers_alerts_and_nothing_else(broker, opened, monkeypatch):
    login(monkeypatch, broker, "jarvis-voice")
    spoken = []
    listener = load("ai/jarvis/alerts.py", "jarvis_alerts").AlertListener("127.0.0.1", broker.tls_port, spoken.append)
    try:
        assert wait_for(lambda: listener.client.is_connected(), 8)
        time.sleep(0.5)
        opened(broker, "camera-ai").publish("home/jarvis/say", json.dumps({"text": "Fake warning"}))
        opened(broker, "home-server").publish("home/jarvis/say", json.dumps({"text": "Possible fire: flame sensor triggered."}))
        assert wait_for(lambda: spoken, 4) and spoken == ["Possible fire: flame sensor triggered."]
    finally:
        listener.close()


# ---- the setup and the simulator --------------------------------------------------------------------------------------


def test_the_setup_gives_each_identity_its_own_password_and_keeps_only_hashes(broker):
    passwords = list(broker.logins.values())
    assert len(set(passwords)) == len(passwords) and all(len(p) >= 30 for p in passwords)
    lines = (broker.folder / "passwd").read_text(encoding="utf-8").splitlines()
    assert lines and all(line.split(":", 1)[1].startswith("$") for line in lines)
    assert not any(password in "\n".join(lines) for password in passwords)
    conf = (broker.folder / "mosquitto.conf").read_text(encoding="utf-8")
    assert "allow_anonymous false" in conf and "acl_file" in conf and conf.count("use_username_as_clientid true") == 2
    assert all(line.endswith("127.0.0.1") for line in conf.splitlines() if line.startswith("listener"))
    if sys.platform == "win32":  # only the current Windows user may open the folder
        rights = subprocess.run(["icacls", str(broker.folder)], capture_output=True, text=True).stdout
        lines = [line.replace(str(broker.folder), "").strip() for line in rights.splitlines() if ":(" in line]
        accounts = [line.split(":(")[0] for line in lines]
        assert len(accounts) == 1 and accounts[0].lower().endswith(os.environ["USERNAME"].lower()), rights


def test_a_setup_is_never_overwritten(broker):
    with pytest.raises(secure_broker.SetupError, match="already has files"):
        secure_broker.prepare(broker.folder)


def run_simulator(*args):
    sim = Path(secure_broker.PROJECT) / "simulator" / "sim.py"
    return subprocess.run([sys.executable, "-B", str(sim), *args], capture_output=True, text=True, timeout=60)


def test_the_simulator_logs_in_with_its_own_identities_and_never_without(broker, opened):
    watch = watcher(opened, broker)
    login = broker.folder / "simulator.json"
    done = run_simulator("scenario", "fire", "--login", str(login))
    assert done.returncode == 0 and "Sent scenario: fire" in done.stdout
    assert wait_for(lambda: "home/sim/scenario" in watch.topics(), 3)
    for args in (["--port", str(broker.port)], ["--login", str(login), "--port", str(broker.port)]):
        refused = run_simulator("scenario", "fire", *args)  # no login, or TLS settings sent to the port without TLS
        assert refused.returncode != 0, args
    out = done.stdout + done.stderr + refused.stdout + refused.stderr
    assert not any(password in out for password in broker.logins.values())
