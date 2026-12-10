import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import store as store_module  # noqa: E402
from matcher import best_match, best_two, identify, similarity  # noqa: E402
from store import FaceStore, StoreError, clean_consent, clean_name  # noqa: E402

REPO = Path(__file__).resolve().parents[3]


def vec(*values):
    return np.array(values, dtype=np.float32)


def face(seed: int) -> np.ndarray:
    """A made-up 128-number face sample (no real person's face is used in any test)."""
    return np.random.default_rng(seed).normal(size=128).astype(np.float32)


PEOPLE = {
    "sara": [vec(1, 0, 0, 0), vec(0.9, 0.1, 0, 0)],
    "arqam": [vec(0, 1, 0, 0)],
}


# ---- matching -------------------------------------------------------------------------------------------------


def test_same_face_scores_one_and_different_faces_score_low():
    assert similarity(vec(1, 2, 3), vec(2, 4, 6)) == pytest.approx(1.0)
    assert similarity(vec(1, 0), vec(0, 1)) == pytest.approx(0.0)


def test_picks_the_closest_person():
    name, score = best_match(vec(0.95, 0.05, 0, 0), PEOPLE)
    assert name == "sara" and score > 0.99


def test_a_stranger_is_not_named():
    name, score = identify(vec(0, 0, 1, 0), PEOPLE, threshold=0.45)
    assert name is None and score < 0.45


def test_a_close_face_is_named():
    assert identify(vec(0.1, 0.95, 0, 0), PEOPLE, threshold=0.45)[0] == "arqam"


def test_nobody_enrolled_means_everyone_is_a_stranger():
    assert identify(vec(1, 0), {}, 0.45)[0] is None
    assert best_two(vec(1, 0), {}) == (None, -1.0, -1.0)


def test_best_two_gives_the_runner_up_of_another_person():
    name, best, second = best_two(vec(0.7, 0.7, 0, 0), PEOPLE)
    assert name in ("sara", "arqam") and best - second < 0.1  # almost equally alike: the caller must not pick one
    assert best_two(vec(1, 0, 0, 0), {"sara": PEOPLE["sara"]})[2] == -1.0  # nobody else


# ---- the store ------------------------------------------------------------------------------------------------


def test_store_needs_a_consent_reference_and_can_delete(tmp_path):
    store = FaceStore(tmp_path / "people.json")
    for bad in ("", "  ", "no;semicolons", "x" * 61):
        with pytest.raises(ValueError):
            store.add("sara", [face(1)], consent_ref=bad)
    store.add("Sara Khan", [face(1), face(2)], consent_ref="CF-2026-01")
    assert store.names() == ["sara_khan"] and store.info("sara_khan")["consent_ref"] == "CF-2026-01"
    again = FaceStore(tmp_path / "people.json")  # survives a restart
    assert len(again.people()["sara_khan"]) == 2
    assert again.delete("sara_khan") is True
    assert FaceStore(tmp_path / "people.json").names() == []
    assert again.delete("nobody") is False


def test_store_keeps_only_numbers_not_photos_and_no_unlock_permission(tmp_path):
    store = FaceStore(tmp_path / "people.json")
    store.add("sara", [face(1)], consent_ref="CF-1")
    text = (tmp_path / "people.json").read_text()
    assert "embeddings" in text and "jpg" not in text and "png" not in text and "unlock" not in text
    assert not list(tmp_path.glob("*.part"))  # written all at once


def test_a_deletion_by_another_program_is_noticed_without_a_restart(tmp_path):
    camera_side = FaceStore(tmp_path / "people.json")
    FaceStore(tmp_path / "people.json").add("sara", [face(1)], consent_ref="CF-1")
    assert camera_side.refresh() and camera_side.names() == ["sara"]
    assert camera_side.refresh() is False  # nothing changed
    FaceStore(tmp_path / "people.json").delete("sara")
    assert camera_side.refresh() and camera_side.people() == {}
    (tmp_path / "people.json").unlink()  # the whole file removed: nobody is enrolled
    FaceStore(tmp_path / "people.json").add("ali", [face(3)], consent_ref="CF-2")
    (tmp_path / "people.json").unlink()
    assert camera_side.refresh() and camera_side.people() == {} and camera_side.problem is None


@pytest.mark.parametrize("content", [
    "{not json", "[]", '{"people": []}', '{"people": {"Bad Name": {"embeddings": [[0.1]]}}}',
    json.dumps({"people": {"sara": {"embeddings": [[0.1] * 127]}}}),
    json.dumps({"people": {"sara": {"embeddings": []}}}),
    json.dumps({"people": {"sara": {"embeddings": [[0.1] * 127 + ["x"]]}}}),
    '{"people": {"sara": {"embeddings": [[' + ",".join(["NaN"] * 128) + "]]}}}",
])
def test_a_damaged_file_names_nobody_and_is_never_overwritten(tmp_path, content):
    path = tmp_path / "people.json"
    path.write_text(content, encoding="utf-8")
    store = FaceStore(path)
    assert store.problem and store.people() == {} and store.names() == []
    with pytest.raises(StoreError):
        store.add("ali", [face(3)], consent_ref="CF-2")
    with pytest.raises(StoreError):
        store.delete("sara")
    assert path.read_text(encoding="utf-8") == content


def test_a_file_damaged_while_running_stops_all_names(tmp_path):
    path = tmp_path / "people.json"
    running = FaceStore(path)
    FaceStore(path).add("sara", [face(1)], consent_ref="CF-1")
    running.refresh()
    path.write_text("{broken", encoding="utf-8")
    assert running.refresh() and running.people() == {} and running.problem


def test_bad_samples_are_refused(tmp_path):
    store = FaceStore(tmp_path / "people.json")
    with pytest.raises(ValueError):
        store.add("sara", [], consent_ref="CF-1")
    with pytest.raises(ValueError):
        store.add("sara", [np.ones(64, dtype=np.float32)], consent_ref="CF-1")
    with pytest.raises(ValueError):
        store.add("sara", [np.full(128, np.nan, dtype=np.float32)], consent_ref="CF-1")
    assert not (tmp_path / "people.json").exists()


def test_the_default_place_is_outside_the_project_and_onedrive(monkeypatch, tmp_path):
    monkeypatch.delenv("HOME_JARVIS_DATA", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert store_module.default_path() == tmp_path / "jarvis-data" / "face" / "people.json"
    monkeypatch.setenv("HOME_JARVIS_DATA", str(tmp_path / "x"))
    assert store_module.default_path() == tmp_path / "x" / "face" / "people.json"
    assert REPO not in store_module.default_path().parents


@pytest.mark.parametrize("bad", ["", "a/b", "../x", "x" * 41, "sa$ra"])
def test_bad_names_are_refused(bad):
    with pytest.raises(ValueError):
        clean_name(bad)


def test_good_consent_references_are_kept():
    assert clean_consent(" CF-2026/01 #3 ") == "CF-2026/01 #3"
