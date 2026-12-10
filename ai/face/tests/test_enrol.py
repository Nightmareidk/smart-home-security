"""Enrolment checks, with a stand-in face engine and made-up face numbers: no real person's face is used."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import enrol  # noqa: E402
from store import FaceStore  # noqa: E402


def face(seed: int, near=None, noise: float = 0.15) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = rng.normal(size=128) if near is None else near + noise * np.linalg.norm(near) / np.sqrt(128) * rng.normal(size=128)
    return base.astype(np.float32)


def row(size=120, score=0.95):
    return np.array([10, 10, size, size] + [0] * 10 + [score], dtype=np.float32)


class Engine:
    def __init__(self, rows, sharp=100.0):
        self.rows, self.sharp = rows, sharp

    def detect(self, frame):
        return np.array(self.rows, dtype=np.float32).reshape(-1, 15)

    def sharpness(self, frame, r):
        return self.sharp


@pytest.mark.parametrize("rows, sharp, why", [
    ([], 100, "exactly one face, found 0"),
    ([row(), row()], 100, "exactly one face, found 2"),
    ([row(size=50)], 100, "too small"),
    ([row(score=0.7)], 100, "not clear enough"),
    ([row()], 5, "blurred"),
])
def test_bad_enrolment_pictures_are_refused(rows, sharp, why):
    got, reason = enrol.check_face(Engine(rows, sharp), np.zeros((240, 320, 3), np.uint8))
    assert got is None and why in reason


def test_a_good_picture_is_accepted():
    got, reason = enrol.check_face(Engine([row()]), np.zeros((240, 320, 3), np.uint8))
    assert got is not None and reason == "ok"


def test_enrolment_needs_three_samples_of_one_person(tmp_path):
    store = FaceStore(tmp_path / "people.json")
    sara = face(1)
    with pytest.raises(SystemExit):
        enrol.enrol(store, "sara", "CF-1", [face(2, sara), face(3, sara)])
    # a photo of somebody else among them is left out; with only two left, nothing is saved
    with pytest.raises(SystemExit):
        enrol.enrol(store, "sara", "CF-1", [face(2, sara), face(3, sara), face(99), face(98)])
    assert store.names() == []
    enrol.enrol(store, "sara", "CF-1", [face(s, sara) for s in range(2, 6)] + [face(99)])
    assert store.names() == ["sara"] and store.info("sara")["samples"] == 4


def test_one_person_cannot_be_enrolled_under_two_names(tmp_path):
    store = FaceStore(tmp_path / "people.json")
    sara = face(1)
    enrol.enrol(store, "sara", "CF-1", [face(s, sara) for s in range(2, 6)])
    with pytest.raises(SystemExit, match="already enrolled as sara"):
        enrol.enrol(store, "sara2", "CF-9", [face(s, sara) for s in range(6, 10)])
    enrol.enrol(store, "sara", "CF-1", [face(s, sara) for s in range(6, 9)])  # more photos of the same person: fine
    assert store.info("sara")["samples"] == 7


def test_the_command_line_needs_a_consent_reference_and_refuses_a_damaged_file(tmp_path, capsys):
    path = tmp_path / "people.json"
    with pytest.raises(SystemExit):
        enrol.main(["--store", str(path), "add", "sara", "--images", "a.jpg"])  # no --consent-ref
    with pytest.raises(SystemExit):
        enrol.main(["--store", str(path), "add", "sara", "--consent-ref", "bad;ref", "--yes", "--images", "a.jpg"])
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(SystemExit, match="cannot be used"):
        enrol.main(["--store", str(path), "delete", "sara"])
    assert enrol.main(["--store", str(path), "list"]) == 1
    assert path.read_text(encoding="utf-8") == "{broken"


def test_list_and_delete(tmp_path, capsys):
    path = tmp_path / "people.json"
    sara = face(1)
    enrol.enrol(FaceStore(path), "sara", "CF-2026-01", [face(s, sara) for s in range(2, 5)])
    assert enrol.main(["--store", str(path), "list"]) == 0
    assert "sara  samples=3  consent form=CF-2026-01" in capsys.readouterr().out
    enrol.main(["--store", str(path), "delete", "sara"])
    assert "treats them as a stranger" in capsys.readouterr().out
    assert FaceStore(path).names() == []


def test_the_old_face_program_cannot_open_the_door():
    text = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
    assert "api/door" not in text and "urllib" not in text and "Replaced" in text
