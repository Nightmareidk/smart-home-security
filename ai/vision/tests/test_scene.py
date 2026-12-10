"""Who is in the picture, and what the house is told. Made-up boxes and face results: no camera, no model."""
import numpy as np

from publisher import valid_event
from scene import KNOWN, STRANGER, UNCLEAR, Scene, Settings, decide, look

LEFT = (100, 50, 200, 400)
RIGHT = (300, 50, 400, 400)


def face_row(box, size=60, score=0.95):
    """A YuNet-like row for a face in the top middle of a person's box."""
    x = (box[0] + box[2]) / 2 - size / 2
    return np.array([x, box[1] + 10, size, size] + [0] * 10 + [score], dtype=np.float32)


def judge_as(*answers):
    """judge(row) answers in turn, by the face's x position: {x_of_box: (kind, name, score)}."""
    table = dict(answers)

    def judge(row):
        for left, answer in table.items():
            if left <= row[0] <= left + 100:
                return answer
        raise AssertionError("judged a face that was not expected")
    return judge


SARA = (KNOWN, "sara", 0.8)
NOBODY = (STRANGER, None, 0.1)


def frames(scene, start, n, step, people_fn):
    out = []
    for i in range(n):
        now = start + i * step
        for t, event, state in scene.update(now, people_fn()):
            assert valid_event(event), event
            out.append((now, event))
            scene.sent(t, state, now)
    return out


def test_a_known_person_is_named_once_after_three_matching_pictures():
    s = Settings()
    scene = Scene(s)
    got = frames(scene, 0, 20, 0.2, lambda: look([(LEFT, 0.9)], [face_row(LEFT)], judge_as((100, SARA)), s))
    assert [e for _, e in got] == [{"type": "face", "confidence": 0.8, "name": "sara", "visit": got[0][1]["visit"], "people": 1}]
    assert got[0][0] == 0.4  # the third picture


def test_a_known_person_still_there_is_reported_again_only_after_a_while():
    s = Settings(refresh=10)
    scene = Scene(s)
    got = frames(scene, 0, 60, 0.5, lambda: look([(LEFT, 0.9)], [face_row(LEFT)], judge_as((100, SARA)), s))
    assert len(got) == 3 and all(e["name"] == "sara" for _, e in got) and len({e["visit"] for _, e in got}) == 1


def test_a_person_without_a_face_is_unknown_after_the_wait():
    s = Settings(identify_wait=1.0)
    scene = Scene(s)
    got = frames(scene, 0, 30, 0.2, lambda: look([(LEFT, 0.85)], [], judge_as(), s))
    assert [e for _, e in got] == [{"type": "person", "confidence": 0.85, "visit": got[0][1]["visit"], "people": 1}]
    assert 1.4 <= got[0][0] <= 1.6  # counted at 0.4 s, then 1 s to try to recognise the face


def test_a_clear_face_of_nobody_enrolled_is_a_strangers_face():
    s = Settings()
    scene = Scene(s)
    got = frames(scene, 0, 20, 0.2, lambda: look([(LEFT, 0.9)], [face_row(LEFT, score=0.93)], judge_as((100, NOBODY)), s))
    assert [e for _, e in got] == [{"type": "face", "confidence": 0.93, "visit": got[0][1]["visit"], "people": 1}]


def test_a_known_person_never_hides_an_unknown_one():
    s = Settings()
    scene = Scene(s)
    # Sara shows her face; the other person turns away (no face found in their box)
    got = frames(scene, 0, 30, 0.2, lambda: look([(LEFT, 0.9), (RIGHT, 0.8)], [face_row(LEFT)], judge_as((100, SARA)), s))
    events = [e for _, e in got]
    assert len(events) == 2 and events[0]["name"] == "sara"
    assert events[1] == {"type": "person", "confidence": 0.8, "visit": events[1]["visit"], "people": 2}
    assert events[0]["visit"] != events[1]["visit"]


def test_a_known_person_and_a_stranger_are_both_reported():
    s = Settings()
    scene = Scene(s)
    got = frames(scene, 0, 10, 0.2, lambda: look([(LEFT, 0.9), (RIGHT, 0.9)], [face_row(LEFT), face_row(RIGHT)],
                                                judge_as((100, SARA), (300, NOBODY)), s))
    assert sorted(e.get("name", "-") for _, e in got) == ["-", "sara"]


def test_unclear_faces_are_never_judged_and_never_named():
    s = Settings()
    never = judge_as()  # raises if called
    small, unsure = face_row(LEFT, size=20), face_row(LEFT, score=0.6)
    for faces in ([small], [unsure], [face_row(LEFT), face_row(LEFT, size=50)]):  # small, uncertain, two in one box
        (p,) = look([(LEFT, 0.9)], faces, never, s)
        assert p.face == UNCLEAR and p.name is None


