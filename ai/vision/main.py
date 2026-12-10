"""Camera AI: ONE program that opens the camera once, finds people (YOLOv8n), recognises enrolled faces (YuNet + SFace)
and reports each visit to the house over the secured broker. It never unlocks anything: it only says who it sees.

Run from ai\\vision, in its environment, after loading the camera's login (see README.md):
    python main.py --source 0                          laptop webcam
    python main.py --source 0 --show                   ... with a preview window
    python main.py --source http://<camera-ip>/stream  the ESP32-CAM
    python main.py --source clip.mp4 --dry-run         a video file: print the events, send nothing
    python main.py --image photo.jpg                   one picture: print who is in it
    python main.py --delete-pictures                   delete every saved event picture
"""
import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE.parent / "face"))  # engine, matcher and store (this folder comes first)

import pictures  # noqa: E402
from camera import Newest, Source  # noqa: E402
from confirm import Confirmer  # noqa: E402
from detector import MODEL  # noqa: E402
from matcher import best_two  # noqa: E402
from publisher import valid_event  # noqa: E402
from scene import KNOWN, Scene, Settings, decide, look  # noqa: E402
from store import OLD_PATH, FaceStore, data_dir  # noqa: E402

log = logging.getLogger("vision")


class Pipeline:
    """Everything done with one picture, apart from reading it. The tests run it with stand-in models."""

    def __init__(self, detector, engine, store: FaceStore | None, settings: Settings, send, data: Path,
                 save_pictures: bool = False, fire=None, frames: int = 3):
        self.detector, self.engine, self.store, self.s = detector, engine, store, settings
        self.send, self.data, self.save_pictures = send, data, save_pictures
        self.scene = Scene(settings)
        self.fire = fire
        self.fire_gate = Confirmer(frames, 30.0)
        self.people = {}
        self.reported_problem = None
        self.timing = {"pictures": 0, "detect_ms": 0.0, "faces_ms": 0.0, "total_ms": 0.0, "faces_judged": 0, "events": 0}
        self.refresh_people(first=True)

    # ---- enrolled people ----------------------------------------------------------------------------------------

    def refresh_people(self, first: bool = False) -> None:
        """Reads the face file again if it changed. A deleted person is no longer recognised from the next picture."""
        if self.store is None:
            return
        if not first and not self.store.refresh():
            return
        self.people = self.store.people()
        if self.store.problem:
            if self.store.problem != self.reported_problem:
                log.error(self.store.problem)
            self.reported_problem = self.store.problem
        else:
            self.reported_problem = None
            log.info("Enrolled: %s", ", ".join(sorted(self.people)) or "nobody (everybody is reported as unknown)")
        self.scene.forget(set(self.people))

    def judge(self, frame, row):
        name, best, second = best_two(self.engine.embed(frame, row), self.people)
        kind, name = decide(name, best, second, self.s)
        self.timing["faces_judged"] += 1
        return kind, name, best

    # ---- one picture ----------------------------------------------------------------------------------------------

    def camera_changed(self) -> None:
        self.scene.reset()

    def step(self, frame, now: float):
        start = time.perf_counter()
        self.refresh_people()
        persons = [(d.box, d.confidence) for d in self.detector.detect(frame)]
        detected = time.perf_counter()
        faces = self.engine.detect(frame) if self.engine is not None and persons else []
        seen = look(persons, faces, lambda row: self.judge(frame, row), self.s)
        judged = time.perf_counter()
        for track, event, state in self.scene.update(now, seen):
            if state[0] == "unknown" and self.save_pictures and track.picture is None:
                track.picture = pictures.save(self.data, frame, track.box, track.visit) or ""
            if state[0] == "unknown" and track.picture:
                event["snapshot"] = track.picture
            if not valid_event(event):
                log.error("Dropped an invalid event: %s", event)
                self.scene.sent(track, state, now)  # never sent, and never tried again
            elif self.send(event):
                self.scene.sent(track, state, now)
                self.timing["events"] += 1
        if self.fire is not None:
            hazards = self.fire.detect(frame)
            if self.fire_gate.update(bool(hazards), now):
                best = max(hazards, key=lambda d: d.confidence)
                self.send({"type": best.label if best.label in ("fire", "smoke") else "fire", "confidence": round(best.confidence, 2)})
        end = time.perf_counter()
        t = self.timing
        t["pictures"] += 1
        t["detect_ms"] += (detected - start) * 1000
        t["faces_ms"] += (judged - detected) * 1000
        t["total_ms"] += (end - start) * 1000
        return seen


