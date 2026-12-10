from app.config import Settings
from app.house_tools import HouseTools
from app.rules import RuleEngine
from app.state import HomeState, MqttLink


def make(**overrides):
    settings = Settings(mold_hold_seconds=100, **overrides)
    state = HomeState(mqtt=MqttLink(connected=True))
    return state, RuleEngine(settings, state)


def check_mold(state, engine, now):
    """What the Hub does every second."""
    tools = HouseTools(state, engine.s, dict, lambda: now)
    damp_and_warm = tools.get_environment_status()["mold"]["damp_and_warm"]
    engine.check_mold(damp_and_warm, now)
    return damp_and_warm


def feed_env(state, engine, temp, hum, now):
    """What the Hub does with a climate message."""
    check_mold(state, engine, now)
    assert state.apply_env({"temp_c": temp, "humidity": hum}, now)
    return engine.on_env(check_mold(state, engine, now), now)


def test_mold_risk_only_after_the_hold_time():
    state, engine = make()
    assert feed_env(state, engine, 25, 80, 0) == []
    assert feed_env(state, engine, 25, 82, 50) == []
    alerts = feed_env(state, engine, 25, 81, 100)
    assert [a.type for a in alerts] == ["mold_risk"]
    assert alerts[0].severity == "warning" and alerts[0].speak
    assert state.mold_risk
    # no repeat alert while the risk continues
    assert feed_env(state, engine, 25, 85, 200) == []


def test_mold_timer_resets_when_air_gets_dry():
    state, engine = make()
    feed_env(state, engine, 25, 80, 0)
    feed_env(state, engine, 25, 50, 60)  # dry again: timer resets
    assert feed_env(state, engine, 25, 80, 70) == []
    assert feed_env(state, engine, 25, 80, 115) == []  # without this, the next one would be after a gap
    assert feed_env(state, engine, 25, 80, 160) == []  # only 90s since it restarted
    assert [a.type for a in feed_env(state, engine, 25, 80, 171)] == ["mold_risk"]


def test_mold_needs_warm_air_too():
    state, engine = make()
    feed_env(state, engine, 10, 90, 0)  # damp but cold
    assert feed_env(state, engine, 10, 90, 500) == []
    assert not state.mold_risk


def test_mold_never_fires_from_the_timer_without_new_readings():
    state, engine = make()
    feed_env(state, engine, 25, 80, 0)
    assert check_mold(state, engine, 50) is True and state.mold_since == 0  # the reading is still fresh
    assert check_mold(state, engine, 101) is None and state.mold_since is None and not state.mold_risk
    assert feed_env(state, engine, 25, 80, 102) == []  # one reading after the gap does not prove what happened in it


def test_mold_fires_while_new_readings_keep_arriving():
    state, engine = make()
    alerts = [feed_env(state, engine, 25, 80, now) for now in (0, 50, 101)]
    assert [[a.type for a in found] for found in alerts] == [[], [], ["mold_risk"]]


def test_mold_clear_message_when_it_ends():
    state, engine = make()
    for now in (0, 50, 101):
        feed_env(state, engine, 25, 80, now)
    assert state.mold_risk
    alerts = feed_env(state, engine, 25, 40, 150)
    assert [a.severity for a in alerts] == ["info"]
    assert not state.mold_risk


def test_dry_plant_alert_has_a_cooldown():
    state, engine = make()
    state.apply_soil({"plants": [{"id": 1, "moisture_pct": 10}, {"id": 2, "moisture_pct": 60}]}, 0)
    first = engine.on_soil(0)
    assert [a.data["plant"] for a in first] == [1]
    assert engine.on_soil(10) == []
    # Stage 2.5 fix: still dry 400 s later is the SAME dry spell, so no new warning (before: one every 5 minutes, which
    # piled up to 69 open warnings with the simulator). Only after the plant recovered does a new spell warn again.
    assert engine.on_soil(400) == []
    state.apply_soil({"plants": [{"id": 1, "moisture_pct": 50}]}, 410)
    assert engine.on_soil(410) == []
    state.apply_soil({"plants": [{"id": 1, "moisture_pct": 10}]}, 800)
    assert len(engine.on_soil(800)) == 1


def test_fire_from_flame_sensor_and_from_gas():
    state, engine = make()
    state.apply_fire({"flame": True, "gas_level": 5}, 0)
    assert engine.on_fire_sensor(0)[0].severity == "critical"
    state2, engine2 = make()
    state2.apply_fire({"flame": False, "gas_level": 95}, 0)
    assert engine2.on_fire_sensor(0)[0].type == "fire"
    state3, engine3 = make()
    state3.apply_fire({"flame": False, "gas_level": 10}, 0)
    assert engine3.on_fire_sensor(0) == []


def test_unknown_person_is_an_intrusion_only_when_armed():
    state, engine = make()
    event = {"type": "person", "confidence": 0.9}
    assert engine.on_camera(event, 0)[0].type == "unknown_person"
    state.armed = True
    assert engine.on_camera(event, 100)[0].type == "intrusion"


