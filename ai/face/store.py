"""Where enrolled faces are kept: one file on this computer, never uploaded.

Only numbers that describe a face are saved (128 of them per photo), not the photos, with the reference of the
person's signed consent form. The file is in %LOCALAPPDATA%\\jarvis-data\\face, outside the project folder (which is in
OneDrive) and outside Git. HOME_JARVIS_DATA moves the whole jarvis-data folder (the tests use it).

A damaged file is never "fixed" by overwriting it: nobody is recognised until a person repairs or removes it, and
adding or deleting is refused. Nobody recognised means everyone is treated as a stranger, never as someone known.
"""
import json
import math
import os
import re
from datetime import datetime
from pathlib import Path

import numpy as np

from matcher import normalise

NAME_RE = re.compile(r"^[a-z0-9_]{1,40}$")
CONSENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _./#-]{0,59}$")
DIMENSIONS = 128  # SFace


def data_dir() -> Path:
    """%LOCALAPPDATA%\\jarvis-data, or HOME_JARVIS_DATA. Never inside the project."""
    if os.environ.get("HOME_JARVIS_DATA"):
        return Path(os.environ["HOME_JARVIS_DATA"])
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "jarvis-data"


def default_path() -> Path:
    return data_dir() / "face" / "people.json"


# Where earlier versions kept the file: inside the project, so in OneDrive. It is never read, moved or deleted here.
OLD_PATH = Path(__file__).resolve().parent / "data" / "people.json"


class StoreError(Exception):
    """The face file cannot be used. Nothing was changed."""


def clean_name(name: str) -> str:
    n = name.strip().lower().replace(" ", "_")
    if not NAME_RE.match(n):
        raise ValueError("Use letters, numbers and underscores only (up to 40 characters).")
    return n


def clean_consent(ref: str) -> str:
    ref = (ref or "").strip()
    if not CONSENT_RE.match(ref):
        raise ValueError("Give the reference of the signed consent form, such as CF-2026-01 (letters, numbers, - _ . / #).")
    return ref


def _check(data) -> dict:
    """The file's contents, checked. Raises StoreError if anything is wrong, so a damaged file never names anyone."""
    if not isinstance(data, dict) or not isinstance(data.get("people"), dict):
        raise StoreError("it does not have the expected layout")
    for name, person in data["people"].items():
        if not isinstance(name, str) or not NAME_RE.match(name) or not isinstance(person, dict):
            raise StoreError(f"the entry {name!r} is not valid")
        samples = person.get("embeddings")
        if not isinstance(samples, list) or not samples:
            raise StoreError(f"{name} has no face samples")
        for s in samples:
            if (not isinstance(s, list) or len(s) != DIMENSIONS
                    or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in s)):
                raise StoreError(f"{name} has a damaged face sample")
    return data


class FaceStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else default_path()
        self.problem: str | None = None  # why the file cannot be used, or None
        self._data: dict = {"people": {}}
        self._seen = None  # (modified time, size) of the file when it was last read
        self._load()

    # ---- reading ------------------------------------------------------------------------------------------------

    def _stamp(self):
        try:
            st = self.path.stat()
            return st.st_mtime_ns, st.st_size
        except FileNotFoundError:
            return None

    def _load(self) -> None:
        self._seen = self._stamp()
        if self._seen is None:
            self._data, self.problem = {"people": {}}, None
            return
        try:
            self._data, self.problem = _check(json.loads(self.path.read_text(encoding="utf-8"))), None
        except (OSError, ValueError, StoreError) as e:  # ValueError covers bad JSON
            self._data = {"people": {}}
            self.problem = f"The face file {self.path} cannot be used ({e}). Nobody is recognised until it is repaired or removed."

    def refresh(self) -> bool:
        """Read the file again if it changed (someone was added or deleted). True if it was read again."""
        if self._stamp() == self._seen:
            return False
        self._load()
        return True

    def names(self) -> list[str]:
        return sorted(self._data["people"])

    def people(self) -> dict[str, list]:
        return {n: [np.asarray(e, dtype=np.float32) for e in p["embeddings"]] for n, p in self._data["people"].items()}

    def info(self, name: str) -> dict:
        p = self._data["people"].get(name, {})
        return {"samples": len(p.get("embeddings", [])), "consent_ref": p.get("consent_ref") or "MISSING", "saved_at": p.get("saved_at")}

    # ---- changing -----------------------------------------------------------------------------------------------

    def _writable(self) -> None:
        self.refresh()
        if self.problem:
            raise StoreError(self.problem)

    def _save(self) -> None:
        """All or nothing: a half-written file can never be read."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_name(self.path.name + ".part")
        part.write_text(json.dumps(self._data), encoding="utf-8")
        os.replace(part, self.path)
        self._seen = self._stamp()

    def add(self, name: str, embeddings: list, consent_ref: str) -> str:
        name, consent_ref = clean_name(name), clean_consent(consent_ref)
        if not embeddings:
            raise ValueError("No face samples to save.")
        samples = [normalise(e) for e in embeddings]
        if any(s.shape != (DIMENSIONS,) or not np.all(np.isfinite(s)) for s in samples):
            raise ValueError("The face samples are not valid.")
        self._writable()
        person = self._data["people"].setdefault(name, {"embeddings": []})
        person["embeddings"] += [s.tolist() for s in samples]
        person["consent_ref"] = consent_ref
        person["saved_at"] = datetime.now().isoformat(timespec="seconds")
        self._save()
        return name

    def delete(self, name: str) -> bool:
        name = clean_name(name)
        self._writable()
        if name not in self._data["people"]:
            return False
        del self._data["people"][name]
        self._save()
        return True
