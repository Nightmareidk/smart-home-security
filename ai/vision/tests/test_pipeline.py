"""The whole camera program for one picture at a time, with stand-in models and made-up faces."""
import re
from pathlib import Path

import numpy as np

import main
import pictures
from detector import Detection
from scene import Settings
from store import FaceStore

AI = Path(__file__).resolve().parents[2]
FRAME = np.zeros((480, 640, 3), np.uint8)
LEFT, RIGHT = (100, 50, 200, 400), (300, 50, 400, 400)


def sample(seed):
    return np.random.default_rng(seed).normal(size=128).astype(np.float32)


SARA = sample(1)


class Detector:
    def __init__(self):
        self.boxes = []

    def detect(self, frame):
        return [Detection("person", 0.9, b) for b in self.boxes]


class Engine:
    """Faces at the top of each box; the face at x is "of" the person given in `who` (a made-up sample)."""

    def __init__(self):
        self.who = {}

    def detect(self, frame):
        rows = [[(b[0] + b[2]) / 2 - 30, b[1] + 10, 60, 60] + [0] * 10 + [0.95] for b, s in self.who.items() if s is not None]
        return np.array(rows, dtype=np.float32).reshape(-1, 15)

    def embed(self, frame, row):
        for b, s in self.who.items():
            if b[0] <= row[0] <= b[2]:
                return s
        raise AssertionError("no such face")


def make(tmp_path, send, save_pictures=False):
    store_path = tmp_path / "people.json"
    det, eng = Detector(), Engine()
    pipe = main.Pipeline(det, eng, FaceStore(store_path), Settings(), send, tmp_path / "data", save_pictures)
    return pipe, det, eng, store_path


def run(pipe, start, n, step=0.2):
    for i in range(n):
        pipe.step(FRAME, start + i * step)


def test_known_and_unknown_people_in_one_picture_are_each_reported(tmp_path):
    sent = []
    pipe, det, eng, path = make(tmp_path, lambda e: sent.append(e) or True)
    FaceStore(path).add("sara", [SARA], consent_ref="CF-1")
    pipe.refresh_people()
    det.boxes = [LEFT, RIGHT]
    eng.who = {LEFT: SARA, RIGHT: sample(50)}  # Sara, and a stranger whose face is clear
    run(pipe, 0, 10)
    assert sorted(e.get("name", "?") for e in sent) == ["?", "sara"]
    stranger = next(e for e in sent if "name" not in e)
    assert stranger["type"] == "face" and stranger["people"] == 2


def test_a_deleted_person_is_a_stranger_from_the_next_picture_without_a_restart(tmp_path):
    sent = []
    pipe, det, eng, path = make(tmp_path, lambda e: sent.append(e) or True)
    FaceStore(path).add("sara", [SARA], consent_ref="CF-1")
    det.boxes, eng.who = [LEFT], {LEFT: SARA}
    run(pipe, 0, 5)
    assert [e.get("name") for e in sent] == ["sara"]
    FaceStore(path).delete("sara")  # what "python enrol.py delete sara" does, from another program
    run(pipe, 1.0, 1)
    assert [e.get("name") for e in sent] == ["sara", None]
    assert pipe.people == {}


def test_nobody_enrolled_or_a_damaged_face_file_never_names_anyone(tmp_path):
    sent = []
    pipe, det, eng, path = make(tmp_path, lambda e: sent.append(e) or True)
    path.write_text("{damaged", encoding="utf-8")
    pipe.refresh_people()
    det.boxes, eng.who = [LEFT], {LEFT: SARA}
    run(pipe, 0, 10)
    assert sent and all("name" not in e for e in sent)


def test_a_person_without_a_face_is_reported_unknown_and_nobody_else_is_judged(tmp_path):
    sent = []
    pipe, det, eng, path = make(tmp_path, lambda e: sent.append(e) or True)
    det.boxes, eng.who = [LEFT], {LEFT: None}
    run(pipe, 0, 15)
    assert [e["type"] for e in sent] == ["person"] and "name" not in sent[0]
    assert pipe.timing["faces_judged"] == 0


def test_while_the_broker_is_down_the_report_waits_and_is_sent_once(tmp_path):
    sent, up = [], {"ok": False}

    def send(e):
        if up["ok"]:
            sent.append(e)
        return up["ok"]
    pipe, det, eng, path = make(tmp_path, send)
    det.boxes, eng.who = [LEFT], {LEFT: None}
    run(pipe, 0, 15)
    assert sent == []
    up["ok"] = True
    run(pipe, 3.0, 10)
    assert len(sent) == 1


def test_an_invalid_event_is_never_sent(tmp_path, monkeypatch):
    sent = []
    pipe, det, eng, path = make(tmp_path, lambda e: sent.append(e) or True)
    det.boxes, eng.who = [LEFT], {LEFT: None}
    monkeypatch.setattr(pipe.scene, "_event", lambda t, state, present: {"type": "person", "confidence": 7})
    run(pipe, 0, 15)
    assert sent == []


def test_a_lost_camera_ends_the_visits(tmp_path):
    sent = []
    pipe, det, eng, path = make(tmp_path, lambda e: sent.append(e) or True)
    det.boxes, eng.who = [LEFT], {LEFT: None}
    run(pipe, 0, 15)
    pipe.camera_changed()
    run(pipe, 10, 15)
    assert len(sent) == 2 and sent[0]["visit"] != sent[1]["visit"]


def test_no_event_pictures_unless_asked(tmp_path):
    pipe, det, eng, path = make(tmp_path, lambda e: True)
    det.boxes, eng.who = [LEFT], {LEFT: None}
    run(pipe, 0, 15)
    assert pictures.listed(tmp_path / "data") == []


def test_one_picture_per_unknown_visit_and_none_of_known_people(tmp_path):
    sent = []
    pipe, det, eng, path = make(tmp_path, lambda e: sent.append(e) or True, save_pictures=True)
    FaceStore(path).add("sara", [SARA], consent_ref="CF-1")
    pipe.refresh_people()
    det.boxes, eng.who = [LEFT, RIGHT], {LEFT: SARA, RIGHT: None}
    run(pipe, 0, 30)
    saved = pictures.listed(tmp_path / "data")
    assert len(saved) == 1 and "sara" not in saved[0].name
    unknown = next(e for e in sent if "name" not in e)
    assert unknown["snapshot"] == saved[0].name and "snapshot" not in next(e for e in sent if "name" in e)
    assert pictures.delete_all(tmp_path / "data") == 1 and pictures.listed(tmp_path / "data") == []


def test_old_pictures_are_removed_beyond_the_limit(tmp_path):
    for i in range(5):
        pictures.save(tmp_path, FRAME, LEFT, f"v{i}", limit=3)
    assert len(pictures.listed(tmp_path)) == 3


def test_no_camera_program_can_open_the_door():
    # Stage 3.1: face recognition says who is seen; it never asks the server to unlock. Opening the door by face was
    # removed: the server refuses it too (backend/app/hub.py, set_door).
    for folder in ("vision", "face"):
        for py in (AI / folder).glob("*.py"):
            text = py.read_text(encoding="utf-8")
            assert not re.search(r"api/door|/door|HOME_API_TOKEN|allow.unlock|Authorization", text), py
            if py.name != "get_models.py":  # the model download is the only web access
                assert not re.search(r"urllib|requests\.|httpx|http\.client", text), py


def test_the_default_data_folder_is_outside_the_project(private_data):
    from store import data_dir

    assert data_dir() == private_data and AI not in private_data.parents