def test_known_person_is_marked_present_and_gives_no_alert():
    state, engine = make()
    state.armed = True
    assert engine.on_camera({"type": "person", "confidence": 0.95, "name": "sara"}, 5) == []
    assert "sara" in state.people


def test_low_confidence_detections_are_ignored():
    state, engine = make()
    state.armed = True
    assert engine.on_camera({"type": "person", "confidence": 0.2}, 0) == []
    assert engine.on_camera({"type": "fire", "confidence": 0.3}, 0) == []


def test_camera_fire_is_critical():
    state, engine = make()
    alerts = engine.on_camera({"type": "smoke", "confidence": 0.8}, 0)
    assert alerts[0].type == "fire" and alerts[0].severity == "critical"


def test_three_failed_unlocks_raise_an_alert():
    state, engine = make()
    fail = {"method": "keypad", "success": False}
    assert engine.on_access(fail, 0) == []
    assert engine.on_access(fail, 10) == []
    assert engine.on_access(fail, 20)[0].type == "door_failed_attempts"


def test_old_failures_do_not_count():
    state, engine = make()
    fail = {"method": "keypad", "success": False}
    engine.on_access(fail, 0)
    engine.on_access(fail, 10)
    assert engine.on_access(fail, 200) == []


def test_good_unlock_resets_failures_and_marks_user_present():
    state, engine = make()
    fail = {"method": "keypad", "success": False}
    engine.on_access(fail, 0)
    engine.on_access(fail, 1)
    engine.on_access({"method": "fingerprint", "user": "arqam", "success": True}, 2)
    assert engine.on_access(fail, 3) == []
    assert "arqam" in state.people


def test_offline_board_alert():
    state, engine = make()
    assert engine.on_node("plant", False, 0)[0].type == "node_offline"
    assert engine.on_node("plant", True, 1) == []


def test_state_rejects_nonsense_readings():
    state = HomeState()
    for bad in ({"humidity": 140}, {"temp_c": "hot"}, {"temp_c": float("nan")}, {"temp_c": True}):
        assert not state.apply_env(bad, 0)
    assert state.env == {}
    # A valid value beside a bad one is used, but the bad one never is.
    assert state.apply_env({"temp_c": 24, "humidity": 140}, 0) and state.env == {"temp_c": 24, "ts": 0}
    for bad in ("hot", float("nan"), True):
        state.env = {}
        assert state.apply_env({"temp_c": bad, "humidity": 50}, 0) and state.env == {"humidity": 50, "ts": 0}
    assert not state.apply_soil({"plants": "oops"}, 0)
    assert state.apply_env({"temp_c": 24, "humidity": 50}, 0)


def test_unknown_face_is_an_intruder_when_armed():
    state, engine = make()
    state.armed = True
    alerts = engine.on_camera({"type": "face", "confidence": 0.9}, 0)
    assert alerts and alerts[0].type == "intrusion"


def test_known_face_is_never_an_alert_and_is_marked_home():
    state, engine = make()
    state.armed = True
    assert engine.on_camera({"type": "face", "confidence": 0.9, "name": "sara"}, 0) == []
    assert "sara" in state.people


def test_unnamed_person_right_after_a_known_person_is_the_same_person():
    state, engine = make()
    state.armed = True
    engine.on_camera({"type": "face", "confidence": 0.9, "name": "sara"}, 100)
    assert engine.on_camera({"type": "person", "confidence": 0.9}, 105) == []
    # a long time later the same kind of sighting counts again
    assert engine.on_camera({"type": "person", "confidence": 0.9}, 200)[0].type == "intrusion"


def test_a_known_person_never_hides_an_unknown_one_seen_by_the_one_camera_program():
    # Stage 3.1: the one camera program tells the people in a picture apart, and gives each one their own visit. Its
    # unnamed person next to Sara is somebody else: an intruder while armed, not "probably Sara".
    state, engine = make()
    state.armed = True
    engine.on_camera({"type": "face", "confidence": 0.9, "name": "sara", "visit": "v100-1", "people": 2}, 100)
    alerts = engine.on_camera({"type": "person", "confidence": 0.8, "visit": "v100-2", "people": 2}, 101)
    assert alerts and alerts[0].type == "intrusion"
    # the old programs, without visits, keep the old rule
    state2, engine2 = make()
    state2.armed = True
    engine2.on_camera({"type": "face", "confidence": 0.9, "name": "sara"}, 100)
    assert engine2.on_camera({"type": "person", "confidence": 0.8}, 101) == []


def test_unknown_face_still_counts_even_just_after_a_known_person():
    state, engine = make()
    state.armed = True
    engine.on_camera({"type": "face", "confidence": 0.9, "name": "sara"}, 100)
    assert engine.on_camera({"type": "face", "confidence": 0.9}, 102)[0].type == "intrusion"