def test_two_enrolled_people_almost_equally_alike_is_unclear():
    s = Settings()
    assert decide("sara", 0.70, 0.68, s) == (UNCLEAR, None)
    assert decide("sara", 0.70, 0.50, s) == (KNOWN, "sara")
    assert decide("sara", 0.44, -1.0, s) == (STRANGER, None)
    assert decide(None, -1.0, -1.0, s) == (STRANGER, None)


def test_one_lucky_match_does_not_name_a_stranger():
    s = Settings()
    scene = Scene(s)
    answers = iter([NOBODY, NOBODY, SARA, NOBODY, SARA, NOBODY] * 5)
    got = frames(scene, 0, 30, 0.2, lambda: look([(LEFT, 0.9)], [face_row(LEFT)], lambda row: next(answers), s))
    assert all("name" not in e for _, e in got) and len(got) == 1


def test_someone_recognised_then_shown_to_be_a_stranger_is_reported_again_as_unknown():
    s = Settings()
    scene = Scene(s)
    answers = iter([SARA] * 5 + [NOBODY] * 10)
    got = frames(scene, 0, 15, 0.2, lambda: look([(LEFT, 0.9)], [face_row(LEFT)], lambda row: next(answers), s))
    assert [e.get("name") for _, e in got] == ["sara", None] and got[1][1]["type"] == "face"


def test_a_deleted_person_becomes_unknown_straight_away():
    s = Settings()
    scene = Scene(s)
    frames(scene, 0, 5, 0.2, lambda: look([(LEFT, 0.9)], [face_row(LEFT)], judge_as((100, SARA)), s))
    scene.forget(set())  # sara deleted; from now on the matcher finds nobody
    got = frames(scene, 1.0, 1, 0.2, lambda: look([(LEFT, 0.9)], [face_row(LEFT)], judge_as((100, NOBODY)), s))
    assert got and "name" not in got[0][1]


def test_a_visit_follows_a_walking_person_and_ends_when_they_leave():
    s = Settings(lost_after=2.0)
    scene = Scene(s)
    pos = iter(range(0, 400, 10))

    def walking():
        x = next(pos)
        return look([((100 + x, 50, 200 + x, 400), 0.9)], [], judge_as(), s)

    got = frames(scene, 0, 30, 0.2, walking)
    assert len(got) == 1  # one visit while walking across
    scene.update(20.0, [])  # gone for a long time
    assert scene.tracks == []
    again = frames(scene, 30.0, 15, 0.2, lambda: look([(LEFT, 0.9)], [], judge_as(), s))
    assert len(again) == 1 and again[0][1]["visit"] != got[0][1]["visit"]  # a new visit


def test_one_missed_picture_does_not_start_a_new_visit():
    s = Settings()
    scene = Scene(s)
    pattern = iter([1, 1, 1, 1, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1] * 2)
    got = frames(scene, 0, 30, 0.2, lambda: look([(LEFT, 0.9)] if next(pattern) else [], [], judge_as(), s))
    assert len(got) == 1


def test_a_person_must_be_seen_in_pictures_in_a_row():
    s = Settings(frames=3)
    scene = Scene(s)
    flicker = iter([1, 1, 0] * 10)
    got = frames(scene, 0, 30, 0.2, lambda: look([(LEFT, 0.9)] if next(flicker) else [], [], judge_as(), s))
    assert got == []


def test_a_lost_camera_ends_every_visit():
    s = Settings()
    scene = Scene(s)
    frames(scene, 0, 10, 0.2, lambda: look([(LEFT, 0.9)], [], judge_as(), s))
    scene.reset()
    assert scene.tracks == [] and scene.present == 0


def test_without_face_recognition_everybody_is_unknown_straight_away():
    s = Settings(faces=False)
    scene = Scene(s)
    got = frames(scene, 0, 5, 0.2, lambda: look([(LEFT, 0.9)], [face_row(LEFT)], judge_as(), s))
    assert len(got) == 1 and got[0][0] == 0.4 and "name" not in got[0][1]


def test_a_clear_face_whose_body_was_not_found_still_counts():
    s = Settings()
    (p,) = look([], [face_row(LEFT)], judge_as((100, NOBODY)), s)
    assert p.face == STRANGER and p.name is None
    # a face outside the only person's box is a second person
    people = look([(RIGHT, 0.9)], [face_row(LEFT)], judge_as((100, SARA)), s)
    assert len(people) == 2 and people[1].name == "sara" and people[0].face == UNCLEAR


def test_an_undelivered_report_is_offered_again_until_it_is_delivered():
    s = Settings()
    scene = Scene(s)
    offers = []
    for i in range(10):
        now = i * 0.2
        for t, event, state in scene.update(now, look([(LEFT, 0.9)], [face_row(LEFT)], judge_as((100, SARA)), s)):
            offers.append(now)
            if now >= 1.0:  # the broker is back
                scene.sent(t, state, now)
    assert [round(x, 1) for x in offers] == [0.4, 0.6, 0.8, 1.0]
