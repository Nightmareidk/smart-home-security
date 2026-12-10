"""Add, list and delete the people the camera recognises. Only volunteers with a SIGNED consent form.

    python enrol.py add sara --consent-ref CF-2026-01 --source 0           6 photos from the webcam
    python enrol.py add sara --consent-ref CF-2026-01 --images a.jpg b.jpg c.jpg
    python enrol.py list
    python enrol.py delete sara

Run it with the ai\\vision environment (it has OpenCV). Only numbers describing the face are kept (not the photos),
on this computer, in %LOCALAPPDATA%\\jarvis-data\\face\\people.json. Nothing is uploaded. A running camera program
notices an addition or a deletion within a second: a deleted person is a stranger from then on.
Recognition never opens the door.
"""
import argparse
import sys
import time

import numpy as np

from matcher import best_two, normalise, similarity
from store import OLD_PATH, FaceStore, StoreError, clean_consent, clean_name

MIN_SAMPLES = 3
MIN_FACE_PX = 80  # enrolment photos must be clearer than what the camera has to judge later
MIN_SCORE = 0.9
MIN_SHARPNESS = 25.0  # variance of the Laplacian of the aligned 112x112 face: lower is blurred
SAME_PERSON = 0.5  # every sample must look like the others: a photo of somebody else is left out
ALREADY_ENROLLED = 0.6  # someone this alike already has another name: refused (one person, one name)

CONSENT = (
    "\nCONSENT\n"
    "  This saves numbers that describe {name}'s face on THIS computer only (not the photos), with the consent form\n"
    "  reference {ref}. They are used only to tell the house that {name} is at the camera. They never open the door.\n"
    "  {name} can withdraw at any time:  python enrol.py delete {name}\n"
)


def check_face(engine, frame) -> tuple[object | None, str]:
    """The face row if this picture is good enough to enrol, else (None, why not)."""
    faces = engine.detect(frame)
    if len(faces) != 1:
        return None, f"needs exactly one face, found {len(faces)}"
    row = faces[0]
    if min(float(row[2]), float(row[3])) < MIN_FACE_PX:
        return None, f"the face is too small ({int(min(row[2], row[3]))} px, needs {MIN_FACE_PX}): come closer"
    if float(row[-1]) < MIN_SCORE:
        return None, f"the face is not clear enough ({float(row[-1]):.2f})"
    if engine.sharpness(frame, row) < MIN_SHARPNESS:
        return None, "the picture is blurred"
    return row, "ok"


def consistent(samples: list) -> list:
    """Leaves out samples that do not look like the rest (a different person, or a bad photo)."""
    if len(samples) < 2:
        return samples
    mean = normalise(np.mean([normalise(s) for s in samples], axis=0))
    return [s for s in samples if similarity(s, mean) >= SAME_PERSON]


def grab_from_camera(engine, source: str, count: int) -> list:
    import cv2

    cap = cv2.VideoCapture(int(source) if source.isdigit() else source)
    if not cap.isOpened():
        raise SystemExit("Could not open the camera. Is another program (such as the camera AI) using it?")
    print(f"Look at the camera. Taking {count} photos, about one a second. Turn your head a little between photos.")
    samples, last, said = [], 0.0, ""
    deadline = time.time() + 60
    try:
        while len(samples) < count and time.time() < deadline:
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            row, why = check_face(engine, frame)
            if row is None:
                if why != said:
                    print(f"  ({why})")
                    said = why
                continue
            if time.time() - last >= 1.0:
                samples.append(engine.embed(frame, row))
                last = time.time()
                print(f"  photo {len(samples)} of {count}")
    finally:
        cap.release()
    return samples


def grab_from_images(engine, paths) -> list:
    import cv2

    samples = []
    for path in paths:
        frame = cv2.imread(path)
        if frame is None:
            print(f"  {path}: could not read it")
            continue
        row, why = check_face(engine, frame)
        if row is None:
            print(f"  {path}: {why}")
            continue
        samples.append(engine.embed(frame, row))
        print(f"  {path}: ok")
    return samples


def enrol(store: FaceStore, name: str, consent_ref: str, samples: list) -> str:
    """Checks the samples and saves them. Raises SystemExit with the reason if nothing was saved."""
    good = consistent(samples)
    if len(good) < MIN_SAMPLES:
        raise SystemExit(f"Only {len(good)} usable photo(s) of one person (need {MIN_SAMPLES}). Nothing saved.")
    others = {n: s for n, s in store.people().items() if n != name}
    mean = normalise(np.mean(good, axis=0))
    other, score, _ = best_two(mean, others)
    if other is not None and score >= ALREADY_ENROLLED:
        raise SystemExit(f"This face is already enrolled as {other} ({score:.2f}). Nothing saved.")
    try:
        saved = store.add(name, good, consent_ref)
    except StoreError as e:
        raise SystemExit(f"Nothing saved: {e}") from e
    if len(good) < len(samples):
        print(f"  {len(samples) - len(good)} photo(s) did not look like the others and were left out.")
    return saved


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--store", help="face file (default %%LOCALAPPDATA%%\\jarvis-data\\face\\people.json)")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("name")
    a.add_argument("--consent-ref", required=True, help="the number written on the person's signed consent form")
    a.add_argument("--source", default=None, help="webcam number or camera address (default 0 when no --images)")
    a.add_argument("--images", nargs="*")
    a.add_argument("--photos", type=int, default=6)
    a.add_argument("--yes", action="store_true", help="the signed form is in hand (skips the question)")
    sub.add_parser("list")
    d = sub.add_parser("delete")
    d.add_argument("name")
    args = p.parse_args(argv)

    store = FaceStore(args.store)
    if OLD_PATH.exists():
        print(f"Note: old face data at {OLD_PATH} (inside OneDrive) is not used. Delete it yourself when you are ready.")
    if store.problem and args.cmd != "list":
        raise SystemExit(f"{store.problem}\nNothing was changed.")
    if args.cmd == "list":
        if store.problem:
            print(store.problem)
            return 1
        for n in store.names():
            i = store.info(n)
            print(f"{n}  samples={i['samples']}  consent form={i['consent_ref']}  saved={i['saved_at']}")
        if not store.names():
            print("Nobody is enrolled.")
        print(f"(file: {store.path})")
        return 0
    if args.cmd == "delete":
        try:
            gone = store.delete(args.name)
        except (StoreError, ValueError) as e:
            raise SystemExit(f"Nothing deleted: {e}") from e
        print(f"Deleted {clean_name(args.name)}. A running camera program treats them as a stranger within a second."
              if gone else "Nobody with that name.")
        return 0

    try:
        name, ref = clean_name(args.name), clean_consent(args.consent_ref)
    except ValueError as e:
        raise SystemExit(str(e)) from e
    print(CONSENT.format(name=name, ref=ref))
    if not args.yes and input(f"Has {name} signed consent form {ref}? Type yes: ").strip().lower() != "yes":
        raise SystemExit("Nothing saved.")
    from engine import FaceEngine

    engine = FaceEngine()
    samples = grab_from_images(engine, args.images) if args.images else grab_from_camera(engine, args.source or "0", args.photos)
    saved = enrol(store, name, ref, samples)
    print(f"Saved {saved} with consent form {ref} in {store.path}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
