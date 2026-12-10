"""The real models on this computer, on the two sample pictures that come with Ultralytics (bus.jpg, zidane.jpg).

These pictures are only used to check that the models load and work: nobody in them is enrolled, and nothing is
saved. Skipped if the model files are not downloaded (python get_models.py).
"""
import json
from pathlib import Path

import numpy as np
import pytest

import main
from detector import MODEL, YoloDetector
from matcher import similarity
from scene import KNOWN, Settings
from store import FaceStore

ASSETS = Path(__file__).resolve().parents[1] / ".venv" / "Lib" / "site-packages" / "ultralytics" / "assets"

try:
    from engine import FaceEngine, missing_models
    READY = MODEL.is_file() and not missing_models() and (ASSETS / "bus.jpg").is_file()
except ImportError:
    READY = False
pytestmark = pytest.mark.skipif(not READY, reason="model files or sample pictures missing: python get_models.py")


@pytest.fixture(scope="module")
def models(tmp_path_factory):
    data = tmp_path_factory.mktemp("jarvis-data")
    return YoloDetector(MODEL, {"person"}, 0.6, data), FaceEngine(), data


def picture(name):
    import cv2

    return cv2.imread(str(ASSETS / name))


def test_yolo_finds_the_people_in_the_sample_pictures(models):
    yolo, _, _ = models
    bus, zidane = yolo.detect(picture("bus.jpg")), yolo.detect(picture("zidane.jpg"))
    assert len(bus) >= 3 and len(zidane) == 2
    assert all(d.label == "person" and d.confidence >= 0.6 for d in bus + zidane)


def test_ultralytics_keeps_its_settings_in_jarvis_data_and_stays_offline(models):
    import os

    _, _, data = models
    assert os.environ["YOLO_OFFLINE"] == "1" and os.environ["YOLO_AUTOINSTALL"] == "False"
    assert Path(os.environ["YOLO_CONFIG_DIR"]).name == "ultralytics"


def test_yunet_and_sface_find_and_describe_faces(models):
    _, faces, _ = models
    frame = picture("zidane.jpg")
    rows = faces.detect(frame)
    assert len(rows) == 2 and all(r[-1] >= 0.85 for r in rows)
    a, b = (faces.embed(frame, r) for r in rows)
    assert a.shape == (128,) and np.all(np.isfinite(a))
    # the same face, slightly changed (mirrored and darker), is much more alike than the other face in the picture
    import cv2

    changed = cv2.convertScaleAbs(cv2.flip(frame, 1), alpha=0.8)
    a2 = next(faces.embed(changed, r) for r in faces.detect(changed) if abs((r[0] + r[2] / 2) - (frame.shape[1] - (rows[0][0] + rows[0][2] / 2))) < 40)
    assert similarity(a, a2) > 0.6 > similarity(a, b)


def test_the_whole_pipeline_with_nobody_enrolled_names_nobody(models, tmp_path):
    yolo, faces, data = models
    sent = []
    pipe = main.Pipeline(yolo, faces, FaceStore(tmp_path / "people.json"), Settings(), lambda e: sent.append(e) or True, data)
    frame = picture("zidane.jpg")
    for i in range(10):
        seen = pipe.step(frame, i * 0.2)
    assert len(seen) == 2 and not any(p.face == KNOWN for p in seen)
    assert len(sent) == 2 and all("name" not in e and e["people"] == 2 for e in sent)
    assert len({e["visit"] for e in sent}) == 2


def test_the_program_on_a_video_file_prints_one_event_per_person(models, tmp_path, capsys):
    import cv2

    video = tmp_path / "clip.avi"
    frame = cv2.resize(picture("bus.jpg"), (480, 640))
    out = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 10, (480, 640))
    for _ in range(30):  # 3 seconds of video
        out.write(frame)
    out.release()
    main.main(["--source", str(video), "--dry-run", "--summary", "--store", str(tmp_path / "people.json")])
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    events, summary = lines[:-1], lines[-1]
    assert len(events) >= 3 and all(e["type"] in ("person", "face") and "name" not in e for e in events)
    assert summary["pictures_looked_at"] == 30 and summary["events_sent"] == len(events)


def test_one_picture_mode_sends_and_saves_nothing(models, tmp_path, capsys, private_data):
    main.main(["--image", str(ASSETS / "zidane.jpg"), "--store", str(tmp_path / "people.json")])
    out = capsys.readouterr().out
    assert "2 person(s). Nothing was sent or saved." in out
    assert not (private_data / "camera" / "pictures").exists()
