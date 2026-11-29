"""Soil history: only readings a plant really sent may be saved.

These tests send messages through the real Hub into a real (in-memory) database. Only the clock is fake.
"""
import asyncio
import json

import pytest

from app.config import Settings
from app.db import Database
from app.hub import Hub

START = 1000.0


class House:
    """A Hub with a clock the test controls. No broker and no files."""

    def __init__(self, interval: float = 10.0):
        self.time = START
        settings = Settings(_env_file=None, reading_store_interval=interval)
        self.hub = Hub(settings, Database(":memory:"), lambda *a, **k: True, clock=lambda: self.time)

    def send_soil(self, at: float, body) -> None:
        """Deliver one home/plant/soil message, `at` seconds after the start."""
        self.time = START + at
        asyncio.run(self.hub.handle_message("home/plant/soil", json.dumps(body).encode()))

    def saved(self, plant: int) -> list[tuple[float, float]]:
        """The saved history of one plant as (seconds after the start, moisture)."""
        return [(r["ts"] - START, r["value"]) for r in self.hub.db.readings(f"soil_{plant}", 100)]

    def live(self) -> dict[int, float]:
        """The newest known value of each plant, as the app shows it."""
        return {p["id"]: p["moisture_pct"] for p in self.hub.snapshot()["soil"]}


def soil(**plants) -> dict:
    """soil(p1=50, p2=18) is a message from plants 1 and 2."""
    return {"plants": [{"id": int(name[1:]), "moisture_pct": value} for name, value in plants.items()]}


def test_a_plant_that_stops_reporting_gets_no_new_history():
    house = House()
    house.send_soil(0, soil(p1=50, p2=18))
    house.send_soil(20, soil(p1=49))
    house.send_soil(40, soil(p1=48))
    assert house.saved(1) == [(0, 50), (20, 49), (40, 48)]
    assert house.saved(2) == [(0, 18)]


def test_a_returning_plant_is_saved_again():
    house = House()
    house.send_soil(0, soil(p1=50, p2=18))
    house.send_soil(20, soil(p1=49))
    house.send_soil(60, soil(p1=48, p2=30))
    assert house.saved(2) == [(0, 18), (60, 30)]
    assert house.live() == {1: 48, 2: 30}


def test_a_silent_spell_does_not_delay_the_first_real_reading():
    # Saving an old value used to restart the plant's timer, so the real reading at 25 s was lost.
    house = House()
    house.send_soil(0, soil(p1=50, p2=18))
    house.send_soil(20, soil(p1=49))
    house.send_soil(25, soil(p2=30))
    assert house.saved(2) == [(0, 18), (25, 30)]


def test_a_silent_plant_is_not_saved_even_at_the_same_clock_time():
    # With no storage interval, two messages can share one clock time. Only the message says who reported.
    house = House(interval=0)
    house.send_soil(0, soil(p1=50, p2=18))
    house.send_soil(0, soil(p1=49))
    assert house.saved(2) == [(0, 18)]


def test_both_plants_reporting_are_both_saved():
    house = House()
    house.send_soil(0, soil(p1=50, p2=40))
    house.send_soil(10, soil(p1=49, p2=39))
    assert house.saved(1) == [(0, 50), (10, 49)]
    assert house.saved(2) == [(0, 40), (10, 39)]


def test_the_configured_storage_interval_is_respected():
    house = House(interval=30)
    for at, value in ((0, 50), (20, 49), (29, 48), (30, 47)):
        house.send_soil(at, soil(p1=value))
    assert house.saved(1) == [(0, 50), (30, 47)]
    assert house.live() == {1: 47}


def test_each_plant_has_its_own_storage_interval():
    house = House()
    house.send_soil(0, soil(p1=50))
    house.send_soil(5, soil(p2=40))
    house.send_soil(10, soil(p1=49, p2=39))  # 10 s since plant 1 was saved, only 5 s for plant 2
    house.send_soil(15, soil(p1=48, p2=38))  # now only plant 2 is due
    assert house.saved(1) == [(0, 50), (10, 49)]
    assert house.saved(2) == [(5, 40), (15, 38)]


def test_a_new_reading_with_the_same_value_is_still_saved():
    house = House()
    for at in (0, 10, 20):
        house.send_soil(at, soil(p1=40))
    assert house.saved(1) == [(0, 40), (10, 40), (20, 40)]


@pytest.mark.parametrize(
    "bad_entry",
    [
        {"id": 2, "moisture_pct": -1},
        {"id": 2, "moisture_pct": 100.1},
        {"id": 2, "moisture_pct": "wet"},
        {"id": 2, "moisture_pct": True},
        {"id": 2, "moisture_pct": None},
        {"id": 2, "moisture_pct": float("nan")},
        {"id": 2},
        {"moisture_pct": 60},
        {"id": "2", "moisture_pct": 60},
        "not an object",
    ],
)
def test_a_bad_entry_is_not_saved_but_a_good_one_beside_it_is(bad_entry):
    house = House()
    house.send_soil(0, soil(p1=50, p2=18))
    house.send_soil(20, {"plants": [{"id": 1, "moisture_pct": 49}, bad_entry]})
    assert house.saved(1) == [(0, 50), (20, 49)]
    assert house.saved(2) == [(0, 18)]
    assert house.live() == {1: 49, 2: 18}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"plants": []},
        {"plants": None},
        {"plants": "oops"},
        {"plants": [{}]},
        {"plants": [{"id": 2}]},
        {"plants": [{"moisture_pct": 60}]},
        {"plants": [{"id": 2, "moisture_pct": 101}]},
    ],
)
def test_a_message_with_no_valid_reading_changes_nothing(body):
    house = House()
    house.send_soil(0, soil(p1=50, p2=18))
    house.send_soil(20, body)
    assert house.saved(1) == [(0, 50)]
    assert house.saved(2) == [(0, 18)]
    assert house.live() == {1: 50, 2: 18}
