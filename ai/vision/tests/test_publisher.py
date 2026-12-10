import pytest

from publisher import valid_event


@pytest.mark.parametrize("event", [
    {"type": "person", "confidence": 0.9},
    {"type": "face", "confidence": 0.81, "name": "sara", "visit": "v1733-1", "people": 2},
    {"type": "face", "confidence": 0.93, "visit": "v1733-2", "people": 1, "snapshot": "2026-12-10T10-00-00_v1733-2.jpg"},
    {"type": "fire", "confidence": 0.7},
])
def test_contract_events_are_sent(event):
    assert valid_event(event)


@pytest.mark.parametrize("event", [
    {"type": "person"},  # no confidence
    {"type": "intruder", "confidence": 0.9},
    {"type": "person", "confidence": 1.5},
    {"type": "person", "confidence": float("nan")},
    {"type": "person", "confidence": True},
    {"type": "person", "confidence": 0.9, "name": "sara"},  # a name only from a recognised face
    {"type": "face", "confidence": 0.9, "name": "Sara Khan"},
    {"type": "face", "confidence": 0.9, "name": ""},
    {"type": "face", "confidence": 0.9, "visit": "../x"},
    {"type": "face", "confidence": 0.9, "people": -1},
    {"type": "face", "confidence": 0.9, "snapshot": "..\\..\\secret.jpg"},
    {"type": "face", "confidence": 0.9, "unlock": True},  # nothing outside the contract
    "not an event",
])
def test_anything_else_is_never_sent(event):
    assert not valid_event(event)
