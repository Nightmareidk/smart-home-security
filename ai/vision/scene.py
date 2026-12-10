"""Who is in front of the camera: each person (YOLO) joined with their own face (YuNet + SFace), and followed from
picture to picture as one VISIT. Pure logic: no camera, no models, no network, so it is fully tested.

Rules (they are safety rules, not tuning):
- A name is only given for one clear face (big enough, detected with confidence) inside that person's own box, that
  matches an enrolled person well, clearly better than anybody else, in several pictures in a row.
- No face, a small or uncertain face, two faces in one box, or two enrolled people almost equally alike: no name.
  A person without a name is reported as unknown. Nothing here ever grants access: it only says who is seen.
- Every person is judged on their own. A known person never hides an unknown one next to them: each has their own
  visit, and each visit is reported.
- One report per visit, plus a new one only if the answer changes (a stranger becomes recognised, or someone
  recognised turns out to be a stranger), and a reminder for known people every few minutes ("still home").
"""
from dataclasses import dataclass, field

KNOWN, STRANGER, UNCLEAR = "known", "stranger", "unclear"


@dataclass
class Settings:
    frames: int = 3  # pictures in a row before a person counts, and face results in a row before a name counts
    match: float = 0.45  # how alike a face must be to an enrolled person (cosine similarity of SFace)
    margin: float = 0.05  # how much better than the next person it must be
    min_face_px: float = 40  # smaller faces are too unclear to judge
    min_face_score: float = 0.85  # YuNet's own confidence that it is a face
    identify_wait: float = 1.0  # seconds a counted person may stay unidentified before being reported as unknown
    lost_after: float = 2.0  # seconds without seeing a person before their visit ends
    refresh: float = 300.0  # a known person still there is reported again after this many seconds
    faces: bool = True  # False: face recognition is off, so everybody is reported without a name


@dataclass
class Person:
    """One person in one picture."""

    box: tuple  # left, top, right, bottom
    confidence: float  # how sure YOLO (or YuNet, for a face whose body was not found) is that it is a person
    face: str = UNCLEAR
    name: str | None = None
    score: float = 0.0  # the match score if known, the face's detection score if a stranger


@dataclass
class Track:
    """One visit: the same person followed from picture to picture."""

    visit: str
    box: tuple
    confidence: float
    first: float
    last: float
    hits: int = 1  # pictures in a row in which this person was seen
    present_since: float | None = None  # when the person counted (after `frames` pictures in a row)
    results: list = field(default_factory=list)  # the latest face results that were not unclear: (kind, name, score)
    identity: tuple | None = None  # confirmed: (KNOWN, name) or (STRANGER, None)
    face_score: float = 0.0
    reported: tuple | None = None  # what the house was last told: ("known", name) or ("unknown", None)
    reported_at: float | None = None
    picture: str | None = None


def decide(name: str | None, best: float, second: float, s: Settings) -> tuple[str, str | None]:
    """From the matcher's answer to KNOWN (with a name), STRANGER or UNCLEAR."""
    if name is None or best < s.match:
        return STRANGER, None
    if best - second < s.margin:
        return UNCLEAR, None  # two enrolled people look almost the same: do not pick one
    return KNOWN, name


def clear(row, s: Settings) -> bool:
    """A face big enough and certain enough to judge. row: YuNet's x, y, width, height, ..., score."""
    return min(float(row[2]), float(row[3])) >= s.min_face_px and float(row[-1]) >= s.min_face_score


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _center(b) -> tuple[float, float]:
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _inside(point, b) -> bool:
    return b[0] <= point[0] <= b[2] and b[1] <= point[1] <= b[3]


def iou(a, b) -> float:
    inter = _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))
    union = _area(a) + _area(b) - inter
    return inter / union if union > 0 else 0.0


def face_box(row) -> tuple:
    x, y, w, h = (float(v) for v in row[:4])
    return x, y, x + w, y + h


def look(persons: list, faces, judge, s: Settings) -> list[Person]:
    """Joins each face to the person it belongs to, and judges the faces that can be judged.

    persons: [(box, confidence)] from YOLO. faces: YuNet rows. judge(row) -> (KNOWN | STRANGER | UNCLEAR, name, score)
    runs the recogniser, and is only called for a clear face that is alone in its person's box.
    A clear face outside every person's box (the body was not found) counts as a person of its own.
    """
    people = [Person(tuple(float(v) for v in box), float(conf)) for box, conf in persons]
    owners: dict[int, list] = {}
    loose = []
    for row in faces if s.faces else []:
        holders = [i for i, p in enumerate(people) if _inside(_center(face_box(row)), p.box)]
        if holders:
            owners.setdefault(min(holders, key=lambda i: _area(people[i].box)), []).append(row)  # the tightest box
        else:
            loose.append(row)
    for i, p in enumerate(people):
        rows = owners.get(i, [])
        if len(rows) == 1 and clear(rows[0], s):
            p.face, p.name, score = judge(rows[0])
            p.score = score if p.face == KNOWN else float(rows[0][-1])
            if p.face != KNOWN:
                p.name = None
    for row in loose:
        if clear(row, s):
            kind, name, score = judge(row)
            people.append(Person(face_box(row), float(row[-1]), kind, name if kind == KNOWN else None,
                                 score if kind == KNOWN else float(row[-1])))
    return people


