"""The plant board: real firmware logic (plant_core.cpp) driven by a physical model. Virtual clock, no broker needed."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hardware"))
plant_sim = pytest.importorskip("plant_sim")


def board(seed=7):
    return plant_sim.PlantBoard(None, seed=seed)


def messages(b, topic):
    return [json.loads(p) for t, p, _ in b.sent if t == topic]


def last(b, topic):
    m = messages(b, topic)
    return m[-1] if m else None


def test_boot_reports_online_and_every_switch_off_retained():
    b = board()
    kinds = {t: r for t, p, r in b.sent}
    assert kinds["home/node/plant/status"] == 1
    for name in ("light", "growlight", "pump", "fan", "humidifier"):
        assert kinds[f"home/actuator/{name}/state"] == 1
        assert last(b, f"home/actuator/{name}/state") == {"on": False}


def test_readings_are_close_to_the_truth_and_in_range():
    b = board()
    b.advance(30)
    env, soil = last(b, "home/env/bathroom"), last(b, "home/plant/soil")
    assert abs(env["temp_c"] - b.room.temp) < 0.6
    assert abs(env["humidity"] - b.room.humidity) < 2.0
    assert 0 <= env["iaq"] <= 100 and 950 < env["pressure_hpa"] < 1050
    for plant, truth in zip(soil["plants"], b.room.soil):
        assert abs(plant["moisture_pct"] - truth) < 8  # typical calibration error, see docs/SIMULATION.md


def test_no_gas_value_while_the_mq2_warms_up():
    b = board()
    b.advance(15)
    assert all("gas_level" not in m for m in messages(b, "home/sensor/fire"))
    b.advance(20)
    assert "gas_level" in last(b, "home/sensor/fire")


def test_intervals_are_within_the_contract():
    b = board()
    b.advance(62)
    assert 10 <= len(messages(b, "home/env/bathroom")) <= 13       # every 5 s
    assert 10 <= len(messages(b, "home/plant/soil")) <= 13
    assert 28 <= len(messages(b, "home/sensor/fire")) <= 33        # every 2 s


def test_flame_is_reported_at_once_and_cleared_later():
    b = board()
    b.advance(25)
    b.inject("fire")
    b.advance(1.0)
    assert last(b, "home/sensor/fire")["flame"] is True  # the flame is reported within a second
    b.advance(15)                                         # the smoke takes longer to reach the MQ-2
    assert last(b, "home/sensor/fire")["gas_level"] > 30
    b.inject("fire_out")
    b.advance(25)
    assert last(b, "home/sensor/fire")["flame"] is False


def test_one_flicker_is_not_a_fire():
    b = board()
    b.advance(25)
    for _ in range(300):
        b.room.flame = False
        b.advance(0.1)
    assert all(m["flame"] is False for m in messages(b, "home/sensor/fire"))


def test_two_claps_toggle_the_light_and_one_does_not():
    b = board()
    b.advance(5)
    b.inject("single_clap")
    b.advance(3)
    assert last(b, "home/actuator/light/state") == {"on": False}
    b.inject("clap")
    b.advance(3)
    assert last(b, "home/actuator/light/state") == {"on": True}
    assert b.outputs.light == 1
    b.advance(2)
    b.inject("clap")
    b.advance(3)
    assert last(b, "home/actuator/light/state") == {"on": False}


def test_the_pump_always_stops_by_itself():
    b = board()
    b.advance(5)
    b.command("home/actuator/pump/command", '{"action": "on"}')
    assert last(b, "home/actuator/pump/state") == {"on": True}
    b.advance(9)
    assert b.outputs.pump == 1
    b.advance(2)
    assert b.outputs.pump == 0
    assert last(b, "home/actuator/pump/state") == {"on": False}


def test_the_pump_limit_is_30_seconds_even_if_asked_for_more():
    b = board()
    b.command("home/actuator/pump/command", '{"action": "on", "seconds": 600}')
    b.advance(29)
    assert b.outputs.pump == 1
    b.advance(2)
    assert b.outputs.pump == 0


def test_the_pump_waters_plant_one_and_the_reading_follows():
    b = board()
    b.advance(10)
    before = last(b, "home/plant/soil")["plants"][0]["moisture_pct"]
    b.command("home/actuator/pump/command", '{"action": "on", "seconds": 10}')
    b.advance(20)
    after = last(b, "home/plant/soil")["plants"][0]["moisture_pct"]
    assert after >= before + 5


def test_humidifier_raises_humidity_and_the_fan_lowers_it():
    b = board()
    b.advance(5)
    b.command("home/actuator/humidifier/command", '{"action": "on"}')
    b.advance(120)
    high = last(b, "home/env/bathroom")["humidity"]
    assert high > 70
    b.command("home/actuator/humidifier/command", '{"action": "off"}')
    b.command("home/actuator/fan/command", '{"action": "on"}')
    b.advance(120)
    assert last(b, "home/env/bathroom")["humidity"] < high - 15


@pytest.mark.parametrize("seed", range(5))
def test_the_e2e_mold_wait_covers_the_sensor_delay_and_one_reading(seed):
    """e2e_check.py waits the server's hold plus MOLD_MARGIN for the mold warning, after the same two steps as here. The
    hold starts at the first reading of 70 % or more and the warning can only come with a later reading, so the margin must
    cover: the sensor reaching 70 %, one reading interval (5 s) and one poll of the check (2 s). A wait of only the hold
    failed every time with the real 120 s hold."""
    e2e = pytest.importorskip("e2e_check")
    b = board(seed)
    b.advance(30)
    b.inject("humidity", 66)
    b.command("home/actuator/humidifier/command", '{"action": "on"}')
    t0, seen, first = b.clock(), len(messages(b, "home/env/bathroom")), None
    while first is None and b.clock() - t0 < 60:
        b.advance(0.1)
        new = messages(b, "home/env/bathroom")[seen:]
        seen += len(new)
        if any(m["humidity"] >= 70 for m in new):
            first = b.clock() - t0
    assert first is not None
    assert first + 5 + 2 <= e2e.MOLD_MARGIN, f"first reading of 70 % or more after {first:.1f} s"


def test_a_dead_bme680_sends_no_environment_message():
    b = board()
    b.advance(12)
    n = len(messages(b, "home/env/bathroom"))
    b.inject("bme_dead")
    b.advance(30)
    assert len(messages(b, "home/env/bathroom")) == n  # nothing made up


def test_an_unplugged_soil_sensor_is_left_out_not_zero():
    b = board()
    b.advance(8)
    b.inject("soil2_unplugged")
    b.advance(12)
    ids = [p["id"] for p in last(b, "home/plant/soil")["plants"]]
    assert ids == [1]


@pytest.mark.parametrize("topic,payload", [
    ("home/actuator/pump/command", "not json"),
    ("home/actuator/pump/command", '{"action": "explode"}'),
    ("home/actuator/pump/command", '{"action": "on", "seconds": "x"}'),
    ("home/actuator/pump/command", '{"action": "on", "seconds": -5}'),
    ("home/actuator/buzzer/command", '{"action": "on"}'),
    ("home/actuator/heater/command", '{"action": "on"}'),
    ("home/actuator/../command", '{"action": "on"}'),
    ("home/door/command", '{"action": "unlock"}'),
    ("home/actuator/pump/command", "{" * 500),
])
def test_bad_or_foreign_commands_do_nothing_harmful(topic, payload):
    b = board()
    b.advance(1)
    b.command(topic, payload)
    b.advance(1)
    assert b.outputs.humidifier == 0 and b.outputs.fan == 0 and b.outputs.light == 0
    if "pump" not in topic or "seconds" not in payload:
        assert b.outputs.pump == 0
    else:
        b.advance(31)
        assert b.outputs.pump == 0  # whatever it did, it ended


def test_board_only_publishes_topics_the_acl_allows():
    acl = (Path(__file__).resolve().parents[2] / "mosquitto" / "acl").read_text(encoding="utf-8")
    block = acl.split("user plant-board")[1].split("\nuser ")[0]
    allowed = {line.split()[2] for line in block.splitlines() if line.startswith("topic write")}
    b = board()
    b.advance(30)
    b.command("home/actuator/pump/command", '{"action": "on"}')
    b.inject("clap")
    b.inject("fire")
    b.advance(10)
    assert {t for t, _, _ in b.sent} <= allowed
