"""The camera: unavailable, disconnected, bad pictures. A stand-in camera and clock: no real camera is opened."""
import threading
import time

import numpy as np
import pytest

from camera import Newest, Source, usable

GOOD = np.zeros((240, 320, 3), np.uint8)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeCap:
    def __init__(self, script):
        self.script = list(script)  # each item: a picture, None (failed read), or an exception
        self.released = False

    def isOpened(self):
        return True

    def read(self):
        item = self.script.pop(0) if self.script else None
        if isinstance(item, Exception):
            raise item
        return (item is not None), item

    def release(self):
        self.released = True


class Closed(FakeCap):
    def isOpened(self):
        return False


def opener(*caps):
    queue = list(caps)
    opened = []

    def open_(source):
        cap = queue.pop(0) if queue else Closed([])
        opened.append(cap)
        return cap
    open_.opened = opened
    return open_


@pytest.mark.parametrize("frame, ok", [
    (GOOD, True), (np.zeros((240, 320), np.uint8), True), (np.zeros((240, 320, 4), np.uint8), True),
    (np.zeros((0, 0, 3), np.uint8), False), (np.zeros((10, 10, 3), np.uint8), False), (np.zeros((240, 320, 3), np.float32), False),
    (np.zeros((240, 320, 2), np.uint8), False), (None, False), ("not a picture", False),
])
def test_only_real_pictures_are_used(frame, ok):
    out = usable(frame)
    assert (out is not None) == ok
    if ok:
        assert out.shape == (240, 320, 3) and out.dtype == np.uint8


def test_a_camera_that_is_not_there_is_tried_again_later_and_used_when_it_comes():
    clock = Clock()
    src = Source("0", opener(Closed([]), Closed([]), FakeCap([GOOD])), clock, clock.sleep)
    got = [src.read() for _ in range(200)]
    first = next(i for i, f in enumerate(got) if f is not None)
    assert first > 0 and src.generation == 1 and clock.t >= 3.0  # waited 1 s, then 2 s, before the third try


def test_a_camera_that_stops_sending_is_reopened_as_a_new_generation():
    clock = Clock()
    first = FakeCap([GOOD, GOOD] + [None] * 30)
    src = Source("0", opener(first, FakeCap([GOOD] * 5)), clock, clock.sleep, max_failures=5)
    frames = [src.read() for _ in range(40)]
    assert first.released and src.generation == 2
    assert sum(f is not None for f in frames) >= 3


def test_bad_pictures_and_errors_while_reading_do_not_stop_the_program():
    clock = Clock()
    src = Source("0", opener(FakeCap([np.zeros((5, 5, 3), np.uint8), RuntimeError("usb"), GOOD])), clock, clock.sleep)
    frames = [src.read() for _ in range(3)]
    assert frames[0] is None and frames[1] is None and frames[2] is not None


def test_an_open_that_raises_is_tried_again():
    clock = Clock()
    calls = []

    def boom(source):
        calls.append(source)
        if len(calls) == 1:
            raise OSError("no such device")
        return FakeCap([GOOD])
    src = Source("0", boom, clock, clock.sleep)
    assert any(src.read() is not None for _ in range(50)) and len(calls) == 2


def test_a_video_file_ends(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    clock = Clock()
    src = Source(str(video), opener(FakeCap([GOOD, GOOD])), clock, clock.sleep)
    assert src.is_file
    assert [src.read() is not None for _ in range(3)] == [True, True, False] and src.ended
    missing = Source(str(video), opener(Closed([])), clock, clock.sleep)
    assert missing.read() is None and missing.ended


def test_an_esp32_address_is_a_live_camera_not_a_file():
    assert not Source("http://192.168.1.50/stream", opener()).is_file


def test_only_the_newest_picture_is_used():
    pictures = [np.full((64, 64, 3), i, np.uint8) for i in range(50)]
    gate = threading.Event()

    class Slow:
        generation = 1

        def __init__(self):
            self.i = 0

        def read(self):
            if self.i >= len(pictures):
                gate.set()
                time.sleep(0.01)
                return None
            self.i += 1
            return pictures[self.i - 1]

        def close(self):
            pass

    newest = Newest(Slow())
    try:
        assert gate.wait(5)
        frame, generation = newest.take(1.0)
        assert int(frame[0, 0, 0]) == 49 and generation == 1  # the older 49 were never queued up
        assert newest.take(0.1) is None  # nothing new since
    finally:
        newest.close()