class Scene:
    def __init__(self, settings: Settings | None = None):
        self.s = settings or Settings()
        self.tracks: list[Track] = []
        self._count = 0

    # ---- following people -------------------------------------------------------------------------------------

    def _match(self, people: list[Person]) -> dict[int, Track]:
        free = set(range(len(self.tracks)))
        found: dict[int, Track] = {}
        pairs = sorted(((iou(t.box, p.box), ti, pi) for ti, t in enumerate(self.tracks) for pi, p in enumerate(people)), reverse=True)
        for overlap, ti, pi in pairs:
            if overlap < 0.3:
                break
            if ti in free and pi not in found:
                found[pi] = self.tracks[ti]
                free.discard(ti)
        for pi, p in enumerate(people):  # moved a lot, or only the face was found: its centre is still in the old box
            if pi in found:
                continue
            for ti in sorted(free, key=lambda ti: _area(self.tracks[ti].box)):
                if _inside(_center(p.box), self.tracks[ti].box):
                    found[pi] = self.tracks[ti]
                    free.discard(ti)
                    break
        return found

    def _new(self, p: Person, now: float) -> Track:
        self._count += 1
        return Track(f"v{int(now)}-{self._count}", p.box, p.confidence, now, now)

    def _learn(self, t: Track, p: Person) -> None:
        if p.face == UNCLEAR:
            return
        t.results = (t.results + [(p.face, p.name, p.score)])[-self.s.frames:]
        if p.face == STRANGER:
            t.face_score = p.score
        if len(t.results) == self.s.frames and len({(k, n) for k, n, _ in t.results}) == 1:
            t.identity = (p.face, p.name)

    def update(self, now: float, people: list[Person]) -> list[tuple[Track, dict, tuple]]:
        """Call once per picture looked at. Returns what to tell the house: (visit, event, state) for each.

        Call sent() for each one that was delivered. One that was not is offered again with the next picture,
        as long as the visit lasts.
        """
        found = self._match(people)
        matched = set(map(id, found.values()))
        for t in self.tracks:
            if id(t) not in matched:
                t.hits = 0  # not seen in this picture: the count in a row starts again
        for pi, p in enumerate(people):
            t = found.get(pi)
            if t is None:
                t = self._new(p, now)
                self.tracks.append(t)
            else:
                t.hits += 1
            t.box, t.confidence, t.last = p.box, p.confidence, now
            if t.present_since is None and t.hits >= self.s.frames:
                t.present_since = now
            self._learn(t, p)
        self.tracks = [t for t in self.tracks if now - t.last <= self.s.lost_after]
        return self._reports(now)

    def _wanted(self, t: Track, now: float) -> tuple | None:
        if t.present_since is None:
            return None
        if t.identity and t.identity[0] == KNOWN:
            return ("known", t.identity[1])
        if t.reported and t.reported[0] == "known":
            return ("unknown", None)  # was recognised, but not any more (deleted, or a stranger after all): say so now
        if t.identity or not self.s.faces or now - t.present_since >= self.s.identify_wait:
            return ("unknown", None)
        return None  # just arrived: give the face a moment to be recognised

    def _reports(self, now: float) -> list[tuple[Track, dict, tuple]]:
        present = sum(1 for t in self.tracks if t.present_since is not None)
        out = []
        for t in self.tracks:
            state = self._wanted(t, now)
            if state is None:
                continue
            due = (t.reported is None or (state[0] == "known" and state != t.reported)
                   or (state[0] == "unknown" and t.reported[0] == "known")
                   or (state == t.reported and state[0] == "known" and now - t.reported_at >= self.s.refresh))
            if due:
                out.append((t, self._event(t, state, present), state))
        return out

    def _event(self, t: Track, state: tuple, present: int) -> dict:
        if state[0] == "known":
            score = max((sc for k, n, sc in t.results if k == KNOWN and n == state[1]), default=0.0)
            event = {"type": "face", "confidence": round(score, 2), "name": state[1]}
        elif t.identity and t.identity[0] == STRANGER:
            event = {"type": "face", "confidence": round(t.face_score, 2)}  # a clear face that is nobody enrolled
        else:
            event = {"type": "person", "confidence": round(t.confidence, 2)}  # no clear face
        event.update(visit=t.visit, people=present)
        return event

    def sent(self, track: Track, state: tuple, now: float) -> None:
        track.reported, track.reported_at = state, now

    # ---- changes from outside -----------------------------------------------------------------------------------

    def forget(self, enrolled: set[str]) -> None:
        """Somebody was deleted: whoever was recognised as them is judged again, as if never recognised."""
        for t in self.tracks:
            if t.identity and t.identity[0] == KNOWN and t.identity[1] not in enrolled:
                t.identity = None
            t.results = [r for r in t.results if r[0] != KNOWN or r[1] in enrolled]

    def reset(self) -> None:
        """The camera was lost: nobody can be followed across the gap."""
        self.tracks = []

    @property
    def present(self) -> int:
        return sum(1 for t in self.tracks if t.present_since is not None)
