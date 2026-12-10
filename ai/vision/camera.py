"""The camera: opened once, read by one program. A laptop webcam (0, 1, ...), an ESP32-CAM stream
(http://<camera-ip>/stream) or a video file.

- Pictures that are not real pictures (empty, wrong shape or type) are skipped.
- If the camera cannot be opened, or stops sending pictures, it is closed and opened again, waiting a little longer
  each time (1, 2, 5, then every 10 seconds). Nothing is reported while there is no picture.
- A live camera is read in the background and only the NEWEST picture is used, so a slow computer never falls behind
  the camera (old pictures would make alerts late). A video file is read picture by picture instead.
"""
import logging
import re
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("vision.camera")
WAITS = (1.0, 2.0, 5.0, 10.0)
STREAM_TIMEOUT_MS = 5000  # an ESP32-CAM stream that stops sending must not block the program for long


def is_index(source: str) -> bool:
    return bool(re.fullmatch(r"\d+", source.strip()))


def open_capture(source: str):
    import cv2

    if is_index(source):
        return cv2.VideoCapture(int(source))
    if re.match(r"^(?:https?|rtsp)://", source, re.I):
        return cv2.VideoCapture(source, cv2.CAP_FFMPEG,
                                [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, STREAM_TIMEOUT_MS, cv2.CAP_PROP_READ_TIMEOUT_MSEC, STREAM_TIMEOUT_MS])
    return cv2.VideoCapture(source)


def usable(frame):
    """The picture as 3-channel 8-bit BGR, or None if it is not a usable picture."""
    if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.ndim not in (2, 3):
        return None
    if frame.shape[0] < 32 or frame.shape[1] < 32:
        return None
    if frame.ndim == 2:
        return np.repeat(frame[:, :, None], 3, axis=2)
    if frame.shape[2] == 4:
        return np.ascontiguousarray(frame[:, :, :3])
    return frame if frame.shape[2] == 3 else None


class Source:
    """Reads one picture at a time and reopens the camera by itself. Not thread-safe: one reader."""

    def __init__(self, source: str, opener=open_capture, clock=time.monotonic, sleep=time.sleep, max_failures: int = 20):
        self.source = source
        self.is_file = not is_index(source) and not re.match(r"^\w+://", source) and Path(source).exists()
        self._opener, self._clock, self._sleep = opener, clock, sleep
        self.max_failures = max_failures
        self.cap = None
        self.generation = 0  # +1 each time the camera is opened: a new generation cannot continue the old visits
        self.ended = False  # a video file has no more pictures
        self.failures = 0
        self._tries = 0
        self._retry_at = 0.0
        self.problem: str | None = None

    def _close(self) -> None:
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:  # noqa: BLE001 - a broken camera must not stop the program
                pass
        self.cap = None

    def _later(self, why: str) -> None:
        wait = WAITS[min(self._tries, len(WAITS) - 1)]
        self._tries += 1
        self._retry_at = self._clock() + wait
        if why != self.problem:
            log.warning("%s. Trying again in %.0f s (and keeps trying).", why, wait)
        self.problem = why

    def read(self):
        """A usable picture, or None (no picture now; also when the file ended: see `ended`)."""
        if self.ended:
            return None
        if self.cap is None:
            if self._clock() < self._retry_at:
                self._sleep(min(0.1, self._retry_at - self._clock()))
                return None
            try:
                cap = self._opener(self.source)
                opened = cap is not None and cap.isOpened()
            except Exception as e:  # noqa: BLE001
                cap, opened = None, False
                log.debug("open failed: %s", e)
            if not opened:
                if cap is not None:
                    cap.release()
                if self.is_file:
                    self.ended, self.problem = True, f"Could not open the video file {self.source}"
                    log.error(self.problem)
                    return None
                self._later(f"Could not open the camera {self.source}")
                return None
            self.cap, self.failures = cap, 0
            self.generation += 1
            log.info("Camera %s open", self.source)
        try:
            ok, frame = self.cap.read()
        except Exception as e:  # noqa: BLE001
            ok, frame = False, None
            log.debug("read failed: %s", e)
        frame = usable(frame) if ok else None
        if frame is None:
            if self.is_file and not ok:
                self.ended = True
                self._close()
                return None
            self.failures += 1
            if self.failures >= self.max_failures:
                self._close()
                self._later(f"The camera {self.source} stopped sending pictures")
            else:
                self._sleep(0.02)
            return None
        self.failures, self._tries = 0, 0
        if self.problem:
            log.info("Camera %s is sending pictures again", self.source)
            self.problem = None
        return frame

    def fps(self, default: float = 10.0) -> float:
        """Pictures per second of a video file (its own timing, so a slow computer does not change the results)."""
        try:
            import cv2

            value = float(self.cap.get(cv2.CAP_PROP_FPS)) if self.cap is not None else 0.0
        except Exception:  # noqa: BLE001
            value = 0.0
        return value if 0 < value <= 240 else default

    def close(self) -> None:
        self._close()


class Newest:
    """Reads a live camera in the background and keeps only the newest picture."""

    def __init__(self, source: Source):
        self.source = source
        self._lock = threading.Condition()
        self._frame = None
        self._seq = 0
        self._taken = 0
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="camera", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop:
            frame = self.source.read()
            if frame is None:
                continue
            with self._lock:
                self._frame, self._seq = (frame, self.source.generation), self._seq + 1
                self._lock.notify_all()

    def take(self, timeout: float = 1.0):
        """(picture, generation) newer than the last one taken, or None if none came within the timeout."""
        with self._lock:
            if not self._lock.wait_for(lambda: self._seq != self._taken or self._stop, timeout):
                return None
            if self._stop:
                return None
            self._taken = self._seq
            return self._frame

    def close(self) -> None:
        self._stop = True
        with self._lock:
            self._lock.notify_all()
        self._thread.join(timeout=STREAM_TIMEOUT_MS / 1000 + 2)
        self.source.close()
