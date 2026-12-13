"""The door access log: every unlock is saved once, and only when the door board reports it.

The door board reports every unlock on home/door/access: fingerprint, keypad, and "app" when it carries out an unlock
command from the server (firmware/door-node/door_core.cpp). The server used to save an app unlock as successful when it
SENT the command, and then saved the board's report too: each app unlock was in the log twice, and a command that never
reached the door was still saved as a successful unlock.
"""
import asyncio

import pytest

from app import jarvis
from app.hub import CommandFailed
from app.models import DoorCommand
from house import House

ACCESS = "home/door/access"


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture()
def house(loop):
    return House(loop).with_everything()


def log(house):
    return [(row["method"], row["user"], row["success"]) for row in house.db.access_log(50)]


def board_carries_out_the_unlock(house):
    """What the door board sends after it has unlocked the door for a command from the server."""
    house.message(ACCESS, {"method": "app", "success": True})


def test_an_app_unlock_is_saved_once_when_the_door_board_reports_it(house):
    house.hub.set_door(DoorCommand(action="unlock"))
    assert house.sent("home/door/command") == [{"action": "unlock", "seconds": 5.0}]
    assert log(house) == []  # sent is not done: nothing is saved until the door reports it
    board_carries_out_the_unlock(house)
    assert log(house) == [("app", None, True)]


def test_an_unlock_that_never_reaches_the_door_is_not_saved_as_access(house):
    house.hub.set_door(DoorCommand(action="unlock"))  # the board is offline, or the command is lost
    house.now += 3600
    assert log(house) == []
    house.reachable = False  # the broker is down
    with pytest.raises(CommandFailed):
        house.hub.set_door(DoorCommand(action="unlock"))
    assert log(house) == []


def test_two_app_unlocks_are_two_rows(house):
    for _ in range(2):
        house.hub.set_door(DoorCommand(action="unlock"))
        board_carries_out_the_unlock(house)
    assert log(house) == [("app", None, True)] * 2


def test_fingerprint_keypad_and_failed_attempts_are_still_saved(house):
    house.message(ACCESS, {"method": "fingerprint", "user": "sara", "success": True})
    house.message(ACCESS, {"method": "keypad", "success": True})
    house.message(ACCESS, {"method": "keypad", "success": False})
    house.message(ACCESS, {"method": "fingerprint", "success": False})
    assert log(house) == [("fingerprint", None, False), ("keypad", None, False), ("keypad", None, True), ("fingerprint", "sara", True)]


def test_locking_is_never_saved_as_access(house):
    house.hub.set_door(DoorCommand(action="lock"))
    assert log(house) == []


def test_jarvis_counts_one_app_unlock_as_one(house):
    house.hub.set_door(DoorCommand(action="unlock"))
    board_carries_out_the_unlock(house)
    house.message(ACCESS, {"method": "fingerprint", "user": "sara", "success": True})
    reply = house.loop.run_until_complete(jarvis.run(house.hub, "How many door access events were there in the last hour?"))
    assert reply.text.startswith("2 successful door access events"), reply.text
