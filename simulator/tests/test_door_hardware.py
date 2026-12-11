"""The door board: real firmware logic (door_core.cpp) with a simulated keypad, R307 fingerprint sensor, relay lock and buzzer."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hardware"))
door_sim = pytest.importorskip("door_sim")
PIN = "482916"


def board(seed=3):
    return door_sim.DoorBoard(None, pin=PIN, seed=seed)


def msgs(b, topic):
    return [json.loads(p) for t, p, _ in b.sent if t == topic]


def test_boot_is_locked_and_reports_state_retained():
    b = board()
    assert b.out.relay_on == 0 and b.parts.lock_open is False
    kinds = {t: r for t, p, r in b.sent}
    assert kinds["home/door/state"] == 1 and kinds["home/node/door/status"] == 1
    assert msgs(b, "home/door/state")[-1] == {"locked": True}


def test_right_pin_opens_the_door_and_it_relocks_by_itself():
    b = board()
    b.type_keys(PIN + "#")
    b.advance(5)
    assert b.parts.lock_open and msgs(b, "home/door/state")[-1] == {"locked": False}
    assert msgs(b, "home/door/access")[-1] == {"method": "keypad", "success": True}  # no user for a PIN
    b.advance(6)
    assert not b.parts.lock_open and msgs(b, "home/door/state")[-1] == {"locked": True}


def test_wrong_pin_stays_locked_and_is_reported():
    b = board()
    b.type_keys("111111#")
    b.advance(5)
    assert not b.parts.lock_open
    assert msgs(b, "home/door/access")[-1] == {"method": "keypad", "success": False}
    assert b.parts.beep_log, "a wrong PIN beeps"


def test_a_pin_that_is_only_a_prefix_or_too_long_does_not_open():
    for typed in (PIN[:-1] + "#", PIN + "0#", "#"):
        b = board()
        b.type_keys(typed)
        b.advance(6)
        assert not b.parts.lock_open


def test_star_clears_the_typing():
    b = board()
    b.type_keys("123*" + PIN + "#")
    b.advance(8)
    assert b.parts.lock_open


def test_half_typed_pin_is_forgotten_after_10_seconds():
    b = board()
    b.type_keys(PIN[:3])
    b.advance(2)
    assert b.out.pin_len == 3
    b.advance(11)
    assert b.out.pin_len == 0


def test_five_wrong_pins_lock_the_keypad_for_30_seconds_even_for_the_right_pin():
    b = board()
    for _ in range(5):
        b.type_keys("000000#")
        b.advance(4)
    assert b.out.locked_out
    b.type_keys(PIN + "#")
    b.advance(6)
    assert not b.parts.lock_open
    b.advance(30)
    assert not b.out.locked_out
    b.type_keys(PIN + "#")
    b.advance(5)
    assert b.parts.lock_open


def test_enrolled_finger_opens_and_names_the_user():
    b = board(seed=11)
    for _ in range(4):  # the sensor rejects an enrolled finger about 3 times in 100; a person simply tries again
        b.put_finger(1)
        b.advance(3)
        if b.parts.lock_open:
            break
    assert b.parts.lock_open
    ok = [m for m in msgs(b, "home/door/access") if m["success"]]
    assert ok[-1] == {"method": "fingerprint", "user": "sara", "success": True}


def test_unknown_finger_is_refused_and_reported_without_a_name():
    b = board()
    b.put_finger(None)
    b.advance(3)
    assert not b.parts.lock_open
    assert msgs(b, "home/door/access")[-1] == {"method": "fingerprint", "success": False}


def test_app_unlock_follows_the_contract_and_relocks():
    b = board()
    b.command("home/door/command", '{"action": "unlock", "seconds": 8}')
    b.advance(1)
    assert b.parts.lock_open
    assert msgs(b, "home/door/access")[-1] == {"method": "app", "success": True}
    b.advance(6)
    assert b.parts.lock_open
    b.advance(2)
    assert not b.parts.lock_open


@pytest.mark.parametrize("asked,expected_open_for", [(600, 30), (None, 5)])
def test_unlock_time_is_capped_at_30_and_defaults_to_5(asked, expected_open_for):
    b = board()
    body = '{"action": "unlock"}' if asked is None else json.dumps({"action": "unlock", "seconds": asked})
    b.command("home/door/command", body)
    b.advance(expected_open_for - 1)
    assert b.parts.lock_open
    b.advance(2)
    assert not b.parts.lock_open


def test_app_can_lock_at_once_and_the_app_works_during_a_keypad_lockout():
    b = board()
    for _ in range(5):
        b.type_keys("000000#")
        b.advance(4)
    assert b.out.locked_out
    b.command("home/door/command", '{"action": "unlock", "seconds": 5}')
    b.advance(1)
    assert b.parts.lock_open
    b.command("home/door/command", '{"action": "lock"}')
    b.advance(0.5)
    assert not b.parts.lock_open


def test_the_relay_and_lock_take_a_few_milliseconds_not_zero():
    b = board()
    b.command("home/door/command", '{"action": "unlock"}')
    b.advance(0.02)
    assert b.out.relay_on == 1 and not b.parts.lock_open
    b.advance(0.2)
    assert b.parts.lock_open


def test_buzzer_alarm_from_the_server_has_a_limit_and_reports_its_state():
    b = board()
    b.command("home/actuator/buzzer/command", '{"action": "on", "seconds": 5}')
    b.advance(1)
    assert b.out.buzzer_on == 1 and msgs(b, "home/actuator/buzzer/state")[-1] == {"on": True}
    b.advance(5)
    assert b.out.buzzer_on == 0 and msgs(b, "home/actuator/buzzer/state")[-1] == {"on": False}
    b.command("home/actuator/buzzer/command", '{"action": "on"}')
    b.advance(599)
    assert b.out.buzzer_on == 1
    b.advance(2)
    assert b.out.buzzer_on == 0


def test_armed_message_is_understood():
    b = board()
    b.command("home/security/armed", '{"armed": false}')
    b.advance(0.1)
    assert b.out.armed == 0
    b.command("home/security/armed", '{"armed": true}')
    b.advance(0.1)
    assert b.out.armed == 1


def test_a_dead_keypad_cannot_open_the_door_and_the_fingerprint_still_works():
    b = board(seed=5)
    b.inject("keypad_dead")
    b.type_keys(PIN + "#")
    b.advance(8)
    assert not b.parts.lock_open
    for _ in range(4):
        b.put_finger(2)
        b.advance(3)
        if b.parts.lock_open:
            break
    assert b.parts.lock_open


@pytest.mark.parametrize("topic,payload", [
    ("home/door/command", "garbage"), ("home/door/command", '{"action": "open sesame"}'),
    ("home/door/command", '{"action": "unlock", "seconds": "x"}'), ("home/door/command", "{" * 400),
    ("home/actuator/pump/command", '{"action": "on"}'), ("home/door/state", '{"locked": false}'),
])
def test_bad_or_foreign_messages_never_unlock_beyond_the_default(topic, payload):
    b = board()
    b.command(topic, payload)
    b.advance(32)
    assert not b.parts.lock_open


def test_only_topics_the_acl_allows_are_published():
    acl = (Path(__file__).resolve().parents[2] / "mosquitto" / "acl").read_text(encoding="utf-8")
    block = acl.split("user door-board")[1].split("\nuser ")[0]
    allowed = {ln.split()[2] for ln in block.splitlines() if ln.startswith("topic write")}
    b = board()
    b.type_keys(PIN + "#")
    b.command("home/door/command", '{"action": "unlock"}')
    b.command("home/actuator/buzzer/command", '{"action": "on", "seconds": 2}')
    b.put_finger(None)
    b.advance(15)
    assert {t for t, _, _ in b.sent} <= allowed
