"""Event pictures: OFF unless the camera program is started with --save-pictures (for testing).

When on: one picture per visit of an UNKNOWN person (never of recognised people, never video), in
%LOCALAPPDATA%\\jarvis-data\\camera\\pictures (outside OneDrive and Git), at most MAX_PICTURES (the oldest go first).
Remove them all after testing:  python main.py --delete-pictures
"""
import logging
from datetime import datetime
from pathlib import Path

log = logging.getLogger("vision.pictures")
MAX_PICTURES = 100


def folder(data: Path) -> Path:
    return data / "camera" / "pictures"


def listed(data: Path) -> list[Path]:
    f = folder(data)
    return sorted(f.glob("*.jpg")) if f.is_dir() else []


def save(data: Path, frame, box, visit: str, limit: int = MAX_PICTURES) -> str | None:
    """Saves the picture with the person marked. Returns the file name, or None if it could not be saved."""
    import cv2

    f = folder(data)
    try:
        f.mkdir(parents=True, exist_ok=True)
        marked = frame.copy()
        left, top, right, bottom = (int(v) for v in box)
        cv2.rectangle(marked, (left, top), (right, bottom), (0, 0, 255), 2)
        name = f"{datetime.now():%Y-%m-%dT%H-%M-%S}_{visit}.jpg"
        if not cv2.imwrite(str(f / name), marked):
            raise OSError("the picture could not be written")
        for old in listed(data)[:-limit]:
            old.unlink(missing_ok=True)
        return name
    except OSError as e:
        log.warning("Event picture not saved: %s", e)
        return None


def delete_all(data: Path) -> int:
    """Deletes every event picture. Returns how many were deleted."""
    gone = 0
    for p in listed(data):
        p.unlink(missing_ok=True)
        gone += 1
    return gone