def draw(frame, seen):
    import cv2

    for p in seen:
        color = (0, 200, 120) if p.face == KNOWN else (0, 0, 255)
        left, top, right, bottom = (int(v) for v in p.box)
        cv2.rectangle(frame, (left, top), (right, bottom), color, 2)
        label = p.name if p.face == KNOWN else ("stranger" if p.face == "stranger" else "unknown")
        cv2.putText(frame, f"{label} {p.score or p.confidence:.2f}", (left, max(18, top - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
    return frame


def build(args, data: Path):
    """The models and the face file. Fails before the camera is opened if a model file is missing."""
    from detector import YoloDetector

    detector = YoloDetector(args.model, {"person"}, args.confidence, data)
    fire = YoloDetector(args.fire_model, {"fire", "smoke"}, args.confidence, data) if args.fire_model else None
    engine = store = None
    if not args.no_faces:
        from engine import FaceEngine

        engine = FaceEngine()
        store = FaceStore(Path(args.store) if args.store else None)
        if OLD_PATH.exists():
            log.warning("Old face data found at %s (inside OneDrive). It is NOT used, moved or deleted. Enrol again, then "
                        "delete that file yourself.", OLD_PATH)
    return detector, engine, store, fire


def settings_from(args) -> Settings:
    return Settings(frames=args.frames, match=args.match, identify_wait=args.identify_wait, lost_after=args.lost_after,
                    faces=not args.no_faces)


def look_at_image(args, data: Path) -> None:
    import cv2

    detector, engine, store, _ = build(args, data)
    frame = cv2.imread(args.image)
    if frame is None:
        raise SystemExit(f"Could not read the picture: {args.image}")
    pipeline = Pipeline(detector, engine, store, settings_from(args), lambda e: True, data)
    seen = pipeline.step(frame, time.time())
    for p in seen:
        who = p.name if p.face == KNOWN else {"stranger": "a face that is nobody enrolled", "unclear": "no clear face"}[p.face]
        print(f"person {p.confidence:.2f}  box={tuple(int(v) for v in p.box)}  {who}" + (f" ({p.score:.2f})" if p.face == KNOWN else ""))
    print(f"{len(seen)} person(s). Nothing was sent or saved.")
    if args.show:
        cv2.imshow("Camera AI (press any key)", draw(frame, seen))
        cv2.waitKey(0)


def resources(since: float | None = None) -> dict:
    """Memory now, and the average CPU use since `since` (time.monotonic()), as a share of the whole processor."""
    try:
        import psutil
    except ImportError:
        return {}
    p = psutil.Process()
    out = {"rss_mb": round(p.memory_info().rss / 2**20)}
    if since is not None:
        t = p.cpu_times()
        busy, seconds = t.user + t.system - START_CPU, max(time.monotonic() - since, 1e-6)
        out["cpu_percent_of_one_core"] = round(100 * busy / seconds, 1)
        out["cpu_percent_of_all_cores"] = round(100 * busy / seconds / (psutil.cpu_count() or 1), 1)
    return out


def _cpu_now() -> float:
    try:
        import psutil

        t = psutil.Process().cpu_times()
        return t.user + t.system
    except ImportError:
        return 0.0


START_CPU = 0.0


def run(args, data: Path) -> dict:
    import cv2

    detector, engine, store, fire = build(args, data)
    publisher = None
    if args.dry_run:
        def send(event):
            print(json.dumps(event), flush=True)
            return True
    else:
        from publisher import EventPublisher

        publisher = EventPublisher(args.host, args.port)
        publisher.wait_until_connected()
        send = publisher.publish
    pipeline = Pipeline(detector, engine, store, settings_from(args), send, data, args.save_pictures, fire, args.frames)
    warm = time.perf_counter()
    for model in (detector, engine, fire):
        if model is not None:
            model.warm_up()
    log.info("Models ready in %.1f s", time.perf_counter() - warm)
    source = Source(args.source)
    reader = None if source.is_file else Newest(source)
    log.info("Watching %s. Face recognition %s. Event pictures %s. This program never opens the door.", args.source,
             "on" if engine else "OFF", "saved (testing)" if args.save_pictures else "not saved")
    global START_CPU
    START_CPU = _cpu_now()  # the CPU measurement starts with the camera, after the models were loaded
    started = last_log = time.monotonic()
    generation, count, t0 = 0, 0, time.time()
    try:
        while not (args.max_seconds and time.monotonic() - started >= args.max_seconds):
            if reader is not None:
                got = reader.take(1.0)
                if got is None:
                    continue
                frame, gen = got
                now = time.time()
            else:
                frame = source.read()
                if source.ended:
                    break
                if frame is None:
                    continue
                count += 1
                if count % args.every:
                    continue
                gen = source.generation
                now = t0 + count / source.fps()  # a video file keeps its own time
            if gen != generation:
                pipeline.camera_changed()  # visits never continue across a lost camera
                generation = gen
            seen = pipeline.step(frame, now)
            if args.show:
                cv2.imshow("Camera AI (press q to stop)", draw(frame.copy(), seen))
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
            if time.monotonic() - last_log >= args.stats_every:
                last_log = time.monotonic()
                log.info("%s", summary(pipeline, started))
    except KeyboardInterrupt:
        pass
    finally:
        if reader is not None:
            reader.close()
        else:
            source.close()
        if publisher:
            publisher.close()
        if args.show:
            cv2.destroyAllWindows()
    return summary(pipeline, started)


def summary(pipeline: Pipeline, started: float) -> dict:
    t = pipeline.timing
    n = max(t["pictures"], 1)
    seconds = time.monotonic() - started
    return {"pictures_looked_at": t["pictures"], "pictures_per_second": round(t["pictures"] / max(seconds, 1e-6), 2),
            "person_detection_ms": round(t["detect_ms"] / n, 1), "faces_ms": round(t["faces_ms"] / n, 1),
            "per_picture_ms": round(t["total_ms"] / n, 1), "faces_judged": t["faces_judged"], "events_sent": t["events"],
            "people_now": pipeline.scene.present, **resources(started)}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--source", default="0", help="webcam number, camera web address or video file")
    p.add_argument("--image", help="look at one picture, print who is in it, and stop")
    p.add_argument("--host", default=os.environ.get("HOME_MQTT_HOST", "localhost"), help="message broker address")
    p.add_argument("--port", type=int, default=int(os.environ.get("HOME_MQTT_PORT", "1883")))
    p.add_argument("--model", default=str(MODEL), help="YOLOv8n weights (python get_models.py)")
    p.add_argument("--fire-model", help="optional YOLO model trained for fire and smoke (none is supplied)")
    p.add_argument("--confidence", type=float, default=0.6, help="how sure YOLO must be that it is a person")
    p.add_argument("--match", type=float, default=0.45, help="how alike a face must be to an enrolled person (0 to 1)")
    p.add_argument("--frames", type=int, default=3, help="pictures in a row before a person, or a name, counts")
    p.add_argument("--identify-wait", type=float, default=1.0, help="seconds to try to recognise a new person first")
    p.add_argument("--lost-after", type=float, default=2.0, help="seconds unseen before a visit ends")
    p.add_argument("--every", type=int, default=1, help="video files only: look at every Nth picture")
    p.add_argument("--no-faces", action="store_true", help="people only: nobody is recognised")
    p.add_argument("--store", help="face file to use (default %%LOCALAPPDATA%%\\jarvis-data\\face\\people.json)")
    p.add_argument("--save-pictures", action="store_true", help="testing: save one picture per unknown visit")
    p.add_argument("--delete-pictures", action="store_true", help="delete every saved event picture and stop")
    p.add_argument("--show", action="store_true", help="show a preview window")
    p.add_argument("--dry-run", action="store_true", help="print events instead of sending them")
    p.add_argument("--max-seconds", type=float, default=0, help="stop after this many seconds (measurements)")
    p.add_argument("--stats-every", type=float, default=60, help="log speed and memory every N seconds")
    p.add_argument("--summary", action="store_true", help="print the measurements as JSON at the end")
    return p


def main(argv=None) -> None:
    args = parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    data = data_dir()
    if args.delete_pictures:
        print(f"Deleted {pictures.delete_all(data)} event picture(s) from {pictures.folder(data)}.")
        return
    if args.frames < 1 or args.every < 1 or not 0 < args.match < 1:
        raise SystemExit("--frames and --every must be 1 or more, and --match between 0 and 1.")
    if args.image:
        look_at_image(args, data)
        return
    result = run(args, data)
    if args.summary:
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
